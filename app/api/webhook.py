import re
import uuid
import logging
import hmac
import hashlib
import copy
from datetime import datetime, timezone, timedelta
from typing import Any, Tuple, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.database import get_db
from app.models import FoodCourt, Shop, MenuItem, Order, OrderStatus, OrderItem, ConversationState, AuditLog

from app.services.whatsapp import send_whatsapp_message
from app.core.events import manager

# Setup logger
logger = logging.getLogger("app.api.webhook")

import secrets
from zoneinfo import ZoneInfo
from sqlalchemy import func

IST = ZoneInfo("Asia/Kolkata")

async def get_next_order_number(db: AsyncSession, shop_id: uuid.UUID) -> int:
    """
    Computes the next daily order number (starting at 1) for a shop in IST timezone.
    """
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

VISHAL_DHABA_ID = uuid.UUID("904e943a-4f67-442d-86a9-89f8c35850dd")

CATEGORIES = {
    "1": "North Indian Cuisine",
    "2": "South Indian Cuisine",
    "3": "Snacks",
    "4": "Beverages & Packed Items"
}

GREETINGS = {"hi", "hii", "hiii", "hello", "hey", "start", "restart", "menu"}

CATEGORY_MAPPING = {
    # Category 1: North Indian Cuisine
    "Thali": "1",
    "Special Thali": "1",
    "Kadhi with Rice": "1",
    "Rajmah with Rice": "1",
    "Channa Bhatura": "1",
    "Poori Channa": "1",
    "Kulcha Channa": "1",
    "Paneer Sabzi": "1",
    "Paneer Gravy (120gm Paneer)": "1",
    "Paneer Bhurji": "1",
    "Seasonal Dry Veg": "1",
    "Seasonal Dry Veg / Gravy Veg / Dal / Channa / Kadhi / Rajmah": "1",
    "Plain Parantha": "1",
    "Stuffed Parantha (Aloo/Gobhi/Onion)": "1",
    "Stuffed Paneer Parantha": "1",
    "Parantha Stuffed - Aloo": "1", "Parantha Stuffed - Gobhi": "1", "Parantha Stuffed - Gobi": "1", "Parantha Stuffed - Onion": "1", "Parantha Stuffed- Onion": "1", "Parantha Stuffed - Paneer": "1",
    "Veg Biryani": "1",
    "Fried Rice": "1",
    "Chapati": "1",
    "Rice Bowl": "1",
    "Tea": "1",
    "Hot Coffee": "1",
    "Dal/Channa with Rice": "1", "Karhi/Rajmah with Rice": "1", "Paneer Gravy": "1",

    # Category 2: South Indian Cuisine
    "Plain Dosa / Vada (2 Pc) / Idli (3 Pc)": "2",
    "Masala Dosa (Aloo/Onion)": "2",
    "Paneer Masala Dosa": "2",
    "Flavoured Rice": "2",
    "Flavoured Rice (Lemon Tomato)": "2",
    "Sambar Rice": "2",
    "Sambar Rice (1 Plate)": "2",
    "Sambar Vada (2 Vada)": "2",
    "Plain Dosa": "2", "Masala Dosa (Aloo)": "2", "Masala Dosa (Paneer)": "2",
    "Punugullu (10pc)": "2",

    # Category 3: Snacks
    "Samosa": "3",
    "Samosa (1pc)": "3", "Bread Pakora (1pc)": "3", "Bread Roll (1pc)": "3",
    "Channa Samosa + Chutney (2pcs)": "3",
    "Jumbo Veg / Aloo Sandwich": "3",
    "Jumbo Grilled Sandwich": "3",
    "Patties (Aloo/Paneer)": "3", "Patties - Aloo": "3", "Patties - Paneer": "3",
    "Kachori": "3",
    "Lassi": "3",
    "Veg Maggi": "3",
    "Poha with Raita": "3",
    "Golgappe": "3",
    "Momos (Fried & Steamed)": "3",
    "Sweet Corn (Small)": "3",
    "Veggie Burger": "3",
    "Spring Roll": "3",
    "Tikki Matar": "3",
    "Chinese Combo": "3",
    "Nutri Kulcha": "3",

    # Category 4: Beverages & Packed Items / Other Items
    "Dahi Bhalla": "4",
    "French Fries": "4",
    "Maggi": "4",
    "Momos (Fried)": "4",
    "Sweet Corn": "4",
    "Noodles": "4",
    "Manchurian/Fried Rice Combo": "4",
    "Manchurian": "4",
    "Veggie Burger (with Cheese)": "4",
    "Chinese Combo (Noodles + 4 balls Manchurian)": "4",
    "Pav Bhaji": "4",
    "Poha": "4",
    "Shakes, Cold Coffee": "4",
    "Shakes": "4",
    "Lassi (Salted)": "4",
    "Lassi (Sweet)": "4",
    "Coffee": "4",
    "Cold Coffee": "4",
    "Milk Badam": "4"
}

