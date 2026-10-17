"""
The old fixed 30-minute grid and its capacity check, still used by the vendor reschedule
endpoint and the scheduled-orders view in app/api/orders.py for orders from the old flow
(removed in plan Task 14). New orders use app/slots/.
"""
import logging
import re
import uuid
from datetime import datetime, timezone, timedelta, time

from sqlalchemy import select, func, cast, String
from sqlalchemy.ext.asyncio import AsyncSession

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
