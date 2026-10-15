import re
import uuid
import asyncio
import logging
import hmac
import hashlib
import copy
import secrets
from decimal import Decimal
from datetime import datetime, timezone, timedelta, time
from typing import Any, Tuple, Optional, List
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, String
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings, is_placeholder_value
from app.core.logging_utils import mask_phone
from app.core.database import get_db, AsyncSessionLocal
from app.core.events import manager
from app.models import Area, SubArea, Shop, Category, MenuItem, Order, OrderStatus, OrderItem, ConversationState, AuditLog, ItemSlotOverride
from app.services.payment import calculate_checkout_amount, create_razorpay_payment_link
from app.services.whatsapp import (
    send_whatsapp_message,
    send_order_whatsapp,
    send_whatsapp_interactive_buttons,
    send_whatsapp_interactive_list
)

logger = logging.getLogger("app.api.webhook")

processed_message_ids = set()

def deduplicate_message(msg_id: str) -> bool:
    if not msg_id:
        return False
    if msg_id in processed_message_ids:
        return True
    if len(processed_message_ids) > 10000:
        processed_message_ids.clear()
    processed_message_ids.add(msg_id)
    return False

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

def find_nearest_open_slot(user_text: str, open_slots: list[tuple[str, str]]) -> tuple[str, str] | None:
    input_mins = parse_time_to_minutes(user_text)
    if input_mins is None or not open_slots:
        return None

    best_slot = None
    min_diff = float("inf")

    for slot_start, slot_end in open_slots:
        start_mins = parse_time_to_minutes(slot_start)
        if start_mins is not None:
            diff = abs(start_mins - input_mins)
            if diff < min_diff:
                min_diff = diff
                best_slot = (slot_start, slot_end)

    return best_slot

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
    target_date = None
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

IST = ZoneInfo("Asia/Kolkata")
PAGE_SIZE = settings.MENU_PAGINATION_PAGE_SIZE

async def get_next_order_number(db: AsyncSession, shop_id: uuid.UUID) -> int:
    now_ist = datetime.now(IST)
    start_of_today_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    start_of_today_utc = start_of_today_ist.astimezone(timezone.utc)
    
    stmt = (
        select(func.max(Order.order_number))
        .where(
            Order.shop_id == shop_id,
            Order.created_at >= start_of_today_utc
        )
    )
    max_num = (await db.execute(stmt)).scalar()
    return (max_num or 0) + 1

router = APIRouter(prefix="/webhook", tags=["Webhook"])

GREETINGS = {"hi", "hii", "hiii", "hello", "hey", "start", "restart", "menu"}

def get_cart_items(cart_json: dict | None) -> dict:
    if not cart_json:
        return {}
    if "items" in cart_json and isinstance(cart_json["items"], dict):
        return cart_json["items"]
    return cart_json

def parse_whatsapp_payload(payload: dict) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    phone_number = None
    message_text = None
    message_id = None

    try:
        entry = payload.get("entry", [])[0]
        change = entry.get("changes", [])[0]
        val = change.get("value", {})
        
        if "statuses" in val and not val.get("messages"):
            return None, None, None

        msg_list = val.get("messages", [])
        if msg_list:
            msg = msg_list[0]
            phone_number = msg.get("from")
            message_id = msg.get("id")
            msg_type = msg.get("type")

            if msg_type == "text":
                message_text = msg.get("text", {}).get("body")
            elif msg_type == "interactive":
                interactive = msg.get("interactive", {})
                itype = interactive.get("type")
                if itype == "button_reply":
                    reply_obj = interactive.get("button_reply", {})
                    message_text = reply_obj.get("id") or reply_obj.get("title")
                elif itype == "list_reply":
                    reply_obj = interactive.get("list_reply", {})
                    message_text = reply_obj.get("id") or reply_obj.get("title")
            elif msg_type == "button":
                button = msg.get("button", {})
                message_text = button.get("text") or button.get("payload")
            else:
                message_text = "hi"
    except (IndexError, KeyError, TypeError):
        pass

    return phone_number, message_text, message_id

def parse_item_selection(text: str) -> Optional[Tuple[int, int]]:
    cleaned = text.strip().lower().rstrip(".,;")
    match = re.match(r"^(\d+)(?:\s*[x\*]\s*(\d+))?$", cleaned)
    if match:
        try:
            item_idx = int(match.group(1))
            qty = int(match.group(2)) if match.group(2) else 1
            if item_idx > 0 and qty > 0:
                return item_idx, qty
        except ValueError:
            pass

    # Fallback: check if message starts with a digit (e.g. "1. general menu" or "1 general menu")
    start_match = re.match(r"^(\d+)\b", cleaned)
    if start_match:
        try:
            idx = int(start_match.group(1))
            if idx > 0:
                return idx, 1
        except ValueError:
            pass

    return None

async def handle_welcome_flow(phone_number: str, db: AsyncSession) -> str:
    stmt = select(Area).where(Area.is_active == True).order_by(Area.name)
    areas = (await db.execute(stmt)).scalars().all()

    if not areas:
        reply = "Welcome to Tap N Tray! Currently, there are no active areas on campus."
        await send_whatsapp_message(phone_number, reply)
        return reply

    reply = "Welcome to Tap N Tray!\n\nHow would you like to order today?\n\n1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"

    clean_num = phone_number.lstrip('+')
    state_stmt = (
        select(ConversationState)
        .where(ConversationState.phone_number.in_([phone_number, clean_num, f"+{clean_num}"]))
        .order_by(ConversationState.updated_at.desc())
    )
    states = (await db.execute(state_stmt)).scalars().all()

    if states:
        state = states[0]
        if len(states) > 1:
            for dup in states[1:]:
                await db.delete(dup)
        state.current_step = "awaiting_mode"
        state.selected_area_id = None
        state.selected_sub_area_id = None
        state.selected_shop_id = None
        state.selected_category_id = None
        state.cart_json = {}
        state.updated_at = datetime.now(timezone.utc)
        flag_modified(state, "updated_at")
        flag_modified(state, "current_step")
        flag_modified(state, "selected_area_id")
        flag_modified(state, "selected_sub_area_id")
        flag_modified(state, "selected_shop_id")
        flag_modified(state, "selected_category_id")
        flag_modified(state, "cart_json")
    else:
        state = ConversationState(
            phone_number=phone_number,
            current_step="awaiting_mode",
            selected_area_id=None,
            selected_sub_area_id=None,
            selected_shop_id=None,
            selected_category_id=None,
            cart_json={},
            updated_at=datetime.now(timezone.utc)
        )
        db.add(state)

    await db.commit()
    await send_whatsapp_message(phone_number, reply)
    return reply

