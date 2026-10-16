"""
What a shop's slots look like today: which can be booked, each slot's order limit, how many
orders hold a spot, and whether a given cart still fits (item caps). Read-only.

Usage is always counted from orders (status in HOLDING), never from a stored counter, so
expired, rejected and cancelled orders free their spot without any release step.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import (
    ItemSlotOverride, MenuItem, Order, OrderItem, OrderStatus, PickupSlot, Shop, ShopCapacityRule, ShopOpeningHours,
)
from app.slots.engine import (
    CapacityRule, FillLevel, SlotTime, bookable_slots, effective_lead, effective_limit, fill_level, generate_slots,
    ist_now, windows_for_day,
)

# Accepted orders (paid or still inside the pay window) and finished ones hold a spot;
# requests (pending_vendor) don't until the vendor accepts them.
HOLDING: frozenset[OrderStatus] = frozenset({
    OrderStatus.awaiting_payment,
    OrderStatus.confirmed,
    OrderStatus.preparing,
    OrderStatus.ready,
    OrderStatus.picked_up,
    OrderStatus.abandoned,
})

Cart = dict[uuid.UUID, int]  # menu_item_id -> quantity


@dataclass(frozen=True)
class SlotView:
    slot: SlotTime
    limit: int
    used: int
    fill: FillLevel
    room_for_cart: bool   # an auto-accept would fit: orders under the limit and item caps allow the cart


@dataclass
class ShopDay:
    """Everything needed to judge one shop's slots on one IST day."""
    shop: Shop
    day: date
    slots: list[SlotTime]
    rules: list[CapacityRule]
    overrides: dict[time, int | None]   # slot start -> pickup_slots.capacity_override


@dataclass
class ItemCaps:
    defaults: dict[uuid.UUID, int | None]        # menu_items.default_slot_capacity (None = no cap)
    per_slot: dict[tuple[uuid.UUID, str], int]   # (item, "HH:MM") -> item_slot_overrides capacity

    def cap(self, item_id: uuid.UUID, slot: SlotTime) -> int | None:
        return self.per_slot.get((item_id, slot.start.strftime("%H:%M")), self.defaults.get(item_id))


def booking_opens_at() -> time:
    return time.fromisoformat(settings.SLOT_BOOKING_OPENS_AT)


def shop_lead(shop: Shop) -> int:
    return effective_lead(shop.prep_lead_minutes, shop.busy_extra_minutes)


async def load_shop_day(db: AsyncSession, shop: Shop, day: date) -> ShopDay:
    hours = (await db.execute(
        select(ShopOpeningHours.weekday, ShopOpeningHours.opens_at, ShopOpeningHours.closes_at)
        .where(ShopOpeningHours.shop_id == shop.id)
    )).all()
    rules = (await db.execute(select(ShopCapacityRule).where(ShopCapacityRule.shop_id == shop.id))).scalars().all()
    overrides = (await db.execute(
        select(PickupSlot.starts_at, PickupSlot.capacity_override)
        .where(PickupSlot.shop_id == shop.id, PickupSlot.slot_date == day)
    )).all()
    weekday = day.weekday()
    return ShopDay(
        shop=shop,
        day=day,
        slots=generate_slots(windows_for_day([tuple(h) for h in hours], weekday), shop.slot_length_minutes),
        rules=[CapacityRule(r.weekday, r.starts_at, r.ends_at, r.max_orders) for r in rules],
        overrides={start: override for start, override in overrides},
    )


def slot_limit(plan: ShopDay, slot: SlotTime, override: int | None) -> int:
    return effective_limit(slot, plan.day.weekday(), plan.shop.max_orders_per_slot, plan.rules, override)


async def orders_used(db: AsyncSession, shop_id: uuid.UUID, day: date) -> dict[time, int]:
    rows = await db.execute(
        select(PickupSlot.starts_at, func.count(Order.id))
        .join(Order, Order.pickup_slot_id == PickupSlot.id)
        .where(PickupSlot.shop_id == shop_id, PickupSlot.slot_date == day, Order.status.in_(HOLDING))
        .group_by(PickupSlot.starts_at)
    )
    return {start: n for start, n in rows.all()}


async def item_units_used(db: AsyncSession, shop_id: uuid.UUID, day: date,
                          item_ids: list[uuid.UUID]) -> dict[tuple[time, uuid.UUID], int]:
    if not item_ids:
        return {}
    rows = await db.execute(
        select(PickupSlot.starts_at, OrderItem.menu_item_id, func.sum(OrderItem.qty))
        .join(Order, Order.pickup_slot_id == PickupSlot.id)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(PickupSlot.shop_id == shop_id, PickupSlot.slot_date == day, Order.status.in_(HOLDING),
               OrderItem.menu_item_id.in_(item_ids))
        .group_by(PickupSlot.starts_at, OrderItem.menu_item_id)
    )
    return {(start, item_id): int(qty or 0) for start, item_id, qty in rows.all()}


