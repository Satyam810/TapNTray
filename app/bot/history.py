"""
The student's own orders, read for the main menu: the status line of the latest active order
(docs/plans/pickup-slots-v2.md Task 10) and the paid orders that Reorder lists.
Orders are found by any spelling of the student's number.
"""
import math
from datetime import date, datetime, timezone

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot import messages
from app.bot.slots import format_slot_time_ampm
from app.core.config import settings
from app.core.phone import phone_variants
from app.models import Order, OrderItem, OrderStatus, Shop
from app.orders.links import receipt_url
from app.slots.engine import ist_now

ACTIVE = (
    OrderStatus.pending_vendor, OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment,
    OrderStatus.confirmed, OrderStatus.scheduled, OrderStatus.preparing, OrderStatus.ready,
)
# Paid at some point and not cancelled: what Reorder offers
PAID = (
    OrderStatus.confirmed, OrderStatus.scheduled, OrderStatus.preparing, OrderStatus.ready,
    OrderStatus.picked_up, OrderStatus.abandoned,
)
REORDER_LIMIT = 5


def order_ref(order: Order):
    return order.order_number or str(order.id)[-6:].upper()


def _ready_time(order: Order) -> str | None:
    return format_slot_time_ampm(order.scheduled_slot_start) if order.scheduled_slot_start else None


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def order_day(order: Order) -> date:
    """The IST day the order is for: its pickup time, else the day it was made."""
    return ist_now(_utc(order.ready_by or order.scheduled_date or order.created_at)).date()


async def latest_active_order_today(db: AsyncSession, phone: str, now_utc: datetime) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.phone_number.in_(phone_variants(phone)), Order.status.in_(ACTIVE))
        .order_by(Order.created_at.desc(), Order.order_number.desc())
        .execution_options(populate_existing=True)
    )
    today = ist_now(now_utc).date()
    return next((o for o in (await db.execute(stmt)).scalars() if order_day(o) == today), None)


async def status_notice(db: AsyncSession, phone: str) -> str | None:
    """One line about the student's latest active order for today, matching its real status; or None."""
    now = datetime.now(timezone.utc)
    order = await latest_active_order_today(db, phone, now)
    if order is None:
        return None
    ref = order_ref(order)
    if order.status in (OrderStatus.confirmed, OrderStatus.scheduled, OrderStatus.preparing):
        return messages.status_confirmed(ref, _ready_time(order))
    if order.status == OrderStatus.ready:
        return messages.status_ready(ref, receipt_url(order.id))
    if order.status in (OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment):
        if order.payment_expires_at is None:
            return messages.status_pay(ref, order.checkout_amount, settings.PAYMENT_WINDOW_MINUTES,
                                       order.payment_link_url)
        left = (_utc(order.payment_expires_at) - now).total_seconds()
        if left <= 0:
            return None   # the pay window has closed; the expiry job drops the order
        return messages.status_pay(ref, order.checkout_amount, max(1, math.ceil(left / 60)), order.payment_link_url)
    shop_name = await db.scalar(select(Shop.name).where(Shop.id == order.shop_id))
    return messages.status_waiting(ref, shop_name)


async def has_paid_orders(db: AsyncSession, phone: str) -> bool:
    return bool(await db.scalar(select(exists().where(
        Order.phone_number.in_(phone_variants(phone)), Order.status.in_(PAID)))))


async def paid_orders(db: AsyncSession, phone: str, limit: int = REORDER_LIMIT) -> list[Order]:
    """Newest first, with their lines, items and shop loaded."""
    stmt = (
        select(Order)
        .where(Order.phone_number.in_(phone_variants(phone)), Order.status.in_(PAID))
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item), selectinload(Order.shop))
        .order_by(Order.created_at.desc(), Order.order_number.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())
