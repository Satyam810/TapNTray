"""
Global 'cancel' command: cancels the student's latest active order, from any step.

Accept-first orders (with a pickup slot), docs/plans/pickup-slots-v2.md section 3.5:
- a request or an accepted but unpaid order -> cancelled, nothing charged (its payment link is closed);
- a paid order before its cancel deadline (slot start - prep lead) -> cancelled, 100% refund;
- after that, or once preparing / ready -> not cancelled; the student is told why.
Older orders keep the old 90% / 50% rule. The order is found by any spelling of the student's
number, and a cancelled order also resets the conversation (bug #10).
"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.api.orders import calculate_and_process_order_cancellation
from app.bot import messages
from app.bot.context import Reply, Turn, text
from app.core.phone import phone_variants
from app.models import Order, OrderStatus, Shop
from app.orders.refunds import execute_refund, start_refund
from app.orders.transitions import transition_order
from app.services.payment import cancel_razorpay_payment_link

CANCELLABLE = [
    OrderStatus.scheduled,
    OrderStatus.scheduled_awaiting_payment,
    OrderStatus.pending_vendor,
    OrderStatus.awaiting_payment,
    OrderStatus.confirmed,
    OrderStatus.preparing,
    OrderStatus.ready,
]
UNPAID = {OrderStatus.pending_vendor, OrderStatus.awaiting_payment}


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _reset_conversation(turn: Turn) -> None:
    if turn.state is not None:
        await turn.db.delete(turn.state)


async def _cancel_slot_order(turn: Turn, order: Order) -> Reply:
    db = turn.db
    now = datetime.now(timezone.utc)
    ref = order.order_number

    if order.status in UNPAID:
        link = order.razorpay_payment_link_id if order.status == OrderStatus.awaiting_payment else None
        moved = await transition_order(db, order.id, OrderStatus.cancelled, expected={order.status},
                                       action="cancelled_by_student", cancel_reason="student_cancelled")
        if moved is None:
            return text(messages.NO_ACTIVE_ORDER)
        await _reset_conversation(turn)
        await db.commit()
        if link:
            await cancel_razorpay_payment_link(link)
        return text(messages.order_cancelled_unpaid(ref))

    in_time = (order.status == OrderStatus.confirmed and order.cancel_deadline is not None
               and now < _utc(order.cancel_deadline))
    if not in_time:
        shop = await db.get(Shop, order.shop_id)
        return text(messages.cancel_too_late(ref, shop.name, messages.clock(order.cancel_deadline),
                                             messages.clock(order.pickup_deadline)))

    moved = await transition_order(db, order.id, OrderStatus.cancelled, expected={OrderStatus.confirmed},
                                   action="cancelled_by_student", cancel_reason="student_cancelled")
    if moved is None:
        return text(messages.NO_ACTIVE_ORDER)
    refund = await start_refund(db, order_id=order.id, payment_id=order.razorpay_payment_id,
                                amount=order.checkout_amount, reason="student_cancelled")
    await _reset_conversation(turn)
    await db.commit()
    refund_id, amount = None, order.checkout_amount
    if refund is not None:
        outcome = await execute_refund(db, refund.id)
        refund_id = outcome.razorpay_refund_id if outcome.status == "processed" else None
        amount = outcome.amount
    return text(messages.student_cancelled_paid(ref, amount, refund_id))


async def handle(turn: Turn) -> Reply:
    stmt = (
        select(Order)
        .where(Order.phone_number.in_(phone_variants(turn.phone_number)), Order.status.in_(CANCELLABLE))
        .order_by(Order.created_at.desc(), Order.order_number.desc())
    )
    active_order = (await turn.db.execute(stmt)).scalars().first()
    if not active_order:
        return text(messages.NO_ACTIVE_ORDER)

    if active_order.pickup_slot_id is not None:
        return await _cancel_slot_order(turn, active_order)

    # Older orders: commits on its own and sends the order's own cancellation notice first.
    cancel_result = await calculate_and_process_order_cancellation(turn.db, active_order)

    ref_str = active_order.order_number or str(active_order.id)[-6:].upper()
    reply = text(messages.order_cancelled(
        ref_str,
        cancel_result.get("cancellation_type", "pre_prep"),
        cancel_result.get("refund_amount", 0.0),
        cancel_result.get("refund_id") or "N/A",
    ))
    reply.extra["cancellation_result"] = cancel_result
    return reply