def safe_float_price(val: Any) -> float:
    if val is None:
        return 0.0
    try:
        return float(val)
    except Exception:
        return 0.0

def get_grouped_distinct_items(items: List[MenuItem]) -> List[dict]:
    """
    Groups menu items by distinct base name, deduplicating identical variants.
    Returns a list of dicts: {"name": str, "variants": [MenuItem]}
    """
    grouped = []
    seen = {}
    for item in items:
        name = (item.name or "Item").strip()
        var_name = (item.variant or "").strip()
        price = safe_float_price(item.current_price)
        var_key = (var_name, price)

        if name not in seen:
            entry = {"name": name, "variants": [item], "seen_var_keys": {var_key}}
            seen[name] = entry
            grouped.append(entry)
        else:
            if var_key not in seen[name]["seen_var_keys"]:
                seen[name]["seen_var_keys"].add(var_key)
                seen[name]["variants"].append(item)
    return grouped

async def get_shop_topping_items(shop_id: uuid.UUID, db: AsyncSession) -> List[MenuItem]:
    """
    Returns active topping items for a shop if it has a Topping/Toppings category,
    deduplicated by distinct item name and price.
    """
    stmt = select(Category).where(
        Category.shop_id == shop_id,
        Category.name.ilike("%topping%"),
        Category.is_active == True
    )
    cats = (await db.execute(stmt)).scalars().all()
    if not cats:
        return []
    cat_ids = [c.id for c in cats]
    item_stmt = select(MenuItem).where(
        MenuItem.category_id.in_(cat_ids),
        MenuItem.is_active == True
    ).order_by(MenuItem.current_price, MenuItem.name)
    raw_items = (await db.execute(item_stmt)).scalars().all()

    dedup_toppings = []
    seen = set()
    for item in raw_items:
        key = ((item.name or "").strip().lower(), safe_float_price(item.current_price))
        if key not in seen:
            seen.add(key)
            dedup_toppings.append(item)

    return dedup_toppings

def render_menu_page(grouped_items: List[dict], cat_name: str, page: int, total_pages: int) -> str:
    start_idx = (page - 1) * PAGE_SIZE
    end_idx = min(start_idx + PAGE_SIZE, len(grouped_items))
    page_items = grouped_items[start_idx:end_idx]

    header = f"Menu for {cat_name} (Page {page} of {total_pages}):\n"
    header += "Reply item # and optional quantity (e.g. '1' or '1 x2'), "
    if total_pages > 1:
        header += "'next' / 'n' for next page, "
    header += "or 'done' to confirm order:\n\n"

    lines = []
    for idx, entry in enumerate(page_items, start_idx + 1):
        variants = entry.get("variants", [])
        if not variants:
            continue
        if len(variants) == 1:
            var_label = f" ({variants[0].variant})" if variants[0].variant else ""
            p_val = safe_float_price(variants[0].current_price)
            lines.append(f"{idx}. {entry['name']}{var_label} - Rs. {p_val:.2f}")
        else:
            prices = [safe_float_price(v.current_price) for v in variants]
            min_price = min(prices)
            max_price = max(prices)
            if min_price == max_price:
                price_str = f"Rs. {min_price:.2f}"
            else:
                price_str = f"Rs. {min_price:.2f} - Rs. {max_price:.2f}"
            lines.append(f"{idx}. {entry['name']} [{len(variants)} sizes] - {price_str}")

    footer = ""
    if total_pages > 1:
        footer += f"\n\n--- Page {page}/{total_pages} ---"
        if page < total_pages:
            footer += " (Reply 'next' or 'n' for more)"
        if page > 1:
            footer += " (Reply 'prev' or 'p' for previous)"

    return header + "\n".join(lines) + footer

@router.get("/whatsapp")
async def verify_whatsapp_webhook(
    mode: str = Query(None, alias="hub.mode"),
    token: str = Query(None, alias="hub.verify_token"),
    challenge: str = Query(None, alias="hub.challenge")
):
    if mode == "subscribe" and token == settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN:
        logger.info("Webhook verified successfully by Meta.")
        return PlainTextResponse(content=challenge)
    
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Verification token mismatch"
    )

whatsapp_queue = None

async def whatsapp_queue_worker():
    while True:
        try:
            if whatsapp_queue is None:
                await asyncio.sleep(1)
                continue
            payload = await whatsapp_queue.get()
            await process_whatsapp_payload_background(payload)
            whatsapp_queue.task_done()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error processing webhook from queue: {e}")
            await asyncio.sleep(1)

def verify_whatsapp_signature(body: bytes, signature_header: str | None) -> bool:
    """
    Checks Meta's X-Hub-Signature-256 header: "sha256=" + HMAC-SHA256(app secret, raw body).
    """
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        settings.WHATSAPP_APP_SECRET.encode("utf-8"),
        body,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected.encode("utf-8"), signature_header.encode("utf-8"))

@router.post("/whatsapp")
async def whatsapp_webhook(request: Request):
    body_bytes = await request.body()

    if settings.ENV == "development" and is_placeholder_value(settings.WHATSAPP_APP_SECRET):
        logger.warning("WHATSAPP_APP_SECRET is not set (development): skipping WhatsApp webhook signature check.")
    elif not verify_whatsapp_signature(body_bytes, request.headers.get("X-Hub-Signature-256")):
        logger.warning("Rejected WhatsApp webhook with missing or invalid X-Hub-Signature-256.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid signature"
        )

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload must be valid JSON"
        )

    phone_number, message_text, message_id = parse_whatsapp_payload(payload)
    if message_id and deduplicate_message(message_id):
        return {"status": "ok", "detail": "Message already processed"}

    if whatsapp_queue is not None:
        whatsapp_queue.put_nowait(payload)
    
    return {"status": "ok", "detail": "Event received"}