def get_item_category(item_name: str) -> str:
    return CATEGORY_MAPPING.get(item_name, "4")

def get_cart_items(cart_json: dict | None) -> dict:
    if not cart_json:
        return {}
    if "items" in cart_json and isinstance(cart_json["items"], dict):
        return cart_json["items"]
    return cart_json


def parse_whatsapp_payload(payload: dict) -> Tuple[Optional[str], Optional[str]]:
    """
    Parses incoming WhatsApp webhook payload.
    Prioritizes Meta WhatsApp Cloud API webhook shape.
    Falls back to legacy/mock formats (phone_number, message_text).
    Returns (phone_number, message_text) or (None, None) for status updates.
    """
    phone_number = None
    message_text = None

    # 1. Direct check for Meta Cloud API format (entry -> changes -> value -> messages)
    try:
        entry = payload.get("entry", [])[0]
        change = entry.get("changes", [])[0]
        val = change.get("value", {})
        
        # If this is a status update notification (sent, delivered, read, etc.), return None, None safely
        if "statuses" in val and not val.get("messages"):
            logger.info("Meta status update payload received (delivered/read/sent). Ignored safely.")
            return None, None

        msg_list = val.get("messages", [])
        if msg_list:
            msg = msg_list[0]
            phone_number = msg.get("from")
            msg_type = msg.get("type")

            if msg_type == "text":
                message_text = msg.get("text", {}).get("body")
            elif msg_type == "interactive":
                interactive = msg.get("interactive", {})
                itype = interactive.get("type")
                if itype == "button_reply":
                    reply_obj = interactive.get("button_reply", {})
                    message_text = reply_obj.get("title") or reply_obj.get("id")
                elif itype == "list_reply":
                    reply_obj = interactive.get("list_reply", {})
                    message_text = reply_obj.get("title") or reply_obj.get("id")
            elif msg_type == "button":
                button = msg.get("button", {})
                message_text = button.get("text") or button.get("payload")
            else:
                # For media, stickers, voice notes, etc., default to greeting "hi"
                message_text = "hi"
    except (IndexError, KeyError, TypeError):
        pass

    # 2. Check legacy/mock request body structure
    if not phone_number:
        phone_number = payload.get("phone_number")
    if message_text is None:
        message_text = payload.get("message_text")

    # 3. Check legacy AiSensy format as a third fallback
    if not phone_number or message_text is None:
        data = payload.get("data", {})
        if isinstance(data, dict) and data:
            message_obj = data.get("message", {})
            if isinstance(message_obj, dict) and message_obj:
                sender = message_obj.get("sender", {})
                if isinstance(sender, dict):
                    phone_number = sender.get("phone")
                text_val = message_obj.get("text")
                if text_val is not None:
                    if isinstance(text_val, dict):
                        message_text = text_val.get("body")
                    else:
                        message_text = text_val
            if not phone_number:
                contact = data.get("contact", {})
                if isinstance(contact, dict):
                    phone_number = contact.get("phone")

    if not phone_number or message_text is None:
        return None, None

    # Format phone number with leading + if strictly digits
    phone_str = str(phone_number).strip()
    if phone_str.isdigit() and not phone_str.startswith("+"):
        phone_str = "+" + phone_str

    return phone_str, str(message_text).strip()


