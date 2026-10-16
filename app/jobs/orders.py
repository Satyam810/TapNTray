"""
Order jobs. Each takes (session_factory, now_utc), returns how many orders it changed, and:
1. holds the job's advisory lock for the whole run (app/jobs/locks.py);
2. changes each order with a conditional transition (or UPDATE ... WHERE ... RETURNING);
3. commits that order, and only then sends its WhatsApp message. A failed send is logged and
   never retried, and never undoes or repeats the change.
Orders from the old flow (no pickup slot) keep their old rules and wording until the old
flow is removed (plan Task 14).
"""
import logging
import uuid
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import and_, delete, or_, select, update

from app.bot import messages
from app.bot.notify import notify_request_declined
from app.core.config import settings
from app.core.events import manager
from app.core.rate_limiter import cleanup_old_rate_limit_attempts
from app.jobs import locks
from app.jobs.locks import job_lock
from app.models import Order, OrderStatus, PaymentEvent, ProcessedWhatsAppMessage, Shop
from app.orders.refunds import retry_pending_refunds
from app.orders.transitions import transition_order
from app.orders.vendor_actions import decline_request, order_ref
from app.services.payment import cancel_razorpay_payment_link
from app.services.whatsapp import send_order_whatsapp
from app.slots.engine import IST

logger = logging.getLogger("app.jobs.orders")

BATCH = 100
REMIND_STATUSES = (OrderStatus.scheduled, OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready)
NO_SHOW_STATUSES = (OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _notify(order: Order, text: str) -> None:
    try:
        await send_order_whatsapp(order, text)
    except Exception as err:
        logger.error(f"Message for order {order.id} failed (the change itself is saved): {err}")


async def _ids(db, stmt) -> list[uuid.UUID]:
    return list((await db.execute(stmt.order_by(Order.created_at).limit(BATCH))).scalars().all())


def _old_flow_slot_start(order: Order) -> datetime | None:
    """IST start of an old-flow scheduled order (scheduled_date is the IST date at UTC midnight)."""
    if not order.scheduled_slot_start or order.scheduled_date is None:
        return None
    try:
        h, m = map(int, order.scheduled_slot_start.split(":"))
    except ValueError:
        return None
    return datetime.combine(order.scheduled_date.date(), time(h, m), tzinfo=IST)


# ── 1. requests the vendor didn't answer ──

async def expire_requests(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.EXPIRE_REQUESTS) as got:
        if not got:
            return 0
        async with session_factory() as db:
            old_cutoff = now_utc - timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)
            ids = await _ids(db, select(Order.id).where(
                Order.status == OrderStatus.pending_vendor,
                or_(Order.request_expires_at <= now_utc,
                    and_(Order.request_expires_at.is_(None), Order.created_at < old_cutoff)),
            ))
            changed = 0
            for order_id in ids:
                declined = await decline_request(db, order_id, timed_out=True, staff_id=None, now_utc=now_utc)
                if declined is None:
                    await db.rollback()
                    continue
                await db.commit()
                changed += 1
                manager.notify(declined.shop_id, "refresh")
                try:
                    await notify_request_declined(db, declined, timed_out=True, now_utc=now_utc)
                except Exception as err:
                    logger.error(f"Telling the student about expired request {order_id} failed: {err}")
            return changed


# ── 2. accepted orders not paid in the pay window ──

async def expire_unpaid(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.EXPIRE_UNPAID) as got:
        if not got:
            return 0
        async with session_factory() as db:
            old_cutoff = now_utc - timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
            ids = await _ids(db, select(Order.id).where(
                Order.status.in_([OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment]),
                or_(Order.payment_expires_at <= now_utc,
                    and_(Order.payment_expires_at.is_(None), Order.updated_at < old_cutoff)),
            ))
            changed = 0
            for order_id in ids:
                order = await db.get(Order, order_id)
                moved = await transition_order(db, order_id, OrderStatus.payment_expired, expected={order.status},
                                               action="payment_expired")
                if moved is None:
                    await db.rollback()
                    continue
                link = moved.razorpay_payment_link_id
                await db.commit()
                changed += 1
                manager.notify(moved.shop_id, "refresh")
                if link:
                    await cancel_razorpay_payment_link(link)   # best effort; a late payment is refunded anyway
                if moved.pickup_slot_id is not None:
                    text = messages.payment_window_closed(order_ref(moved), messages.clock(moved.ready_by),
                                                          settings.PAYMENT_WINDOW_MINUTES)
                else:
                    text = (f"Your payment window for order #{moved.order_number} has closed. "
                            "Please re-order if you still wish to purchase.")
                await _notify(moved, text)
            return changed


# ── 3. reminder before the slot: marked as sent first, then sent once ──