async def load_item_caps(db: AsyncSession, item_ids: list[uuid.UUID]) -> ItemCaps:
    if not item_ids:
        return ItemCaps({}, {})
    defaults = (await db.execute(
        select(MenuItem.id, MenuItem.default_slot_capacity).where(MenuItem.id.in_(item_ids))
    )).all()
    per_slot = (await db.execute(
        select(ItemSlotOverride.menu_item_id, ItemSlotOverride.slot_start_time, ItemSlotOverride.override_capacity)
        .where(ItemSlotOverride.menu_item_id.in_(item_ids))
    )).all()
    return ItemCaps({i: c for i, c in defaults}, {(i, start): c for i, start, c in per_slot})


def cart_fits(slot: SlotTime, cart: Cart, caps: ItemCaps, units_used: dict[tuple[time, uuid.UUID], int]) -> bool:
    for item_id, qty in cart.items():
        cap = caps.cap(item_id, slot)
        if cap is not None and units_used.get((slot.start, item_id), 0) + qty > cap:
            return False
    return True


async def slots_for_today(db: AsyncSession, shop: Shop, cart: Cart | None, now_utc: datetime) -> list[SlotView]:
    """
    Today's (IST) slots a student can still choose, in time order. Slots the vendor stopped
    are included with fill "stopped" (room_for_cart False) so the caller can show or skip them.
    """
    now = ist_now(now_utc)
    plan = await load_shop_day(db, shop, now.date())
    slots = bookable_slots(plan.slots, now, shop_lead(shop), booking_opens_at())
    if not slots:
        return []
    cart = cart or {}
    used = await orders_used(db, shop.id, plan.day)
    caps = await load_item_caps(db, list(cart))
    units = await item_units_used(db, shop.id, plan.day, list(cart))

    views = []
    for slot in slots:
        override = plan.overrides.get(slot.start)
        stopped = override == 0
        limit = slot_limit(plan, slot, override)
        n = used.get(slot.start, 0)
        views.append(SlotView(
            slot=slot,
            limit=limit,
            used=n,
            fill=fill_level(limit, n, settings.SLOT_FEW_LEFT_THRESHOLD, stopped=stopped),
            room_for_cart=not stopped and n < limit and cart_fits(slot, cart, caps, units),
        ))
    return views


async def shop_has_slots_today(db: AsyncSession, shop: Shop, now_utc: datetime) -> bool:
    """Online orders are open and at least one slot can still be chosen today (full slots count: requests)."""
    if not shop.is_accepting_orders:
        return False
    return any(v.fill != "stopped" for v in await slots_for_today(db, shop, None, now_utc))


def asap(views: list[SlotView]) -> SlotView | None:
    """The first slot with room for the cart; if every slot is full, the first open one (a request)."""
    open_slots = [v for v in views if v.fill != "stopped"]
    return next((v for v in open_slots if v.room_for_cart), open_slots[0] if open_slots else None)


async def open_shop_ids(db: AsyncSession, shops: list[Shop], now_utc: datetime) -> set[uuid.UUID]:
    """
    shop_has_slots_today for a whole shop list in two queries (the bot's shop list): online
    orders open and at least one slot today the vendor hasn't stopped. A shop without opening
    hours has no slots, so it is closed.
    """
    candidates = [s for s in shops if s.is_accepting_orders]
    if not candidates:
        return set()
    now = ist_now(now_utc)
    ids = [s.id for s in candidates]
    hours: dict[uuid.UUID, list[tuple]] = {}
    for shop_id, weekday, opens, closes in (await db.execute(
        select(ShopOpeningHours.shop_id, ShopOpeningHours.weekday, ShopOpeningHours.opens_at,
               ShopOpeningHours.closes_at).where(ShopOpeningHours.shop_id.in_(ids))
    )).all():
        hours.setdefault(shop_id, []).append((weekday, opens, closes))
    stopped = set((await db.execute(
        select(PickupSlot.shop_id, PickupSlot.starts_at)
        .where(PickupSlot.shop_id.in_(ids), PickupSlot.slot_date == now.date(), PickupSlot.capacity_override == 0)
    )).all())
    open_ids = set()
    for shop in candidates:
        windows = windows_for_day(hours.get(shop.id, []), now.date().weekday())
        slots = bookable_slots(generate_slots(windows, shop.slot_length_minutes), now, shop_lead(shop),
                               booking_opens_at())
        if any((shop.id, s.start) not in stopped for s in slots):
            open_ids.add(shop.id)
    return open_ids