def parse_item_selection(text: str) -> Optional[Tuple[int, int]]:
    """
    Parses item selection commands like '1', '2 x3', '14 x 2', '2x3'.
    Returns (item_index, quantity) or None.
    """
    cleaned = text.strip().lower()
    match = re.match(r"^(\d+)(?:\s*[x\*]\s*(\d+))?$", cleaned)
    if not match:
        return None
    try:
        item_idx = int(match.group(1))
        qty = int(match.group(2)) if match.group(2) else 1
        if item_idx <= 0 or qty <= 0:
            return None
        return item_idx, qty
    except ValueError:
        return None

async def handle_welcome_flow(phone_number: str, db: AsyncSession) -> str:
    """
    Welcome flow: Lists all active food courts and resets the user's state.
    Offers option '0' for quick re-ordering if customer has a previous order.
    """
    # Fetch active food courts sorted by name
    stmt = select(FoodCourt).order_by(FoodCourt.name)
    courts = (await db.execute(stmt)).scalars().all()

    if not courts:
        reply = "Welcome to Tap N Tray! Currently, there are no active food courts on campus. Please try again later."
        await send_whatsapp_message(phone_number, reply)
        return reply

    # Check for previous completed/ready order for quick re-ordering
    prev_order_stmt = (
        select(Order)
        .where(
            Order.phone_number == phone_number,
            Order.status.in_([OrderStatus.picked_up, OrderStatus.ready, OrderStatus.confirmed])
        )
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item), selectinload(Order.shop))
        .order_by(Order.created_at.desc())
        .limit(1)
    )
    last_order = (await db.execute(prev_order_stmt)).scalar_one_or_none()

    reply = "Welcome to Tap N Tray!\n"
    if last_order and last_order.order_items:
        items_summary = ", ".join([f"{item.qty}x {item.menu_item.name}" for item in last_order.order_items if item.menu_item])
        reply += f"\n0. 🔄 Re-order Previous Meal ({items_summary})\n"

    reply += "\nSelect a food court by replying with its number:\n\n"
    for idx, court in enumerate(courts, 1):
        reply += f"{idx}. {court.name}\n"

    # Save or update state
    state_stmt = select(ConversationState).where(ConversationState.phone_number == phone_number)
    state = (await db.execute(state_stmt)).scalar_one_or_none()

    if state:
        state.current_step = "awaiting_food_court"
        state.selected_food_court_id = None
        state.selected_shop_id = None
        state.cart_json = None
        state.updated_at = datetime.now(timezone.utc)
        flag_modified(state, "updated_at")
        flag_modified(state, "current_step")
    else:
        state = ConversationState(
            phone_number=phone_number,
            current_step="awaiting_food_court",
            selected_food_court_id=None,
            selected_shop_id=None,
            cart_json=None,
            updated_at=datetime.now(timezone.utc)
        )
        db.add(state)

    await db.commit()
    await send_whatsapp_message(phone_number, reply)
    return reply

@router.get("/whatsapp")
async def verify_whatsapp_webhook(
    mode: str = Query(None, alias="hub.mode"),
    token: str = Query(None, alias="hub.verify_token"),
    challenge: str = Query(None, alias="hub.challenge")
):
    """
    GET verification endpoint for Meta WhatsApp Cloud API webhooks.
    """
    if mode == "subscribe" and token == settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN:
        logger.info("Webhook verified successfully by Meta.")
        return PlainTextResponse(content=challenge)
    
    logger.warning(f"Webhook verification failed. Token mismatch: received={token}, expected={settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN}")
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Verification token mismatch"
    )

