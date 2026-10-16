"""
The student's own orders, read for the main menu: the status line of the latest active order
(docs/plans/pickup-slots-v2.md Task 10) and the paid orders that Reorder lists.
Orders are found by any spelling of the student's number.
"""
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot import messages
from app.bot.slots import format_slot_time_ampm
from app.core.phone import phone_variants
from app.models import Order, OrderItem, OrderStatus, Shop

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


async def latest_active_order(db: AsyncSession, phone: str) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.phone_number.in_(phone_variants(phone)), Order.status.in_(ACTIVE))
        .order_by(Order.created_at.desc(), Order.order_number.desc())
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalars().first()


async def status_notice(db: AsyncSession, phone: str) -> str | None:
    """One line about the student's latest active order, or None."""
    order = await latest_active_order(db, phone)
    if order is None:
        return None
    ref = order_ref(order)
    if order.status in (OrderStatus.confirmed, OrderStatus.scheduled):
        return messages.already_paid(ref, _ready_time(order))
    if order.status == OrderStatus.preparing:
        return messages.status_preparing(ref, _ready_time(order))
    if order.status in (OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment):
        pay_by = messages.clock(order.payment_expires_at) if order.payment_expires_at else None
        return messages.status_awaiting_payment(ref, pay_by)
    shop_name = await db.scalar(select(Shop.name).where(Shop.id == order.shop_id))
    if order.status == OrderStatus.ready:
        deadline = messages.clock(order.pickup_deadline) if order.pickup_deadline else None
        return messages.status_ready(ref, shop_name, deadline)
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