async def send_reminders(session_factory, now_utc: datetime) -> int:
    lead = timedelta(minutes=settings.REMINDER_LEAD_MINUTES)
    async with job_lock(session_factory, locks.SEND_REMINDERS) as got:
        if not got:
            return 0
        async with session_factory() as db:
            candidates = (await db.execute(
                select(Order).where(
                    Order.status.in_(REMIND_STATUSES),
                    Order.reminder_sent.is_(False),
                    or_(and_(Order.ready_by.isnot(None), Order.ready_by <= now_utc + lead),
                        and_(Order.ready_by.is_(None), Order.scheduled_slot_start.isnot(None))),
                ).order_by(Order.created_at).limit(BATCH)
            )).scalars().all()
            changed = 0
            for order in candidates:
                if order.ready_by is not None:     # accept-first order
                    if order.status == OrderStatus.scheduled or (
                            order.pickup_deadline is not None and now_utc >= _utc(order.pickup_deadline)):
                        continue
                else:                              # old flow: due 10 min before the slot, no end
                    start = _old_flow_slot_start(order)
                    if start is None or now_utc < start - lead:
                        continue
                claimed = (await db.execute(
                    update(Order).where(Order.id == order.id, Order.reminder_sent.is_(False))
                    .values(reminder_sent=True, reminder_sent_at=now_utc)
                    .returning(Order.id).execution_options(synchronize_session=False)
                )).scalar_one_or_none()
                await db.commit()
                if claimed is None:
                    continue
                changed += 1
                if order.ready_by is not None:
                    shop = await db.get(Shop, order.shop_id)
                    text = messages.pickup_reminder(order_ref(order), shop.name, messages.clock(order.ready_by),
                                                    messages.clock(order.pickup_deadline))
                else:
                    text = (f"Reminder: Your scheduled order #{order_ref(order)} for slot "
                            f"{order.scheduled_slot_start}-{order.scheduled_slot_end} will be ready soon!")
                await _notify(order, text)
            return changed


# ── 4. not collected: slot end + grace (accept-first), or ready too long (old flow) ──

async def mark_no_shows(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.MARK_NO_SHOWS) as got:
        if not got:
            return 0
        async with session_factory() as db:
            old_cutoff = now_utc - timedelta(minutes=settings.ORDER_PICKUP_TIMEOUT_MINUTES)
            ids = await _ids(db, select(Order.id).where(or_(
                and_(Order.pickup_deadline.isnot(None), Order.pickup_deadline < now_utc,
                     Order.status.in_(NO_SHOW_STATUSES)),
                and_(Order.pickup_deadline.is_(None), Order.status == OrderStatus.ready, Order.updated_at < old_cutoff),
            )))
            changed = 0
            for order_id in ids:
                order = await db.get(Order, order_id)
                new_flow = order.pickup_deadline is not None
                moved = await transition_order(db, order_id, OrderStatus.abandoned, expected={order.status},
                                               action="no_show" if new_flow else "abandoned")
                if moved is None:
                    await db.rollback()
                    continue
                await db.commit()
                changed += 1
                manager.notify(moved.shop_id, "refresh")
                if new_flow:
                    text = messages.not_collected(order_ref(moved), messages.clock(moved.pickup_deadline))
                else:
                    text = (f"Your order #{moved.order_number} was not collected within the pickup window and has "
                            "been marked as unclaimed. Please contact the shop if this is a mistake.")
                await _notify(moved, text)
            return changed


# ── 5. refunds Razorpay hasn't accepted yet ──

async def retry_refunds(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.RETRY_REFUNDS) as got:
        if not got:
            return 0
        async with session_factory() as db:
            return await retry_pending_refunds(db, now_utc)


# ── old flow: scheduled orders move to the kitchen 20 minutes before their slot ──

async def activate_old_scheduled(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.ACTIVATE_OLD_SCHEDULED) as got:
        if not got:
            return 0
        async with session_factory() as db:
            candidates = (await db.execute(
                select(Order).where(Order.status == OrderStatus.scheduled, Order.scheduled_slot_start.isnot(None))
                .order_by(Order.created_at).limit(BATCH)
            )).scalars().all()
            changed = 0
            for order in candidates:
                start = _old_flow_slot_start(order)
                if start is None or now_utc < start - timedelta(minutes=20):
                    continue
                moved = await transition_order(db, order.id, OrderStatus.confirmed, expected={OrderStatus.scheduled},
                                               action="auto_activated_prep")
                if moved is None:
                    await db.rollback()
                    continue
                await db.commit()
                changed += 1
                manager.notify(moved.shop_id, "refresh")
            return changed


# ── housekeeping ──

async def cleanup(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.CLEANUP) as got:
        if not got:
            return 0
        async with session_factory() as db:
            cutoff = now_utc - timedelta(days=2)
            a = await db.execute(delete(ProcessedWhatsAppMessage).where(ProcessedWhatsAppMessage.received_at < cutoff))
            b = await db.execute(delete(PaymentEvent).where(PaymentEvent.received_at < cutoff))
            await db.commit()
            await cleanup_old_rate_limit_attempts(db, hours=48)
            return (a.rowcount or 0) + (b.rowcount or 0)
