"""Pickup slot grid, open-slot calculation and slot parsing for scheduled orders."""
import logging
import re
import uuid
from datetime import datetime, timezone, timedelta, time

from sqlalchemy import select, func, cast, String
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.parsing import parse_item_selection
from app.models import MenuItem, Order, OrderItem, ItemSlotOverride

logger = logging.getLogger("app.bot.slots")


SLOTS_GRID = [
    ("09:00", "09:30"), ("09:30", "10:00"), ("10:00", "10:30"), ("10:30", "11:00"),
    ("11:00", "11:30"), ("11:30", "12:00"), ("12:00", "12:30"), ("12:30", "13:00"),
    ("13:00", "13:30"), ("13:30", "14:00"), ("14:00", "14:30"), ("14:30", "15:00"),
    ("15:00", "15:30"), ("15:30", "16:00"), ("16:00", "16:30"), ("16:30", "17:00")
]


def parse_time_to_minutes(text_str: str) -> int | None:
    text = text_str.strip().lower()
    m = re.search(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?', text)
    if not m:
        return None
    hours = int(m.group(1))
    minutes = int(m.group(2)) if m.group(2) else 0
    ampm = m.group(3)

    if ampm == "pm" and hours < 12:
        hours += 12
    elif ampm == "am" and hours == 12:
        hours = 0
    elif not ampm and hours < 8:
        hours += 12

    return hours * 60 + minutes


def format_slot_time_ampm(slot_time_24h: str) -> str:
    try:
        h, m = map(int, slot_time_24h.split(":"))
        t = time(h, m)
        return t.strftime("%I:%M %p").lstrip("0")
    except Exception:
        return slot_time_24h


async def get_open_slots_for_cart(
    db: AsyncSession,
    shop_id: uuid.UUID,
    active_items: dict,
    target_date=None
) -> list[tuple[str, str]]:
    """
    Returns available (slot_start, slot_end) time pairs for target_date (default today),
    filtered by:
    1. Past time slots (+15 min buffer) if target_date is today.
    2. Per-item slot capacity limits (checking ItemSlotOverride or MenuItem.default_slot_capacity).
    Fully safe & resilient: gracefully handles missing columns/tables on production DB.
    """
    if not shop_id or not active_items:
        return []

    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    if target_date is None:
        target_date = now_ist.date()

    is_today = (target_date == now_ist.date())

    # Extract valid item UUIDs from cart
    item_ids = []
    for k, entry in active_items.items():
        if isinstance(entry, dict) and "menu_item_id" in entry:
            try:
                item_ids.append(uuid.UUID(str(entry["menu_item_id"])))
            except (ValueError, TypeError):
                pass

    if not item_ids:
        return []

    # 1. Map menu item IDs to default capacity from database (defaulting to 5 if unconfigured/unreadable)
    menu_items_map = {}
    try:
        menu_stmt = select(MenuItem.id, MenuItem.default_slot_capacity).where(MenuItem.id.in_(item_ids))
        menu_res = await db.execute(menu_stmt)
        for row in menu_res.all():
            if row[0]:
                menu_items_map[row[0]] = row[1]
    except Exception as ex:
        logger.warning(f"Could not load menu items in slot calculation: {ex}")
        try:
            await db.rollback()
        except Exception:
            pass
        for i_id in item_ids:
            menu_items_map[i_id] = 5

    # 2. Load slot overrides using primitive column select
    overrides_map = {}
    try:
        overrides_stmt = select(
            ItemSlotOverride.menu_item_id,
            ItemSlotOverride.slot_start_time,
            ItemSlotOverride.override_capacity
        ).where(ItemSlotOverride.menu_item_id.in_(item_ids))
        overrides_res = await db.execute(overrides_stmt)
        for row in overrides_res.all():
            if row[0] and row[1]:
                overrides_map[(row[0], row[1])] = row[2]
    except Exception as ex:
        logger.warning(f"Could not load item slot overrides: {ex}")
        try:
            await db.rollback()
        except Exception:
            pass
        overrides_map = {}

    # 3. Load existing slot bookings using primitive column select & cast status to String
    start_dt = datetime.combine(target_date, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(target_date, time.max, tzinfo=timezone.utc)

    bookings_map = {}
    try:
        stmt_bookings = (
            select(Order.scheduled_slot_start, OrderItem.menu_item_id, func.sum(OrderItem.qty))
            .join(OrderItem, Order.id == OrderItem.order_id)
            .where(
                Order.shop_id == shop_id,
                Order.scheduled_date >= start_dt,
                Order.scheduled_date <= end_dt,
                cast(Order.status, String).in_([
                    "scheduled",
                    "scheduled_awaiting_payment",
                    "confirmed",
                    "preparing",
                    "ready",
                    "picked_up"
                ])
            )
            .group_by(Order.scheduled_slot_start, OrderItem.menu_item_id)
        )
        bookings_res = await db.execute(stmt_bookings)
        for r in bookings_res.all():
            if r[0] and r[1]:
                qty_val = int(r[2]) if r[2] is not None else 0
                bookings_map[(r[0], r[1])] = qty_val
    except Exception as ex:
        logger.warning(f"Could not load existing slot bookings: {ex}")
        try:
            await db.rollback()
        except Exception:
            pass
        bookings_map = {}

    open_slots = []
    now_mins = now_ist.hour * 60 + now_ist.minute
    if is_today and now_mins >= (17 * 60):
        # After 5:00 PM, today's operating hours are over -> show ONLY tomorrow
        return []

    for slot_start, slot_end in SLOTS_GRID:
        if is_today:
            # During daytime operating hours (7 AM - 5 PM), filter out past slots (+15 min buffer)
            if now_mins >= (7 * 60):
                slot_mins = parse_time_to_minutes(slot_start)
                if slot_mins is not None and slot_mins <= (now_mins + 15):
                    continue

        slot_is_open = True
        for k, entry in active_items.items():
            if not isinstance(entry, dict) or "menu_item_id" not in entry:
                continue
            try:
                mi_id = uuid.UUID(str(entry["menu_item_id"]))
            except (ValueError, TypeError):
                continue
            requested_qty = int(entry.get("qty", 1))

            if (mi_id, slot_start) in overrides_map:
                max_cap = overrides_map[(mi_id, slot_start)]
            else:
                max_cap = menu_items_map.get(mi_id, 5)

            if max_cap is not None:
                already_booked = bookings_map.get((slot_start, mi_id), 0)
                if (already_booked + requested_qty) > max_cap:
                    slot_is_open = False
                    break

        if slot_is_open:
            open_slots.append((slot_start, slot_end))

    return open_slots


async def is_shop_has_scheduled_availability(db: AsyncSession, shop_id: uuid.UUID) -> bool:
    """
    Early Gatekeeper Check: Returns True if the shop has at least 1 open pickup slot.
    Daytime (7 AM - 5 PM): Checks Today's remaining slots.
    Nighttime (5 PM - 7 AM): Checks Tomorrow's slots.
    """
    try:
        item_stmt = select(MenuItem.id).where(MenuItem.shop_id == shop_id, MenuItem.is_active == True)
        items = (await db.execute(item_stmt)).scalars().all()
        if not items:
            return False
        # Create a dummy cart entry with the shop's first item to check shop slot opening
        dummy_cart = {str(items[0]): {"menu_item_id": str(items[0]), "qty": 1}}

        ist = timezone(timedelta(hours=5, minutes=30))
        now_ist = datetime.now(ist)
        now_mins = now_ist.hour * 60 + now_ist.minute
        is_night_time = (now_mins >= (17 * 60) or now_mins < (7 * 60))

        if is_night_time:
            target_dt = now_ist.date() + timedelta(days=1) if now_mins >= (17 * 60) else now_ist.date()
        else:
            target_dt = now_ist.date()

        slots = await get_open_slots_for_cart(db, shop_id, dummy_cart, target_date=target_dt)
        return len(slots or []) > 0
    except Exception as ex:
        logger.warning(f"Error checking shop scheduled availability: {ex}")
        return True


IST_OFFSET = timezone(timedelta(hours=5, minutes=30))


async def compute_checkout_slots(db: AsyncSession, shop_id: uuid.UUID, active_items: dict) -> list[dict]:
    """
    Slots offered at checkout. Day time (7 AM to 5 PM): today's remaining slots only.
    Night time (5 PM to 7 AM): the next service day's slots, labelled "Tomorrow".
    """
    now_ist = datetime.now(IST_OFFSET)
    now_mins = now_ist.hour * 60 + now_ist.minute
    is_night_time = (now_mins >= (17 * 60) or now_mins < (7 * 60))

    if is_night_time:
        target_date = now_ist.date() + timedelta(days=1) if now_mins >= (17 * 60) else now_ist.date()
        date_label = "Tomorrow"
    else:
        target_date = now_ist.date()
        date_label = "Today"

    open_slots = await get_open_slots_for_cart(db, shop_id, active_items, target_date=target_date)
    return [
        {
            "date_str": target_date.strftime("%Y-%m-%d"),
            "date_label": date_label,
            "slot_start": s_start,
            "slot_end": s_end,
        }
        for s_start, s_end in (open_slots or [])
    ]


def offered_slots(cart: dict) -> list[dict]:
    """Slots stored in the cart at checkout; also reads the older "open_slots" cart format."""
    all_slots = cart.get("open_slots_data", [])
    if not all_slots and "open_slots" in cart:
        t_str = cart.get("scheduled_date_str", datetime.now(IST_OFFSET).strftime("%Y-%m-%d"))
        all_slots = [{"date_str": t_str, "date_label": "Today", "slot_start": s[0], "slot_end": s[1]} for s in cart["open_slots"]]
    return all_slots


def pick_slot(message_text: str, clean_text: str, all_slots: list[dict]) -> dict | None:
    """A slot number from the list, else the slot whose start is nearest to a typed time."""
    selection = parse_item_selection(message_text)
    if selection and 1 <= selection[0] <= len(all_slots):
        return all_slots[selection[0] - 1]

    input_mins = parse_time_to_minutes(clean_text)
    if input_mins is None or not all_slots:
        return None
    best_item = None
    min_diff = float("inf")
    for s_item in all_slots:
        s_mins = parse_time_to_minutes(s_item["slot_start"])
        if s_mins is not None:
            diff = abs(s_mins - input_mins)
            if diff < min_diff:
                min_diff = diff
                best_item = s_item
    return best_item