@router.post("/whatsapp")
async def whatsapp_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Main webhook endpoint for handling incoming WhatsApp messages.
    """
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload must be valid JSON"
        )

    phone_number, message_text = parse_whatsapp_payload(payload)

    # Return 200 OK for status updates (delivered, read, sent) or non-message events
    if not phone_number or message_text is None:
        return {"status": "ok", "detail": "Event received"}

    # Scoped rate-limiting by student phone number (prevents Meta server IP lockouts)
    from app.core.rate_limiter import check_and_record_rate_limit
    await check_and_record_rate_limit(
        db=db,
        identifier=phone_number,
        endpoint="/webhook/whatsapp",
        action_name="student WhatsApp message",
        max_attempts=60,
        window_minutes=1,
        is_failed_attempt=True
    )

    print(f"\n📩 INCOMING WHATSAPP MESSAGE: {phone_number} -> '{message_text}'")

    clean_text = message_text.strip().lower()

    # 1. Fetch user's conversation state (support both + leading and no-leading +)
    clean_num = phone_number.lstrip('+')
    state_stmt = select(ConversationState).where(
        ConversationState.phone_number.in_([phone_number, clean_num, f"+{clean_num}"])
    )
    state = (await db.execute(state_stmt)).scalar_one_or_none()

    # If message is a greeting keyword, ALWAYS reset to welcome flow
    if clean_text in GREETINGS:
        logger.info(f"[{phone_number}] Greeting received ('{message_text}'). Resetting to welcome flow.")
        reply = await handle_welcome_flow(phone_number, db)
        return {"status": "ok", "response": reply}

    # If no state or completed step, send welcome message and food courts list
    if not state or state.current_step == "completed":
        reply = await handle_welcome_flow(phone_number, db)
        return {"status": "ok", "response": reply}

    # Check 15-minute staleness timeout
    if state.updated_at:
        now = datetime.now(timezone.utc)
        state_time = state.updated_at
        if state_time.tzinfo is None:
            state_time = state_time.replace(tzinfo=timezone.utc)
        if (now - state_time) > timedelta(minutes=15):
            logger.info(f"[{phone_number}] Conversation state is stale ({now - state_time} > 15 mins). Resetting to welcome flow.")
            reply = await handle_welcome_flow(phone_number, db)
            return {"status": "ok", "response": reply}


    # Touch updated_at for active interaction
    state.updated_at = datetime.now(timezone.utc)
    flag_modified(state, "updated_at")

    current_step = state.current_step
    logger.info(f"[{phone_number}] Processing step '{current_step}' | text='{message_text}' | cart_json={state.cart_json}")

    # 2. State Machine Logic
    if current_step == "awaiting_food_court":
        # Check if user selected '0' for Quick Re-Order
        if message_text.strip() == "0":
            prev_order_stmt = (
                select(Order)
                .where(
                    Order.phone_number == phone_number,
                    Order.status.in_([OrderStatus.picked_up, OrderStatus.ready, OrderStatus.confirmed])
                )
                .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item), selectinload(Order.shop))
                .order_by(Order.created_at.desc())
                .limit(1)
            )
            last_order = (await db.execute(prev_order_stmt)).scalar_one_or_none()

            if last_order and last_order.order_items:
                state.selected_shop_id = last_order.shop_id
                cart = {"items": {}}
                total_amt = 0
                summary_lines = []
                for order_item in last_order.order_items:
                    if order_item.menu_item and order_item.menu_item.is_active:
                        item_id_str = str(order_item.menu_item_id)
                        cart["items"][item_id_str] = {
                            "name": order_item.menu_item.name,
                            "price": float(order_item.price_at_order_time),
                            "quantity": order_item.qty
                        }
                        subtotal = float(order_item.price_at_order_time) * order_item.qty
                        total_amt += subtotal
                        summary_lines.append(f"- {order_item.qty}x {order_item.menu_item.name} (Rs. {subtotal:.2f})")

                if cart["items"]:
                    state.cart_json = cart
                    state.current_step = "awaiting_checkout_confirmation"
                    flag_modified(state, "cart_json")
                    flag_modified(state, "current_step")
                    await db.commit()

                    reply = f"Re-ordering your previous meal from {last_order.shop.name}:\n\n"
                    reply += "\n".join(summary_lines)
                    reply += f"\n\nTotal Amount: Rs. {total_amt:.2f}\nReply 'yes' to generate your payment link, or 'menu' to reset."
                    await send_whatsapp_message(phone_number, reply)
                    return {"status": "ok", "response": reply}

        # Parse food court index selection
        selection = parse_item_selection(message_text)
        stmt = select(FoodCourt).order_by(FoodCourt.name)
        courts = (await db.execute(stmt)).scalars().all()

        if not selection or selection[0] > len(courts):
            # Invalid input: Reprompt
            reply = "Invalid selection. Please select a food court by replying with a valid number from the list:\n\n"
            for idx, court in enumerate(courts, 1):
                reply += f"{idx}. {court.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_court = courts[selection[0] - 1]
        state.selected_food_court_id = selected_court.id

        # Query active shops in that food court
        shop_stmt = select(Shop).where(
            Shop.food_court_id == selected_court.id,
            Shop.is_active == True,
            Shop.is_accepting_orders == True
        ).order_by(Shop.name)
        shops = (await db.execute(shop_stmt)).scalars().all()

        if not shops:
            # Re-prompt food court selection if no shops are active
            reply = f"No active shops found in {selected_court.name}. Please select another food court:\n\n"
            for idx, court in enumerate(courts, 1):
                reply += f"{idx}. {court.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        reply = f"Great! Select a shop in {selected_court.name} by replying with its number:\n\n"
        for idx, shop in enumerate(shops, 1):
            reply += f"{idx}. {shop.name}\n"

        state.current_step = "awaiting_shop"
        flag_modified(state, "current_step")
        flag_modified(state, "selected_food_court_id")
        await db.commit()
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    elif current_step == "awaiting_shop":
        # Query active shops to validate selection
        shop_stmt = select(Shop).where(
            Shop.food_court_id == state.selected_food_court_id,
            Shop.is_active == True,
            Shop.is_accepting_orders == True
        ).order_by(Shop.name)
        shops = (await db.execute(shop_stmt)).scalars().all()

        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(shops):
            # Invalid input: Reprompt
            reply = "Invalid selection. Please select a shop by replying with a valid number from the list:\n\n"
            for idx, shop in enumerate(shops, 1):
                reply += f"{idx}. {shop.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_shop = shops[selection[0] - 1]
        state.selected_shop_id = selected_shop.id
        flag_modified(state, "selected_shop_id")

        # Check if selected shop requires category selection flow (e.g. Vishal Dhaba or 38 BLOCK)
        if selected_shop.id == VISHAL_DHABA_ID or "38 BLOCK" in selected_shop.name.upper():
            reply = f"Great! Select a category in {selected_shop.name} by replying with its number:\n\n"
            for k, v in CATEGORIES.items():
                reply += f"{k}. {v}\n"

            state.current_step = "awaiting_category"
            state.cart_json = {}
            flag_modified(state, "cart_json")
            await db.commit()
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        # Fetch active menu items for other shops
        menu_stmt = select(MenuItem).where(MenuItem.shop_id == selected_shop.id, MenuItem.is_active == True).order_by(MenuItem.created_at)
        items = (await db.execute(menu_stmt)).scalars().all()

        if not items:
            reply = f"No active items found on the menu for {selected_shop.name}. Please select another shop:\n\n"
            for idx, shop in enumerate(shops, 1):
                reply += f"{idx}. {shop.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        reply = f"Here is the menu for {selected_shop.name}. Reply with the item number and optionally quantity (e.g. '2' or '2 x3') to add to cart:\n\n"
        for idx, item in enumerate(items, 1):
            reply += f"{idx}. {item.name} - Rs. {item.current_price:.2f}\n"

        state.current_step = "awaiting_menu_selection"
        state.cart_json = {}
        flag_modified(state, "cart_json")
        await db.commit()
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    elif current_step == "awaiting_category":
        cat_key = message_text.strip()
        if cat_key not in CATEGORIES:
            reply = "Invalid selection. Please select a category by replying with a valid number from the list:\n\n"
            for k, v in CATEGORIES.items():
                reply += f"{k}. {v}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        category_name = CATEGORIES[cat_key]

        # Store selected category in cart_json using deepcopy
        cart = copy.deepcopy(state.cart_json or {})
        cart["selected_category"] = cat_key
        if "items" not in cart:
            cart["items"] = {}
        state.cart_json = cart
        flag_modified(state, "cart_json")

        # Fetch active menu items for selected shop
        menu_stmt = select(MenuItem).where(MenuItem.shop_id == state.selected_shop_id, MenuItem.is_active == True).order_by(MenuItem.created_at)
        all_items = (await db.execute(menu_stmt)).scalars().all()
        
        # Filter items for selected category
        category_items = [item for item in all_items if get_item_category(item.name) == cat_key]

        if not category_items:
            reply = f"No items found in {category_name}. Select another category by replying with its number:\n\n"
            for k, v in CATEGORIES.items():
                reply += f"{k}. {v}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_shop_obj = await db.get(Shop, state.selected_shop_id)
        shop_name = selected_shop_obj.name if selected_shop_obj else "the shop"
        reply = f"Here is the menu for {category_name} at {shop_name}. Reply with the item number and optionally quantity (e.g. '2' or '2 x3') to add to cart:\n\n"
        for idx, item in enumerate(category_items, 1):
            reply += f"{idx}. {item.name} - Rs. {item.current_price:.2f}\n"

        state.current_step = "awaiting_menu_selection"
        flag_modified(state, "current_step")
        await db.commit()
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    elif current_step == "awaiting_menu_selection":
        # Fetch active menu items
        menu_stmt = select(MenuItem).where(MenuItem.shop_id == state.selected_shop_id, MenuItem.is_active == True).order_by(MenuItem.created_at)
        all_items = (await db.execute(menu_stmt)).scalars().all()

        cart = copy.deepcopy(state.cart_json or {})
        selected_cat = cart.get("selected_category")
        
        # Filter items if categorized flow is active
        if state.selected_shop_id == VISHAL_DHABA_ID and selected_cat:
            items = [item for item in all_items if get_item_category(item.name) == selected_cat]
        else:
            items = all_items

        # Handle 'done' to finalize ordering phase
        if message_text.strip().lower() == "done":
            active_cart = get_cart_items(state.cart_json)
            logger.info(f"[{phone_number}] Processing 'done'. cart_json={state.cart_json}, active_cart={active_cart}")
            if not active_cart:
                reply = "Your cart is empty! Select at least one item by number first."
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

            # Create Order directly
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
            await db.flush() # Populate new_order.id

            # Write initial audit log for placement
            placement_audit = AuditLog(
                order_id=new_order.id,
                staff_id=None,
                action="placed"
            )
            db.add(placement_audit)

            # Create OrderItems copying current prices
            for item_id_str, qty in active_cart.items():
                item = await db.get(MenuItem, uuid.UUID(item_id_str))
                if item:
                    order_item = OrderItem(
                        order_id=new_order.id,
                        menu_item_id=item.id,
                        qty=qty,
                        price_at_order_time=item.current_price
                    )
                    db.add(order_item)

            # Delete conversation state
            await db.delete(state)
            await db.commit()

            # Trigger real-time dashboard notification
            manager.notify(new_order.shop_id, "refresh")

            reply = "We have notified the shop. You will receive a notification once the shop accepts your order."
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        # Else, try to parse item selection
        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(items):
            reply = "Invalid selection. Reply with the item number and optional quantity (e.g. '2' or '2 x3'), or reply 'done' to review cart:\n\n"
            for idx, item in enumerate(items, 1):
                reply += f"{idx}. {item.name} - Rs. {item.current_price:.2f}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_item = items[selection[0] - 1]
        qty = selection[1]

        # Add to cart using deepcopy & flag_modified
        item_id_str = str(selected_item.id)
        if "items" in cart or state.selected_shop_id == VISHAL_DHABA_ID:
            if "items" not in cart:
                cart["items"] = {}
            cart["items"][item_id_str] = cart["items"].get(item_id_str, 0) + qty
        else:
            cart[item_id_str] = cart.get(item_id_str, 0) + qty

        state.cart_json = cart
        flag_modified(state, "cart_json")
        await db.commit()
        logger.info(f"[{phone_number}] Added item {selected_item.name} (qty={qty}). Updated cart_json={state.cart_json}")

        reply = f"Added {qty} x {selected_item.name} to your cart.\nReply with another item number and quantity, or reply 'done' to confirm your order."
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    elif current_step in ["awaiting_confirmation", "awaiting_checkout_confirmation"]:
        if message_text.strip().lower() == "yes":
            active_cart = get_cart_items(state.cart_json)
            if not active_cart:
                # Fallback: cart empty
                await handle_welcome_flow(phone_number, db)
                return {"status": "ok"}

            # Create Order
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
            await db.flush() # Populate new_order.id

            # Write initial audit log for placement
            placement_audit = AuditLog(
                order_id=new_order.id,
                staff_id=None,
                action="placed"
            )
            db.add(placement_audit)

            # Create OrderItems copying current prices
            for item_id_str, qty_val in active_cart.items():
                item = await db.get(MenuItem, uuid.UUID(item_id_str))
                if item:
                    item_qty = int(qty_val.get("quantity", 1)) if isinstance(qty_val, dict) else int(qty_val)
                    order_item = OrderItem(
                        order_id=new_order.id,
                        menu_item_id=item.id,
                        qty=item_qty,
                        price_at_order_time=item.current_price
                    )

                    db.add(order_item)

            # Delete conversation state
            await db.delete(state)
            await db.commit()

            # Trigger real-time dashboard notification
            manager.notify(new_order.shop_id, "refresh")

            reply = "We have notified the shop. You will receive a notification once the shop accepts your order."
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}
        else:
            # Reset conversation state and go back to welcome
            await handle_welcome_flow(phone_number, db)
            return {"status": "ok"}

    return {"status": "ok"}

@router.post("/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    # Retrieve signature
    signature = request.headers.get("X-Razorpay-Signature")
    if not signature:
        logger.warning("Missing X-Razorpay-Signature header in webhook")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing signature header"
        )
        
    body_bytes = await request.body()
    
    # Calculate computed signature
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
        
    # Extract identifiers
    plink_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("id")
    ref_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("reference_id")
    pay_order_id = payload.get("payload", {}).get("payment", {}).get("entity", {}).get("notes", {}).get("order_id")
    
    order = None
    # 1. Search by reference_id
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
            
    # 2. Search by pay_order_id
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
            
    # 3. Search by payment_link_id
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
        
    if order.status != OrderStatus.awaiting_payment:
        return {"status": "ok", "detail": f"Order status is {order.status.value}, ignored"}
        
    # Transition status
    order.status = OrderStatus.confirmed
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=None,
        action="payment_confirmed"
    )
    db.add(audit)
    await db.commit()
    
    # Trigger real-time dashboard notification
    manager.notify(order.shop_id, "refresh")
    
    # Notify student
    student_phone = order.phone_number or "+19876543210"
    msg = f"Payment verified! Order #{order.order_number} is confirmed and preparing."
    await send_whatsapp_message(student_phone, msg)
    
    return {"status": "ok", "detail": "Payment confirmed successfully"}
