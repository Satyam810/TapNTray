"""
book_order: turn a cart and a chosen slot into an order, auto-accepted or sent as a request.

The last-spot guarantee (docs/plans/pickup-slots-v2.md, section 2.4): the pickup_slots row
for (shop, IST day, start) is locked with SELECT ... FOR UPDATE before the slot's orders are
counted. A second booking for the same slot waits at the lock, then counts again (READ
COMMITTED takes a fresh snapshot per statement) and sees the first order, so auto-accepts
never exceed the limit. If there is no room, or the vendor paused auto-accept, the order is
created as a request (pending_vendor) instead; requests don't hold a spot. A vendor's manual
accept of a request is a plain transition_order with no limit check: going over is allowed.

Lock order is always: pickup_slots row, then the shop's order counter, so bookings can't
deadlock. book_order flushes but does not commit; the caller commits (which releases the
lock), and on NotBookable nothing has been written.
"""
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.snapshot import apply_snapshot, quote_for_shop
from app.core.config import settings
from app.menu.stock import is_available
from app.models import AuditLog, MenuItem, Order, OrderItem, OrderStatus, PickupSlot, Shop
from app.orders.numbers import next_order_number
from app.slots.availability import (
    HOLDING, Cart, booking_opens_at, cart_fits, item_units_used, load_item_caps, load_shop_day, shop_lead, slot_limit,
)
from app.slots.engine import SlotTime, bookable_slots, ist_now, slot_datetime_utc
from app.admin.platform import ordering_paused

Reason = Literal["online_closed", "slot_stopped", "not_bookable", "bad_cart"]


class NotBookable(Exception):
    """The order can't be placed at all (not even as a request). Nothing was written."""

    def __init__(self, reason: Reason):
        super().__init__(reason)
        self.reason = reason


@dataclass
class BookingResult:
    order: Order
    auto_accepted: bool


async def _menu_items(db: AsyncSession, shop_id: uuid.UUID, cart: Cart, now_utc: datetime) -> list[MenuItem]:
    if not cart or any(qty <= 0 for qty in cart.values()):
        raise NotBookable("bad_cart")
    items = (await db.execute(select(MenuItem).where(MenuItem.id.in_(list(cart))))).scalars().all()
    if len(items) != len(cart) or any(i.shop_id != shop_id or not is_available(i, now_utc) for i in items):
        raise NotBookable("bad_cart")
    return list(items)


async def _fresh_shop(db: AsyncSession, shop_id: uuid.UUID) -> Shop | None:
    stmt = select(Shop).where(Shop.id == shop_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def _lock_slot_row(db: AsyncSession, shop_id: uuid.UUID, day, slot: SlotTime) -> PickupSlot:
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    await db.execute(
        insert(PickupSlot)
        .values(id=uuid.uuid4(), shop_id=shop_id, slot_date=day, starts_at=slot.start, ends_at=slot.end)
        .on_conflict_do_nothing(index_elements=[PickupSlot.shop_id, PickupSlot.slot_date, PickupSlot.starts_at])
    )
    stmt = (
        select(PickupSlot)
        .where(PickupSlot.shop_id == shop_id, PickupSlot.slot_date == day, PickupSlot.starts_at == slot.start)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one()


async def book_order(
    db: AsyncSession,
    *,
    shop_id: uuid.UUID,
    slot: SlotTime,
    phone: str,
    cart: Cart,
    now_utc: datetime,
) -> BookingResult:
    """Today's (IST) slot only. Raises NotBookable before writing anything."""
    now = ist_now(now_utc)
    day = now.date()

    # ── read-only checks ──
    items = await _menu_items(db, shop_id, cart, now_utc)
    shop = await _fresh_shop(db, shop_id)
    if shop is None:
        raise NotBookable("not_bookable")
    if not shop.is_accepting_orders or await ordering_paused(db):   # admin paused the whole campus
        raise NotBookable("online_closed")
    plan = await load_shop_day(db, shop, day)
    if slot not in bookable_slots(plan.slots, now, shop_lead(shop), booking_opens_at()):
        raise NotBookable("not_bookable")
    if plan.overrides.get(slot.start) == 0:
        raise NotBookable("slot_stopped")

    # ── one booking per slot at a time from here until the caller commits ──
    slot_row = await _lock_slot_row(db, shop_id, day, slot)
    shop = await _fresh_shop(db, shop_id)   # settings may have changed while we waited
    if not shop.is_accepting_orders:
        raise NotBookable("online_closed")
    if slot_row.capacity_override == 0:
        raise NotBookable("slot_stopped")

    used = await db.scalar(
        select(func.count(Order.id)).where(Order.pickup_slot_id == slot_row.id, Order.status.in_(HOLDING))
    )
    caps = await load_item_caps(db, list(cart))
    units = await item_units_used(db, shop_id, day, list(cart))
    room = used < slot_limit(plan, slot, slot_row.capacity_override) and cart_fits(slot, cart, caps, units)
    auto = shop.auto_accept_enabled and room

    ready_by = slot_datetime_utc(day, slot.start)
    order = Order(
        id=uuid.uuid4(),
        student_reg_no="PLACEHOLDER_REG_NO",
        phone_number=phone,
        shop_id=shop_id,
        status=OrderStatus.awaiting_payment if auto else OrderStatus.pending_vendor,
        order_number=await next_order_number(db, shop_id, day),
        pickup_token=secrets.token_urlsafe(32),
        pickup_slot_id=slot_row.id,
        ready_by=ready_by,
        pickup_deadline=slot_datetime_utc(day, slot.end) + timedelta(minutes=settings.PICKUP_GRACE_MINUTES),
        cancel_deadline=ready_by - timedelta(minutes=shop_lead(shop)),
        # Old columns, still read by the current dashboard and jobs until they move to pickup_slot_id
        scheduled_date=datetime.combine(day, time.min, tzinfo=timezone.utc),
        scheduled_slot_start=slot.start.strftime("%H:%M"),
        scheduled_slot_end=slot.end.strftime("%H:%M"),
        reminder_sent=False,
    )
    if auto:
        order.accept_mode = "auto"
        order.accepted_at = now_utc
        order.payment_expires_at = now_utc + timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
    else:
        order.request_expires_at = now_utc + timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)
    # The money snapshot: what this order costs and pays out, fixed now (app/billing/snapshot.py)
    apply_snapshot(order, await quote_for_shop(db, shop, sum((i.current_price * cart[i.id] for i in items), Decimal(0))))
    db.add(order)
    for item in items:
        db.add(OrderItem(
            order_id=order.id,
            menu_item_id=item.id,
            variant_name=item.variant,
            qty=cart[item.id],
            price_at_order_time=item.current_price,
        ))
    db.add(AuditLog(order_id=order.id, staff_id=None, action="placed_auto" if auto else "placed_request"))
    await db.flush()
    return BookingResult(order=order, auto_accepted=auto)
