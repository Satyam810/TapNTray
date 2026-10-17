"""
What a Razorpay "paid" event does to an order (docs/plans/pickup-slots-v2.md, section 3.3).

record_payment runs in one transaction and commits:
1. The event id is inserted into payment_events first; a second delivery of the same event
   inserts nothing and stops there.
2. An order waiting for payment inside its pay window -> confirmed (or the old scheduled flow's
   scheduled) through transition_order, with paid_at and the Razorpay payment id.
3. Paid after the window, or for an order that isn't waiting for payment -> a full refund of
   this payment is claimed (late_payment). The order is never confirmed.
4. A different, second payment for an already paid order -> that payment is refunded
   (duplicate_payment). The same payment reported again (payment.captured after
   payment_link.paid) does nothing.
Concurrent webhooks are settled by the database: the event id is a primary key, the status
change is a conditional UPDATE, and a refund is claimed once per payment id.

after_payment runs after the commit: dashboard refresh, the Razorpay refund call, and the
student's WhatsApp message (a refund is only called "started" once Razorpay accepted it).
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import messages, templates
from app.bot.slots import format_slot_time_ampm
from app.core.events import manager
from app.models import Order, OrderStatus, PaymentEvent, Shop
from app.orders.refunds import execute_refund, start_refund
from app.orders.transitions import transition_order
from app.services.whatsapp import send_order_whatsapp

logger = logging.getLogger("app.orders.payment_events")

PAID_EVENTS = ("payment_link.paid", "payment.captured")
AWAITING = {OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment}
PAID = {OrderStatus.confirmed, OrderStatus.scheduled, OrderStatus.preparing, OrderStatus.ready,
        OrderStatus.picked_up, OrderStatus.abandoned}

Kind = Literal["duplicate_event", "order_not_found", "confirmed", "already_paid", "late_payment",
               "extra_payment", "already_handled", "ignored"]


@dataclass(frozen=True)
class PaymentNotice:
    event_id: str
    event_type: str
    payment_id: str | None
    amount: Decimal | None          # what was actually paid, in rupees
    link_id: str | None
    reference_id: str | None
    notes_order_id: str | None


@dataclass
class PaymentResult:
    kind: Kind
    order_id: uuid.UUID | None = None
    refund_id: uuid.UUID | None = None
    status: OrderStatus | None = None


def parse_payment_event(payload: dict, event_id_header: str | None) -> PaymentNotice | None:
    """None for events we don't act on. Missing event id: '<type>:<payment or link id>'."""
    event_type = payload.get("event")
    if event_type not in PAID_EVENTS:
        return None
    body = payload.get("payload") or {}
    link = (body.get("payment_link") or {}).get("entity") or {}
    payment = (body.get("payment") or {}).get("entity") or {}
    notes = payment.get("notes") if isinstance(payment.get("notes"), dict) else {}
    amount = Decimal(payment["amount"]) / 100 if isinstance(payment.get("amount"), int) else None
    payment_id = payment.get("id")
    event_id = event_id_header or f"{event_type}:{payment_id or link.get('id') or link.get('reference_id')}"
    return PaymentNotice(event_id, event_type, payment_id, amount, link.get("id"), link.get("reference_id"),
                         notes.get("order_id"))


def _uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _find_order(db: AsyncSession, notice: PaymentNotice) -> Order | None:
    for order_id in (_uuid(notice.reference_id), _uuid(notice.notes_order_id)):
        if order_id:
            order = await db.get(Order, order_id)
            if order:
                return order
    if notice.link_id:
        return (await db.execute(select(Order).where(Order.razorpay_payment_link_id == notice.link_id))).scalar_one_or_none()
    return None


async def _fresh(db: AsyncSession, order_id: uuid.UUID) -> Order:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


async def _record_event(db: AsyncSession, notice: PaymentNotice, order_id: uuid.UUID | None) -> bool:
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(PaymentEvent)
        .values(event_id=notice.event_id, event_type=notice.event_type, order_id=order_id,
                received_at=datetime.now(timezone.utc))
        .on_conflict_do_nothing(index_elements=[PaymentEvent.event_id])
        .returning(PaymentEvent.event_id)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def _refund(db: AsyncSession, order: Order, notice: PaymentNotice, reason: str, kind: Kind) -> PaymentResult:
    amount = notice.amount or order.checkout_amount
    if not notice.payment_id or not amount:
        logger.error(f"Payment for order {order.id} can't be refunded automatically "
                     f"(payment id {notice.payment_id!r}, amount {amount!r}); needs a person.")
        return PaymentResult("ignored", order.id, status=order.status)
    refund = await start_refund(db, order_id=order.id, payment_id=notice.payment_id, amount=amount, reason=reason)
    if refund is None:
        return PaymentResult("already_handled", order.id, status=order.status)   # this payment was refunded already
    return PaymentResult(kind, order.id, refund_id=refund.id, status=order.status)