async def process_whatsapp_payload_background(payload: dict):
    async with AsyncSessionLocal() as db:
        phone_number, message_text, _ = parse_whatsapp_payload(payload)

        if not phone_number or message_text is None:
            return

        try:
            clean_text = message_text.strip().lower()

            clean_num = phone_number.lstrip('+')
            state_stmt = (
                select(ConversationState)
                .where(ConversationState.phone_number.in_([phone_number, clean_num, f"+{clean_num}"]))
                .order_by(ConversationState.updated_at.desc())
            )
            states = (await db.execute(state_stmt)).scalars().all()
            if states:
                state = states[0]
                if len(states) > 1:
                    try:
                        for dup in states[1:]:
                            await db.delete(dup)
                        await db.flush()
                    except Exception as ex:
                        await db.rollback()
                        logger.warning(f"Could not clean duplicate conversation states: {ex}")
            else:
                state = None

            if clean_text in GREETINGS:
                reply = await handle_welcome_flow(phone_number, db)
                return {"status": "ok", "response": reply}

            if clean_text in ("cancel", "cancel order", "cancel_order"):
                stmt_active = (
                    select(Order)
                    .where(
                        Order.phone_number == phone_number,
                        Order.status.in_([
                            OrderStatus.scheduled,
                            OrderStatus.scheduled_awaiting_payment,
                            OrderStatus.pending_vendor,
                            OrderStatus.confirmed,
                            OrderStatus.preparing
                        ])
                    )
                    .order_by(Order.created_at.desc())
                )
                active_order = (await db.execute(stmt_active)).scalars().first()

                if not active_order:
                    reply = "You do not have any active orders to cancel. Reply 'hi' to start a new order."
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                from app.api.orders import calculate_and_process_order_cancellation
                cancel_result = await calculate_and_process_order_cancellation(db, active_order)

                ref_str = active_order.order_number or str(active_order.id)[-6:].upper()
                rf_amt = cancel_result.get("refund_amount", 0.0)
                rf_id = cancel_result.get("refund_id") or "N/A"
                ctype = cancel_result.get("cancellation_type", "pre_prep")

                if ctype == "pre_prep":
                    reply = (
                        f"Order #{ref_str} has been successfully cancelled.\n\n"
                        f"Automatic 90% Refund: Rs. {rf_amt:.2f}\n"
                        f"Razorpay Refund ID: {rf_id}\n\n"
                        f"Reply 'hi' if you wish to place a new order."
                    )
                else:
                    reply = (
                        f"Order #{ref_str} has been cancelled post-preparation.\n\n"
                        f"Automatic Refund (Eligible items): Rs. {rf_amt:.2f}\n"
                        f"Razorpay Refund ID: {rf_id}\n\n"
                        f"Reply 'hi' if you wish to place a new order."
                    )

                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply, "cancellation_result": cancel_result}

            if not state or state.current_step == "completed":
                reply = await handle_welcome_flow(phone_number, db)
                return {"status": "ok", "response": reply}

            if state.updated_at:
                now = datetime.now(timezone.utc)
                state_time = state.updated_at
                if state_time.tzinfo is None:
                    state_time = state_time.replace(tzinfo=timezone.utc)
                if (now - state_time) > timedelta(minutes=settings.SESSION_STALENESS_TIMEOUT_MINUTES):
                    reply = await handle_welcome_flow(phone_number, db)
                    return {"status": "ok", "response": reply}

            state.updated_at = datetime.now(timezone.utc)
            flag_modified(state, "updated_at")

            current_step = state.current_step

            # --- STEP 0: AWAITING MODE ---
            if current_step == "awaiting_mode":
                if clean_text in ("1", "1.", "order now", "instant"):
                    ordering_mode = "instant"
                elif clean_text in ("2", "2.", "schedule for later", "schedule", "later"):
                    ordering_mode = "scheduled"
                else:
                    reply = "Invalid choice. Please reply:\n1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                cart = copy.deepcopy(state.cart_json or {})
                cart["ordering_mode"] = ordering_mode
                state.cart_json = cart
                flag_modified(state, "cart_json")

                stmt = select(Area).where(Area.is_active == True).order_by(Area.name)
                areas = (await db.execute(stmt)).scalars().all()

                if not areas:
                    reply = "Welcome to Tap N Tray! Currently, there are no active areas on campus."
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                mode_hdr = "Schedule Order - " if ordering_mode == "scheduled" else ""
                reply = f"{mode_hdr}Select an Area by replying with its number:\n\n"
                for idx, area in enumerate(areas, 1):
                    reply += f"{idx}. {area.name}\n"

                state.current_step = "awaiting_area"
                flag_modified(state, "current_step")
                await db.commit()
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 1: AWAITING AREA ---
            elif current_step == "awaiting_area":
                stmt = select(Area).where(Area.is_active == True).order_by(Area.name)
                areas = (await db.execute(stmt)).scalars().all()

                selection = parse_item_selection(message_text)
                if not selection or selection[0] > len(areas):
                    reply = "Invalid selection. Please reply with a valid number from the list:\n\n"
                    for idx, area in enumerate(areas, 1):
                        reply += f"{idx}. {area.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                selected_area = areas[selection[0] - 1]
                state.selected_area_id = selected_area.id
                flag_modified(state, "selected_area_id")

                sub_stmt = select(SubArea).where(SubArea.area_id == selected_area.id, SubArea.is_active == True).order_by(SubArea.name)
                sub_areas = (await db.execute(sub_stmt)).scalars().all()

                if not sub_areas:
                    reply = f"No active blocks/sub-areas found in {selected_area.name}. Please select another area:\n\n"
                    for idx, area in enumerate(areas, 1):
                        reply += f"{idx}. {area.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                reply = f"Great! Select a Block/Sub-Area in {selected_area.name} by replying with its number:\n\n"
                for idx, sub in enumerate(sub_areas, 1):
                    reply += f"{idx}. {sub.name}\n"

                state.current_step = "awaiting_sub_area"
                flag_modified(state, "current_step")
                await db.commit()
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 2: AWAITING SUB AREA ---
            elif current_step == "awaiting_sub_area":
                sub_stmt = select(SubArea).where(SubArea.area_id == state.selected_area_id, SubArea.is_active == True).order_by(SubArea.name)
                sub_areas = (await db.execute(sub_stmt)).scalars().all()

                selection = parse_item_selection(message_text)
                if not selection or selection[0] > len(sub_areas):
                    reply = "Invalid selection. Please reply with a valid number from the list:\n\n"
                    for idx, sub in enumerate(sub_areas, 1):
                        reply += f"{idx}. {sub.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                selected_sub = sub_areas[selection[0] - 1]
                state.selected_sub_area_id = selected_sub.id
                flag_modified(state, "selected_sub_area_id")

                shop_stmt = select(Shop).where(Shop.sub_area_id == selected_sub.id, Shop.is_active == True).order_by(Shop.name)
                shops = (await db.execute(shop_stmt)).scalars().all()

                if not shops:
                    reply = f"No active shops found in {selected_sub.name}. Select another sub-area:\n\n"
                    for idx, sub in enumerate(sub_areas, 1):
                        reply += f"{idx}. {sub.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                reply = f"Select a shop in {selected_sub.name}:\n\n"
                for idx, shop in enumerate(shops, 1):
                    reply += f"{idx}. {shop.name}\n"

                state.current_step = "awaiting_shop"
                flag_modified(state, "current_step")
                await db.commit()
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 3: AWAITING SHOP ---
            elif current_step == "awaiting_shop":
                shop_stmt = select(Shop).where(Shop.sub_area_id == state.selected_sub_area_id, Shop.is_active == True).order_by(Shop.name)
                shops = (await db.execute(shop_stmt)).scalars().all()

                selection = parse_item_selection(message_text)
                if not selection or selection[0] > len(shops):
                    reply = "Invalid shop selection. Please reply with a valid number from the list:\n\n"
                    for idx, shop in enumerate(shops, 1):
                        reply += f"{idx}. {shop.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                selected_shop = shops[selection[0] - 1]
                selected_shop_id = selected_shop.id
                selected_shop_name = selected_shop.name
                is_accepting = selected_shop.is_accepting_orders
                state.selected_shop_id = selected_shop_id
                flag_modified(state, "selected_shop_id")

                cart = copy.deepcopy(state.cart_json or {})
                cart["shop_id"] = str(selected_shop_id)
                state.cart_json = cart
                flag_modified(state, "cart_json")

                if not is_accepting:
                    reply = f"Sorry, {selected_shop_name} is currently paused and not accepting new orders. Please select another shop:\n\n"
                    for idx, shop in enumerate(shops, 1):
                        reply += f"{idx}. {shop.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                ordering_mode = (state.cart_json or {}).get("ordering_mode", "instant")
                if ordering_mode == "scheduled":
                    has_avail = await is_shop_has_scheduled_availability(db, selected_shop_id)
                    if not has_avail:
                        reply = f"Sorry, {selected_shop_name} has no open pickup slots available for scheduled orders today or tomorrow. Please select another shop:\n\n"
                        for idx, shop in enumerate(shops, 1):
                            reply += f"{idx}. {shop.name}\n"
                        await send_whatsapp_message(phone_number, reply)
                        return {"status": "ok", "response": reply}

                cat_stmt = select(Category).where(Category.shop_id == selected_shop_id, Category.is_active == True).order_by(Category.display_order, Category.name)
                categories = (await db.execute(cat_stmt)).scalars().all()

                if not categories:
                    reply = f"No menu categories found for {selected_shop.name}."
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                reply = f"Welcome to {selected_shop.name}! Select a Category:\n\n"
                for idx, cat in enumerate(categories, 1):
                    reply += f"{idx}. {cat.name}\n"

                state.current_step = "awaiting_category"
                cart = copy.deepcopy(state.cart_json or {})
                cart["items"] = cart.get("items", {})
                cart["menu_page"] = 1
                state.cart_json = cart
                flag_modified(state, "cart_json")
                flag_modified(state, "current_step")
                await db.commit()
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 4: AWAITING CATEGORY ---
            elif current_step == "awaiting_category":
                cat_stmt = select(Category).where(Category.shop_id == state.selected_shop_id, Category.is_active == True).order_by(Category.display_order, Category.name)
                categories = (await db.execute(cat_stmt)).scalars().all()

                selection = parse_item_selection(message_text)
                if not selection or selection[0] > len(categories):
                    reply = "Invalid category selection. Please reply with a valid number:\n\n"
                    for idx, cat in enumerate(categories, 1):
                        reply += f"{idx}. {cat.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                selected_cat = categories[selection[0] - 1]
                state.selected_category_id = selected_cat.id
                flag_modified(state, "selected_category_id")

                menu_stmt = select(MenuItem).where(MenuItem.category_id == selected_cat.id, MenuItem.is_active == True).order_by(MenuItem.name)
                items = (await db.execute(menu_stmt)).scalars().all()

                if not items:
                    reply = f"No active items in {selected_cat.name}. Select another category:\n\n"
                    for idx, cat in enumerate(categories, 1):
                        reply += f"{idx}. {cat.name}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                grouped_items = get_grouped_distinct_items(items)
                total_pages = max(1, (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE)

                cart = copy.deepcopy(state.cart_json or {})
                cart["menu_page"] = 1
                state.cart_json = cart
                flag_modified(state, "cart_json")

                reply = render_menu_page(grouped_items, selected_cat.name, 1, total_pages)

                state.current_step = "awaiting_menu_selection"
                flag_modified(state, "current_step")
                await db.commit()
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 5: AWAITING MENU SELECTION (WITH PAGINATION & VARIANT GROUPING) ---
            elif current_step == "awaiting_menu_selection":
                cart = copy.deepcopy(state.cart_json or {})
                if "items" not in cart:
                    cart["items"] = {}

                # Handle 'done' command
                if clean_text == "done":
                    active_items = cart.get("items", {})
                    if not active_items:
                        reply = "Your cart is empty! Select at least one item first."
                        await send_whatsapp_message(phone_number, reply)
                        return {"status": "ok", "response": reply}

                    ordering_mode = cart.get("ordering_mode", "instant")

                    if ordering_mode == "scheduled":
                        ist = timezone(timedelta(hours=5, minutes=30))
                        now_ist = datetime.now(ist)
                        now_mins = now_ist.hour * 60 + now_ist.minute
                        is_night_time = (now_mins >= (17 * 60) or now_mins < (7 * 60))

                        shop_uuid = state.selected_shop_id if state else None
                        all_slots = []

                        if is_night_time:
                            # Night time (5 PM to 7 AM): Show ONLY Tomorrow's slots
                            target_date = now_ist.date() + timedelta(days=1) if now_mins >= (17 * 60) else now_ist.date()
                            tomorrow_open_slots = await get_open_slots_for_cart(db, shop_uuid, active_items, target_date=target_date)
                            if tomorrow_open_slots:
                                for s_start, s_end in tomorrow_open_slots:
                                    all_slots.append({
                                        "date_str": target_date.strftime("%Y-%m-%d"),
                                        "date_label": "Tomorrow",
                                        "slot_start": s_start,
                                        "slot_end": s_end
                                    })
                        else:
                            # Day time (7 AM to 5 PM): Show ONLY Today's remaining slots
                            target_date = now_ist.date()
                            today_open_slots = await get_open_slots_for_cart(db, shop_uuid, active_items, target_date=target_date)
                            if today_open_slots:
                                for s_start, s_end in today_open_slots:
                                    all_slots.append({
                                        "date_str": target_date.strftime("%Y-%m-%d"),
                                        "date_label": "Today",
                                        "slot_start": s_start,
                                        "slot_end": s_end
                                    })

                        if not all_slots:
                            reply = "Sorry, all pickup slots are currently at full capacity for your selected items! You can reply 'hi' to start over or select another shop."
                            await send_whatsapp_message(phone_number, reply)
                            return {"status": "ok", "response": reply}

                        cart["open_slots_data"] = all_slots
                        
                        state_stmt = select(ConversationState).where(ConversationState.phone_number == phone_number)
                        state_res = await db.execute(state_stmt)
                        current_state = state_res.scalars().first()
                        if current_state:
                            current_state.cart_json = copy.deepcopy(cart)
                            current_state.current_step = "awaiting_slot_selection"
                            flag_modified(current_state, "cart_json")
                            flag_modified(current_state, "current_step")
                            await db.commit()

                        reply = "Available pickup slots:\n\n"
                        current_label = None
                        for idx, s_item in enumerate(all_slots, 1):
                            if s_item["date_label"] != current_label:
                                current_label = s_item["date_label"]
                                dt_obj = datetime.strptime(s_item['date_str'], '%Y-%m-%d')
                                d_fmt = dt_obj.strftime('%d %b')
                                reply += f"--- {current_label} ({d_fmt}) ---\n"
                            s_fmt = f"{format_slot_time_ampm(s_item['slot_start'])} - {format_slot_time_ampm(s_item['slot_end'])}"
                            reply += f"{idx}. {s_fmt}\n"

                        reply += "\nReply with slot # (e.g. '1'), or reply with a specific time (e.g. '1:15' or '13:15')."
                        await send_whatsapp_message(phone_number, reply)
                        return {"status": "ok", "response": reply}

                    # Instant order flow
                    next_num = await get_next_order_number(db, state.selected_shop_id)
                    new_order = Order(
                        student_reg_no="PLACEHOLDER_REG_NO",
                        phone_number=phone_number,
                        shop_id=state.selected_shop_id,
                        status=OrderStatus.pending_vendor,
                        order_number=next_num,
                        pickup_token=secrets.token_urlsafe(32)
                    )
                    db.add(new_order)
                    await db.flush()

                    placement_audit = AuditLog(
                        order_id=new_order.id,
                        staff_id=None,
                        action="placed"
                    )
                    db.add(placement_audit)

                    for item_key, entry in active_items.items():
                        if not isinstance(entry, dict) or "menu_item_id" not in entry:
                            continue
                        try:
                            item_uuid = uuid.UUID(entry["menu_item_id"])
                        except (ValueError, TypeError):
                            continue
                        order_item = OrderItem(
                            order_id=new_order.id,
                            menu_item_id=item_uuid,
                            variant_name=entry.get("variant_name"),
                            qty=int(entry.get("qty", 1)),
                            price_at_order_time=Decimal(str(entry.get("price", 0)))
                        )
                        db.add(order_item)

                    await db.delete(state)
                    await db.commit()

                    manager.notify(new_order.shop_id, "refresh")

                    reply = "We have notified the vendor with your exact items and variants. You will receive a notification once the shop accepts your order."
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                cat_obj = await db.get(Category, state.selected_category_id)
                cat_name = cat_obj.name if cat_obj else "Category"

                menu_stmt = select(MenuItem).where(MenuItem.category_id == state.selected_category_id, MenuItem.is_active == True).order_by(MenuItem.name)
                items = (await db.execute(menu_stmt)).scalars().all()

                grouped_items = get_grouped_distinct_items(items)
                total_pages = max(1, (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE)
                current_page = cart.get("menu_page", 1)

                # Handle 'next' / 'n' pagination command
                if clean_text in ["next", "n"]:
                    if current_page < total_pages:
                        current_page += 1
                        cart["menu_page"] = current_page
                        state.cart_json = cart
                        flag_modified(state, "cart_json")
                        await db.commit()
                    reply = render_menu_page(grouped_items, cat_name, current_page, total_pages)
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                # Handle 'prev' / 'p' pagination command
                if clean_text in ["prev", "p"]:
                    if current_page > 1:
                        current_page -= 1
                        cart["menu_page"] = current_page
                        state.cart_json = cart
                        flag_modified(state, "cart_json")
                        await db.commit()
                    reply = render_menu_page(grouped_items, cat_name, current_page, total_pages)
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                # Parse item selection
                selection = parse_item_selection(message_text)
                if not selection or selection[0] > len(grouped_items):
                    reply = "Invalid selection.\n\n" + render_menu_page(grouped_items, cat_name, current_page, total_pages)
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                selected_entry = grouped_items[selection[0] - 1]
                qty = selection[1]
                raw_variants = selected_entry["variants"]

                # Deduplicate variants by (variant_name, current_price)
                variants = []
                seen_keys = set()
                for v in raw_variants:
                    var_name = (v.variant or "").strip()
                    v_key = (var_name, v.current_price)
                    if v_key not in seen_keys:
                        seen_keys.add(v_key)
                        variants.append(v)

                # Multiple unique variants check
                if len(variants) > 1:
                    cart["pending_item_name"] = selected_entry["name"]
                    cart["pending_qty"] = qty
                    state.cart_json = cart
                    state.current_step = "awaiting_variant_selection"
                    flag_modified(state, "cart_json")
                    flag_modified(state, "current_step")
                    await db.commit()

                    body_text = f"Please select a variant/size for {selected_entry['name']}:"
                    buttons = [
                        {"id": f"var_{v.id}", "title": f"{(v.variant or 'Regular')[:15]} - Rs.{safe_float_price(v.current_price):.0f}"[:20]}
                        for v in variants[:3]
                    ]
                    await send_whatsapp_interactive_buttons(phone_number, body_text, buttons)
                    return {"status": "ok"}

                selected_item = variants[0]

                # Pizza topping prompt check
                cat_obj = await db.get(Category, state.selected_category_id)
                is_pizza = cat_obj and "pizza" in cat_obj.name.lower()
                toppings = await get_shop_topping_items(state.selected_shop_id, db) if is_pizza else []

                if is_pizza and toppings:
                    cart["pending_item_id"] = str(selected_item.id)
                    cart["pending_item_name"] = selected_item.name
                    cart["pending_variant_name"] = selected_item.variant
                    cart["pending_price"] = safe_float_price(selected_item.current_price)
                    cart["pending_qty"] = qty
                    state.cart_json = cart
                    state.current_step = "awaiting_topping_selection"
                    flag_modified(state, "cart_json")
                    flag_modified(state, "current_step")
                    await db.commit()

                    topping_list_str = "\n".join([f"{i}. {t.name} - Rs. {safe_float_price(t.current_price):.2f}" for i, t in enumerate(toppings, 1)])
                    body_text = f"Would you like to add a topping to your {selected_item.name}? (Optional)\n\n{topping_list_str}\n\n{len(toppings)+1}. None / Skip"
                    
                    rows = [
                        {"id": f"top_{t.id}", "title": f"{t.name[:18]}", "description": f"Rs. {safe_float_price(t.current_price):.2f}"}
                        for t in toppings[:9]
                    ]
                    rows.append({"id": "top_skip", "title": "None / Skip", "description": "No extra topping"})

                    await send_whatsapp_interactive_list(phone_number, body_text, "Select Topping", rows)
                    return {"status": "ok"}

                # Direct add item to cart
                key = str(selected_item.id)
                if key in cart["items"]:
                    cart["items"][key]["qty"] += qty
                else:
                    cart["items"][key] = {
                        "menu_item_id": str(selected_item.id),
                        "name": selected_item.name,
                        "variant_name": selected_item.variant,
                        "price": safe_float_price(selected_item.current_price),
                        "qty": qty
                    }

                state.cart_json = cart
                flag_modified(state, "cart_json")
                await db.commit()

                var_str = f" ({selected_item.variant})" if selected_item.variant else ""
                reply = f"Added {qty} x {selected_item.name}{var_str} at Rs. {safe_float_price(selected_item.current_price):.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 6: AWAITING VARIANT SELECTION ---
            elif current_step == "awaiting_variant_selection":
                cart = copy.deepcopy(state.cart_json or {})
                item_name = cart.get("pending_item_name")
                qty = cart.get("pending_qty", 1)

                menu_stmt = select(MenuItem).where(
                    MenuItem.category_id == state.selected_category_id,
                    MenuItem.name == item_name,
                    MenuItem.is_active == True
                )
                raw_variants = (await db.execute(menu_stmt)).scalars().all()

                variants = []
                seen_keys = set()
                for v in raw_variants:
                    var_name = (v.variant or "").strip()
                    v_key = (var_name, v.current_price)
                    if v_key not in seen_keys:
                        seen_keys.add(v_key)
                        variants.append(v)

                selected_item = None
                if message_text.startswith("var_"):
                    var_id = message_text.replace("var_", "")
                    selected_item = next((v for v in variants if str(v.id) == var_id), None)
                else:
                    selection = parse_item_selection(message_text)
                    if selection and 1 <= selection[0] <= len(variants):
                        selected_item = variants[selection[0] - 1]

                if not selected_item:
                    body_text = f"Invalid choice. Please select a variant for {item_name}:"
                    buttons = [
                        {"id": f"var_{v.id}", "title": f"{(v.variant or 'Regular')[:15]} - Rs.{safe_float_price(v.current_price):.0f}"[:20]}
                        for v in variants[:3]
                    ]
                    await send_whatsapp_interactive_buttons(phone_number, body_text, buttons)
                    return {"status": "ok"}

                cat_obj = await db.get(Category, state.selected_category_id)
                is_pizza = cat_obj and "pizza" in cat_obj.name.lower()
                toppings = await get_shop_topping_items(state.selected_shop_id, db) if is_pizza else []

                if is_pizza and toppings:
                    cart["pending_item_id"] = str(selected_item.id)
                    cart["pending_item_name"] = selected_item.name
                    cart["pending_variant_name"] = selected_item.variant
                    cart["pending_price"] = safe_float_price(selected_item.current_price)
                    cart["pending_qty"] = qty
                    state.cart_json = cart
                    state.current_step = "awaiting_topping_selection"
                    flag_modified(state, "cart_json")
                    flag_modified(state, "current_step")
                    await db.commit()

                    topping_list_str = "\n".join([f"{i}. {t.name} - Rs. {safe_float_price(t.current_price):.2f}" for i, t in enumerate(toppings, 1)])
                    body_text = f"Would you like to add a topping to your {selected_item.name} ({selected_item.variant})? (Optional)\n\n{topping_list_str}\n\n{len(toppings)+1}. None / Skip"
                    
                    rows = [
                        {"id": f"top_{t.id}", "title": f"{t.name[:18]}", "description": f"Rs. {safe_float_price(t.current_price):.2f}"}
                        for t in toppings[:9]
                    ]
                    rows.append({"id": "top_skip", "title": "None / Skip", "description": "No extra topping"})

                    await send_whatsapp_interactive_list(phone_number, body_text, "Select Topping", rows)
                    return {"status": "ok"}

                key = str(selected_item.id)
                if key in cart["items"]:
                    cart["items"][key]["qty"] += qty
                else:
                    cart["items"][key] = {
                        "menu_item_id": str(selected_item.id),
                        "name": selected_item.name,
                        "variant_name": selected_item.variant,
                        "price": safe_float_price(selected_item.current_price),
                        "qty": qty
                    }

                cart.pop("pending_item_name", None)
                cart.pop("pending_qty", None)
                state.cart_json = cart
                state.current_step = "awaiting_menu_selection"
                flag_modified(state, "cart_json")
                flag_modified(state, "current_step")
                await db.commit()

                var_str = f" ({selected_item.variant})" if selected_item.variant else ""
                reply = f"Added {qty} x {selected_item.name}{var_str} at Rs. {safe_float_price(selected_item.current_price):.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 7: AWAITING TOPPING SELECTION ---
            elif current_step == "awaiting_topping_selection":
                cart = copy.deepcopy(state.cart_json or {})
                p_item_id = cart.get("pending_item_id")
                p_name = cart.get("pending_item_name")
                p_var = cart.get("pending_variant_name")
                p_price = cart.get("pending_price")
                p_qty = cart.get("pending_qty", 1)

                toppings = await get_shop_topping_items(state.selected_shop_id, db)
                selected_topping = None

                if message_text == "top_skip":
                    selected_topping = None
                elif message_text.startswith("top_"):
                    top_id = message_text.replace("top_", "")
                    selected_topping = next((t for t in toppings if str(t.id) == top_id), None)
                else:
                    selection = parse_item_selection(message_text)
                    if selection:
                        idx = selection[0]
                        if 1 <= idx <= len(toppings):
                            selected_topping = toppings[idx - 1]
                        elif idx == len(toppings) + 1:
                            selected_topping = None

                if p_item_id in cart["items"]:
                    cart["items"][p_item_id]["qty"] += p_qty
                else:
                    cart["items"][p_item_id] = {
                        "menu_item_id": p_item_id,
                        "name": p_name,
                        "variant_name": p_var,
                        "price": p_price,
                        "qty": p_qty
                    }

                topping_added_msg = ""
                if selected_topping:
                    top_key = str(selected_topping.id)
                    if top_key in cart["items"]:
                        cart["items"][top_key]["qty"] += p_qty
                    else:
                        cart["items"][top_key] = {
                            "menu_item_id": top_key,
                            "name": selected_topping.name,
                            "variant_name": None,
                            "price": safe_float_price(selected_topping.current_price),
                            "qty": p_qty
                        }
                    top_p_fmt = safe_float_price(selected_topping.current_price)
                    topping_added_msg = f" and {p_qty} x {selected_topping.name} at Rs. {top_p_fmt:.2f}"

                for key in ["pending_item_id", "pending_item_name", "pending_variant_name", "pending_price", "pending_qty"]:
                    cart.pop(key, None)

                state.cart_json = cart
                state.current_step = "awaiting_menu_selection"
                flag_modified(state, "cart_json")
                flag_modified(state, "current_step")
                await db.commit()

                var_str = f" ({p_var})" if p_var else ""
                reply = f"Added {p_qty} x {p_name}{var_str} at Rs. {p_price:.2f}{topping_added_msg} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # --- STEP 8: AWAITING SLOT SELECTION ---
            elif current_step == "awaiting_slot_selection":
                cart = copy.deepcopy(state.cart_json or {})
                all_slots = cart.get("open_slots_data", [])
                if not all_slots and "open_slots" in cart:
                    ist = timezone(timedelta(hours=5, minutes=30))
                    t_str = cart.get("scheduled_date_str", datetime.now(ist).strftime("%Y-%m-%d"))
                    all_slots = [{"date_str": t_str, "date_label": "Today", "slot_start": s[0], "slot_end": s[1]} for s in cart["open_slots"]]

                active_items = cart.get("items", {})

                selected_slot_data = None
                selection = parse_item_selection(message_text)
                if selection and 1 <= selection[0] <= len(all_slots):
                    selected_slot_data = all_slots[selection[0] - 1]
                else:
                    input_mins = parse_time_to_minutes(clean_text)
                    if input_mins is not None and all_slots:
                        best_item = None
                        min_diff = float("inf")
                        for s_item in all_slots:
                            s_mins = parse_time_to_minutes(s_item["slot_start"])
                            if s_mins is not None:
                                diff = abs(s_mins - input_mins)
                                if diff < min_diff:
                                    min_diff = diff
                                    best_item = s_item
                        selected_slot_data = best_item

                if not selected_slot_data:
                    reply = "Invalid slot choice. Please reply with a valid slot number or a time like '1:15' or '13:15':\n\n"
                    current_label = None
                    for idx, s_item in enumerate(all_slots, 1):
                        if s_item["date_label"] != current_label:
                            current_label = s_item["date_label"]
                            reply += f"--- {current_label} ---\n"
                        s_fmt = f"{format_slot_time_ampm(s_item['slot_start'])} - {format_slot_time_ampm(s_item['slot_end'])}"
                        reply += f"{idx}. {s_fmt}\n"
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                slot_start = selected_slot_data["slot_start"]
                slot_end = selected_slot_data["slot_end"]
                date_str = selected_slot_data["date_str"]

                try:
                    dt_naive = datetime.strptime(date_str, "%Y-%m-%d")
                    scheduled_date_obj = dt_naive.replace(tzinfo=timezone.utc)
                except Exception:
                    scheduled_date_obj = datetime.now(timezone.utc)

                shop_id_val = state.selected_shop_id if state else None
                if not shop_id_val and "shop_id" in cart:
                    try:
                        shop_id_val = uuid.UUID(str(cart["shop_id"]))
                    except (ValueError, TypeError):
                        pass

                next_num = await get_next_order_number(db, shop_id_val)
                new_order = Order(
                    student_reg_no="PLACEHOLDER_REG_NO",
                    phone_number=phone_number,
                    shop_id=shop_id_val,
                    status=OrderStatus.scheduled_awaiting_payment,
                    order_number=next_num,
                    pickup_token=secrets.token_urlsafe(32),
                    scheduled_date=scheduled_date_obj,
                    scheduled_slot_start=slot_start,
                    scheduled_slot_end=slot_end,
                    reminder_sent=False
                )
                db.add(new_order)
                await db.flush()

                placement_audit = AuditLog(
                    order_id=new_order.id,
                    staff_id=None,
                    action="placed_scheduled"
                )
                db.add(placement_audit)

                item_total = Decimal("0.00")
                for item_key, entry in active_items.items():
                    item_uuid = uuid.UUID(entry["menu_item_id"])
                    line_price = Decimal(str(entry["price"]))
                    line_qty = int(entry["qty"])
                    item_total += line_price * line_qty

                    order_item = OrderItem(
                        order_id=new_order.id,
                        menu_item_id=item_uuid,
                        variant_name=entry.get("variant_name"),
                        qty=line_qty,
                        price_at_order_time=line_price
                    )
                    db.add(order_item)

                checkout_amount = calculate_checkout_amount(item_total)
                try:
                    link_id, short_url = await create_razorpay_payment_link(
                        order_id=new_order.id,
                        item_total=item_total,
                        checkout_amount=checkout_amount,
                        phone_number=phone_number
                    )
                except Exception as pay_err:
                    logger.error(f"Razorpay link creation failed for scheduled order {new_order.id}: {pay_err}")
                    await db.rollback()
                    reply = (
                        "Your slot is saved but payment setup failed. "
                        "Please reply 'hi' to try again."
                    )
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

                new_order.razorpay_payment_link_id = link_id
                new_order.checkout_amount = checkout_amount

                await db.delete(state)
                await db.commit()

                slot_fmt = f"{format_slot_time_ampm(slot_start)} - {format_slot_time_ampm(slot_end)}"
                reply = (
                    f"Slot: {slot_fmt}\n"
                    f"Total: Rs. {checkout_amount:.2f}\n"
                    f"Pay to confirm: {short_url} (expires in {settings.PAYMENT_WINDOW_MINUTES} mins)"
                )
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            return {"status": "ok"}
        except Exception as err:
            logger.error(f"Error handling WhatsApp webhook for {mask_phone(phone_number)}: {err}", exc_info=True)
            try:
                err_msg = (
                    "Sorry, an unexpected error occurred while processing your selection. "
                    "Please reply to try again, or reply 'hi' to restart."
                )
                await send_whatsapp_message(phone_number, err_msg)
            except Exception as inner_err:
                logger.error(f"Failed to send error fallback to {mask_phone(phone_number)}: {inner_err}")

@router.post("/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Receives, validates HMAC SHA256 signatures against RAZORPAY_WEBHOOK_SECRET,
    and verifies payment link completions.
    """
    signature = request.headers.get("X-Razorpay-Signature")
    if not signature:
        logger.warning("Missing X-Razorpay-Signature header in webhook")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing signature header"
        )
        
    body_bytes = await request.body()
    
    computed_signature = hmac.new(
        settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
        body_bytes,
        hashlib.sha256
    ).hexdigest()
    
    if not hmac.compare_digest(computed_signature, signature):
        logger.warning("Invalid Razorpay webhook signature detected")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature"
        )
        
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload"
        )
        
    event_type = payload.get("event")
    if event_type not in ("payment_link.paid", "payment.captured"):
        return {"status": "ignored", "reason": f"Event type {event_type} ignored"}
        
    plink_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("id")
    ref_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("reference_id")
    pay_order_id = payload.get("payload", {}).get("payment", {}).get("entity", {}).get("notes", {}).get("order_id")
    
    order = None
    if ref_id:
        try:
            order_uuid = uuid.UUID(ref_id)
            stmt = (
                select(Order)
                .where(Order.id == order_uuid)
                .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
            )
            order = (await db.execute(stmt)).scalar_one_or_none()
        except ValueError:
            pass
            
    if not order and pay_order_id:
        try:
            order_uuid = uuid.UUID(pay_order_id)
            stmt = (
                select(Order)
                .where(Order.id == order_uuid)
                .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
            )
            order = (await db.execute(stmt)).scalar_one_or_none()
        except ValueError:
            pass
            
    if not order and plink_id:
        stmt = (
            select(Order)
            .where(Order.razorpay_payment_link_id == plink_id)
            .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
        )
        order = (await db.execute(stmt)).scalar_one_or_none()
        
    if not order:
        logger.warning(f"No matching order found for Razorpay webhook: plink_id={plink_id}, ref_id={ref_id}")
        return {"status": "ok", "detail": "Order not found"}
        
    if order.status not in (OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment):
        return {"status": "ok", "detail": f"Order status is {order.status.value}, ignored"}
        
    is_scheduled = (order.status == OrderStatus.scheduled_awaiting_payment)
    order.status = OrderStatus.scheduled if is_scheduled else OrderStatus.confirmed
    
    audit = AuditLog(
        order_id=order.id,
        staff_id=None,
        action="payment_confirmed"
    )
    db.add(audit)
    await db.commit()
    
    # Notify live vendor dashboard
    manager.notify(order.shop_id, "refresh")
    
    order_ref = order.order_number or str(order.id)[-6:].upper()
    if is_scheduled:
        slot_fmt = f"{format_slot_time_ampm(order.scheduled_slot_start)} - {format_slot_time_ampm(order.scheduled_slot_end)}"
        msg = f"Your payment has been successfully verified! Your scheduled order #{order_ref} for {slot_fmt} is confirmed."
    else:
        msg = f"Your payment has been successfully verified! Your order #{order_ref} is now confirmed and being prepared."
    await send_order_whatsapp(order, msg)
    
    return {"status": "ok", "message": "Payment verified and order status updated"}