async def _apply(db: AsyncSession, order: Order, notice: PaymentNotice, now: datetime) -> PaymentResult:
    # Up to two rounds: if another request moves the order between our read and our update,
    # we read it again and act on its new status.
    for _ in range(2):
        order = await _fresh(db, order.id)
        if order.status in AWAITING:
            late = order.payment_expires_at is not None and now >= _utc(order.payment_expires_at)
            if late:
                if await transition_order(db, order.id, OrderStatus.payment_expired, expected={order.status},
                                          action="payment_expired") is None:
                    continue
                return await _refund(db, order, notice, "late_payment", "late_payment")
            target = OrderStatus.scheduled if order.status == OrderStatus.scheduled_awaiting_payment \
                else OrderStatus.confirmed
            moved = await transition_order(db, order.id, target, expected={order.status}, action="payment_confirmed",
                                           paid_at=now, razorpay_payment_id=notice.payment_id)
            if moved is None:
                continue
            return PaymentResult("confirmed", order.id, status=target)

        if order.status in PAID:
            if notice.payment_id is None or order.razorpay_payment_id == notice.payment_id:
                return PaymentResult("already_paid", order.id, status=order.status)
            if order.razorpay_payment_id is None:
                # Paid before payment ids were stored: this is that payment, not a second one.
                await db.execute(update(Order).where(Order.id == order.id, Order.razorpay_payment_id.is_(None))
                                 .values(razorpay_payment_id=notice.payment_id)
                                 .execution_options(synchronize_session=False))
                return PaymentResult("already_paid", order.id, status=order.status)
            return await _refund(db, order, notice, "duplicate_payment", "extra_payment")

        return await _refund(db, order, notice, "late_payment", "late_payment")
    return PaymentResult("already_handled", order.id, status=order.status)


async def record_payment(db: AsyncSession, notice: PaymentNotice, now: datetime) -> PaymentResult:
    order = await _find_order(db, notice)
    order_id = order.id if order else None
    if not await _record_event(db, notice, order_id):
        await db.rollback()
        return PaymentResult("duplicate_event", order_id)
    if order is None:
        logger.warning(f"No matching order for Razorpay event {notice.event_id} (link {notice.link_id})")
        await db.commit()
        return PaymentResult("order_not_found")
    result = await _apply(db, order, notice, now)
    await db.commit()
    return result


async def after_payment(db: AsyncSession, result: PaymentResult) -> None:
    """Side effects after the commit. Failures are logged; the payment record stands."""
    if result.order_id is None or result.kind not in ("confirmed", "late_payment", "extra_payment"):
        return
    order = await _fresh(db, result.order_id)
    ref = order.order_number or str(order.id)[-6:].upper()
    try:
        manager.notify(order.shop_id, "refresh")
        if result.kind == "confirmed":
            pickup = await db.scalar(select(Shop.pickup_instructions).where(Shop.id == order.shop_id))
            if order.pickup_slot_id is not None:
                text = messages.payment_confirmed(ref, format_slot_time_ampm(order.scheduled_slot_start), pickup)
            elif result.status == OrderStatus.scheduled:
                text = messages.payment_confirmed_scheduled(ref, order.scheduled_slot_start,
                                                            order.scheduled_slot_end, pickup)
            else:
                text = messages.payment_confirmed_instant(ref, pickup)
        template = None
        if result.kind != "confirmed":
            outcome = await execute_refund(db, result.refund_id)
            refund_id = outcome.razorpay_refund_id if outcome.status == "processed" else None
            template = templates.refund(ref, outcome.amount, refund_id)
            if result.kind == "late_payment":
                text = messages.late_payment_refund(ref, outcome.amount, refund_id)
            else:
                ready = format_slot_time_ampm(order.scheduled_slot_start) if order.scheduled_slot_start else None
                text = messages.extra_payment_refund(ref, outcome.amount, refund_id, ready)
        await send_order_whatsapp(order, text, template)
    except Exception as err:
        logger.error(f"After-payment step failed for order {order.id} ({result.kind}): {err}", exc_info=True)


async def handle_payment_event(db: AsyncSession, notice: PaymentNotice, now: datetime) -> PaymentResult:
    result = await record_payment(db, notice, now)
    await after_payment(db, result)
    return result
