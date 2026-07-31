import re
import uuid
import logging
import hmac
import hashlib
import copy
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Any, Tuple, Dict, Optional, List
from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.database import get_db
from app.core.events import manager
from app.models import Area, SubArea, Shop, Category, MenuItem, Order, OrderStatus, OrderItem, ConversationState, AuditLog

from app.services.whatsapp import (
    send_whatsapp_message, 
    send_whatsapp_interactive_buttons, 
    send_whatsapp_interactive_list
)
from app.core.events import manager

logger = logging.getLogger("app.api.webhook")

import secrets
from zoneinfo import ZoneInfo
from sqlalchemy import func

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

def parse_whatsapp_payload(payload: dict) -> Tuple[Optional[str], Optional[str]]:
    phone_number = None
    message_text = None

    try:
        entry = payload.get("entry", [])[0]
        change = entry.get("changes", [])[0]
        val = change.get("value", {})
        
        if "statuses" in val and not val.get("messages"):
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

    if not phone_number:
        phone_number = payload.get("phone_number")
    if message_text is None:
        message_text = payload.get("message_text")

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

    phone_str = str(phone_number).strip()
    if phone_str.isdigit() and not phone_str.startswith("+"):
        phone_str = "+" + phone_str

    return phone_str, str(message_text).strip()

def parse_item_selection(text: str) -> Optional[Tuple[int, int]]:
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
    stmt = select(Area).where(Area.is_active == True).order_by(Area.name)
    areas = (await db.execute(stmt)).scalars().all()

    if not areas:
        reply = "Welcome to Tap N Tray! Currently, there are no active areas on campus."
        await send_whatsapp_message(phone_number, reply)
        return reply

    reply = "Welcome to Tap N Tray!\n"
    reply += "\nSelect an Area by replying with its number:\n\n"
    for idx, area in enumerate(areas, 1):
        reply += f"{idx}. {area.name}\n"

    state_stmt = select(ConversationState).where(ConversationState.phone_number == phone_number)
    state = (await db.execute(state_stmt)).scalar_one_or_none()

    if state:
        state.current_step = "awaiting_area"
        state.selected_area_id = None
        state.selected_sub_area_id = None
        state.selected_shop_id = None
        state.selected_category_id = None
        state.cart_json = None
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
            current_step="awaiting_area",
            selected_area_id=None,
            selected_sub_area_id=None,
            selected_shop_id=None,
            selected_category_id=None,
            cart_json=None,
            updated_at=datetime.now(timezone.utc)
        )
        db.add(state)

    await db.commit()
    await send_whatsapp_message(phone_number, reply)
    return reply

def get_grouped_distinct_items(items: List[MenuItem]) -> List[dict]:
    """
    Groups menu items by distinct base name, deduplicating identical variants.
    Returns a list of dicts: {"name": str, "variants": [MenuItem]}
    """
    grouped = []
    seen = {}
    for item in items:
        name = item.name.strip()
        var_name = (item.variant or "").strip()
        price = item.current_price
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
        key = (item.name.strip().lower(), item.current_price)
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
        variants = entry["variants"]
        if len(variants) == 1:
            var_label = f" ({variants[0].variant})" if variants[0].variant else ""
            lines.append(f"{idx}. {entry['name']}{var_label} - Rs. {variants[0].current_price:.2f}")
        else:
            min_price = min(v.current_price for v in variants)
            max_price = max(v.current_price for v in variants)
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

@router.post("/whatsapp")
async def whatsapp_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload must be valid JSON"
        )

    phone_number, message_text = parse_whatsapp_payload(payload)

    if not phone_number or message_text is None:
        return {"status": "ok", "detail": "Event received"}

    clean_text = message_text.strip().lower()

    clean_num = phone_number.lstrip('+')
    state_stmt = select(ConversationState).where(
        ConversationState.phone_number.in_([phone_number, clean_num, f"+{clean_num}"])
    )
    state = (await db.execute(state_stmt)).scalar_one_or_none()

    if clean_text in GREETINGS:
        reply = await handle_welcome_flow(phone_number, db)
        return {"status": "ok", "response": reply}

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

    # --- STEP 1: AWAITING AREA ---
    if current_step == "awaiting_area":
        stmt = select(Area).where(Area.is_active == True).order_by(Area.name)
        areas = (await db.execute(stmt)).scalars().all()

        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(areas):
            reply = "Invalid selection. Please reply with a valid Area number:\n\n"
            for idx, area in enumerate(areas, 1):
                reply += f"{idx}. {area.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_area = areas[selection[0] - 1]
        state.selected_area_id = selected_area.id
        flag_modified(state, "selected_area_id")

        sa_stmt = select(SubArea).where(SubArea.area_id == selected_area.id, SubArea.is_active == True).order_by(SubArea.name)
        sub_areas = (await db.execute(sa_stmt)).scalars().all()

        if not sub_areas:
            reply = f"No active sub-areas in {selected_area.name}. Please select another Area."
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        reply = f"Great! Select a Block/Sub-Area in {selected_area.name} by replying with its number:\n\n"
        for idx, sa in enumerate(sub_areas, 1):
            reply += f"{idx}. {sa.name}\n"

        state.current_step = "awaiting_sub_area"
        flag_modified(state, "current_step")
        await db.commit()
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    # --- STEP 2: AWAITING SUB-AREA ---
    elif current_step == "awaiting_sub_area":
        sa_stmt = select(SubArea).where(SubArea.area_id == state.selected_area_id, SubArea.is_active == True).order_by(SubArea.name)
        sub_areas = (await db.execute(sa_stmt)).scalars().all()

        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(sub_areas):
            reply = "Invalid selection. Please reply with a valid number from the list:\n\n"
            for idx, sa in enumerate(sub_areas, 1):
                reply += f"{idx}. {sa.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_sa = sub_areas[selection[0] - 1]
        state.selected_sub_area_id = selected_sa.id
        flag_modified(state, "selected_sub_area_id")

        sh_stmt = select(Shop).where(Shop.sub_area_id == selected_sa.id, Shop.is_active == True, Shop.is_accepting_orders == True).order_by(Shop.name)
        shops = (await db.execute(sh_stmt)).scalars().all()

        if not shops:
            reply = f"No active shops in {selected_sa.name}. Please select another Block."
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        reply = f"Select a shop in {selected_sa.name}:\n\n"
        for idx, shop in enumerate(shops, 1):
            reply += f"{idx}. {shop.name}\n"

        state.current_step = "awaiting_shop"
        flag_modified(state, "current_step")
        await db.commit()
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    # --- STEP 3: AWAITING SHOP ---
    elif current_step == "awaiting_shop":
        sh_stmt = select(Shop).where(Shop.sub_area_id == state.selected_sub_area_id, Shop.is_active == True, Shop.is_accepting_orders == True).order_by(Shop.name)
        shops = (await db.execute(sh_stmt)).scalars().all()

        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(shops):
            reply = "Invalid selection. Please reply with a valid shop number from the list:\n\n"
            for idx, shop in enumerate(shops, 1):
                reply += f"{idx}. {shop.name}\n"
            await send_whatsapp_message(phone_number, reply)
            return {"status": "ok", "response": reply}

        selected_shop = shops[selection[0] - 1]
        state.selected_shop_id = selected_shop.id
        flag_modified(state, "selected_shop_id")

        cat_stmt = select(Category).where(Category.shop_id == selected_shop.id, Category.is_active == True).order_by(Category.display_order, Category.name)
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
        total_pages = (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE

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
        cat_obj = await db.get(Category, state.selected_category_id)
        cat_name = cat_obj.name if cat_obj else "Category"

        menu_stmt = select(MenuItem).where(MenuItem.category_id == state.selected_category_id, MenuItem.is_active == True).order_by(MenuItem.name)
        items = (await db.execute(menu_stmt)).scalars().all()

        grouped_items = get_grouped_distinct_items(items)
        total_pages = max(1, (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE)

        cart = copy.deepcopy(state.cart_json or {})
        if "items" not in cart:
            cart["items"] = {}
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

        # Handle 'done' command
        if clean_text == "done":
            active_items = cart.get("items", {})
            if not active_items:
                reply = "Your cart is empty! Select at least one item first."
                await send_whatsapp_message(phone_number, reply)
                return {"status": "ok", "response": reply}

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
                item_uuid = uuid.UUID(entry["menu_item_id"])
                order_item = OrderItem(
                    order_id=new_order.id,
                    menu_item_id=item_uuid,
                    variant_name=entry.get("variant_name"),
                    qty=int(entry["qty"]),
                    price_at_order_time=Decimal(str(entry["price"]))
                )
                db.add(order_item)

            await db.delete(state)
            await db.commit()

            manager.notify(new_order.shop_id, "refresh")

            reply = "We have notified the vendor with your exact items and variants. You will receive a notification once the shop accepts your order."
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

            if len(variants) <= 3:
                # Send Meta WhatsApp Interactive Buttons (<= 3 choices)
                buttons = []
                text_lines = [body_text + "\n"]
                for idx, var_item in enumerate(variants, 1):
                    var_label = var_item.variant or f"Option {idx}"
                    lbl = f"{idx}. {var_label} - Rs. {var_item.current_price:.2f}"
                    buttons.append({"id": str(idx), "title": lbl})
                    text_lines.append(lbl)
                await send_whatsapp_interactive_buttons(phone_number, body_text, buttons)
                return {"status": "ok", "response": "\n".join(text_lines)}
            else:
                # Send Meta WhatsApp Interactive List (4 - 10 choices)
                rows = []
                text_lines = [body_text + "\n"]
                for idx, var_item in enumerate(variants, 1):
                    var_label = var_item.variant or f"Option {idx}"
                    rows.append({
                        "id": str(idx),
                        "title": f"{idx}. {var_label}",
                        "description": f"Rs. {var_item.current_price:.2f}"
                    })
                    text_lines.append(f"{idx}. {var_label} - Rs. {var_item.current_price:.2f}")
                await send_whatsapp_interactive_list(phone_number, body_text, "Select Size", rows)
                return {"status": "ok", "response": "\n".join(text_lines)}

        # Single unique variant item
        chosen_item = variants[0]
        is_pizza_cat = "pizza" in cat_name.lower() if cat_name else False
        toppings = await get_shop_topping_items(state.selected_shop_id, db) if is_pizza_cat else []

        if toppings:
            cart["pending_pizza"] = {
                "menu_item_id": str(chosen_item.id),
                "name": chosen_item.name,
                "variant_name": chosen_item.variant,
                "price": float(chosen_item.current_price),
                "qty": qty
            }
            state.cart_json = cart
            state.current_step = "awaiting_topping_selection"
            flag_modified(state, "cart_json")
            flag_modified(state, "current_step")
            await db.commit()

            var_str = f" ({chosen_item.variant})" if chosen_item.variant else ""
            body_text = f"Would you like to add a topping to your {chosen_item.name}{var_str}? (Optional)"

            options = []
            text_lines = [body_text + "\n"]
            for idx, t_item in enumerate(toppings, 1):
                lbl = f"{t_item.name} - Rs. {t_item.current_price:.2f}"
                options.append({"id": str(idx), "title": f"{idx}. {t_item.name}"})
                text_lines.append(f"{idx}. {lbl}")

            skip_idx = len(toppings) + 1
            options.append({"id": str(skip_idx), "title": f"{skip_idx}. None / Skip"})
            text_lines.append(f"{skip_idx}. None / Skip")

            if len(options) <= 3:
                await send_whatsapp_interactive_buttons(phone_number, body_text, options)
            else:
                rows = [{"id": o["id"], "title": o["title"][:24]} for o in options]
                await send_whatsapp_interactive_list(phone_number, body_text, "Select Topping", rows)
            return {"status": "ok", "response": "\n".join(text_lines)}

        # Direct add to cart (non-pizza or shop has no toppings)
        item_key = str(chosen_item.id)
        cart["items"][item_key] = {
            "menu_item_id": str(chosen_item.id),
            "name": chosen_item.name,
            "variant_name": chosen_item.variant,
            "price": float(chosen_item.current_price),
            "qty": cart["items"].get(item_key, {}).get("qty", 0) + qty
        }

        state.cart_json = cart
        flag_modified(state, "cart_json")
        await db.commit()

        var_label = f" ({chosen_item.variant})" if chosen_item.variant else ""
        reply = f"Added {qty} x {chosen_item.name}{var_label} at Rs. {chosen_item.current_price:.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    # --- STEP 6: AWAITING VARIANT SELECTION ---
    elif current_step == "awaiting_variant_selection":
        cart = copy.deepcopy(state.cart_json or {})
        pending_name = cart.get("pending_item_name")
        pending_qty = cart.get("pending_qty", 1)

        var_stmt = select(MenuItem).where(
            MenuItem.category_id == state.selected_category_id,
            MenuItem.name == pending_name,
            MenuItem.is_active == True
        ).order_by(MenuItem.current_price)
        raw_variants = (await db.execute(var_stmt)).scalars().all()

        # Deduplicate variants
        variants = []
        seen_keys = set()
        for v in raw_variants:
            var_name = (v.variant or "").strip()
            v_key = (var_name, v.current_price)
            if v_key not in seen_keys:
                seen_keys.add(v_key)
                variants.append(v)

        selection = parse_item_selection(message_text)
        if not selection or selection[0] > len(variants):
            body_text = f"Invalid variant selection. Please select a valid size for {pending_name}:"
            if len(variants) <= 3:
                buttons = [{"id": str(idx), "title": f"{idx}. {v.variant or 'Standard'} - Rs. {v.current_price:.2f}"} for idx, v in enumerate(variants, 1)]
                await send_whatsapp_interactive_buttons(phone_number, body_text, buttons)
            else:
                rows = [{"id": str(idx), "title": f"{idx}. {v.variant or 'Standard'}", "description": f"Rs. {v.current_price:.2f}"} for idx, v in enumerate(variants, 1)]
                await send_whatsapp_interactive_list(phone_number, body_text, "Select Size", rows)
            return {"status": "ok", "response": body_text}

        chosen_variant_item = variants[selection[0] - 1]

        cat_obj = await db.get(Category, state.selected_category_id)
        cat_name_val = cat_obj.name if cat_obj else ""
        is_pizza_cat = "pizza" in cat_name_val.lower()
        toppings = await get_shop_topping_items(state.selected_shop_id, db) if is_pizza_cat else []

        if toppings:
            cart["pending_pizza"] = {
                "menu_item_id": str(chosen_variant_item.id),
                "name": chosen_variant_item.name,
                "variant_name": chosen_variant_item.variant,
                "price": float(chosen_variant_item.current_price),
                "qty": pending_qty
            }
            cart.pop("pending_item_name", None)
            cart.pop("pending_qty", None)

            state.cart_json = cart
            state.current_step = "awaiting_topping_selection"
            flag_modified(state, "cart_json")
            flag_modified(state, "current_step")
            await db.commit()

            var_str = f" ({chosen_variant_item.variant})" if chosen_variant_item.variant else ""
            body_text = f"Would you like to add a topping to your {chosen_variant_item.name}{var_str}? (Optional)"

            options = []
            text_lines = [body_text + "\n"]
            for idx, t_item in enumerate(toppings, 1):
                lbl = f"{t_item.name} - Rs. {t_item.current_price:.2f}"
                options.append({"id": str(idx), "title": f"{idx}. {t_item.name}"})
                text_lines.append(f"{idx}. {lbl}")

            skip_idx = len(toppings) + 1
            options.append({"id": str(skip_idx), "title": f"{skip_idx}. None / Skip"})
            text_lines.append(f"{skip_idx}. None / Skip")

            if len(options) <= 3:
                await send_whatsapp_interactive_buttons(phone_number, body_text, options)
            else:
                rows = [{"id": o["id"], "title": o["title"][:24]} for o in options]
                await send_whatsapp_interactive_list(phone_number, body_text, "Select Topping", rows)
            return {"status": "ok", "response": "\n".join(text_lines)}

        item_key = str(chosen_variant_item.id)
        if "items" not in cart:
            cart["items"] = {}

        cart["items"][item_key] = {
            "menu_item_id": str(chosen_variant_item.id),
            "name": chosen_variant_item.name,
            "variant_name": chosen_variant_item.variant,
            "price": float(chosen_variant_item.current_price),
            "qty": cart["items"].get(item_key, {}).get("qty", 0) + pending_qty
        }

        cart.pop("pending_item_name", None)
        cart.pop("pending_qty", None)

        state.cart_json = cart
        state.current_step = "awaiting_menu_selection"
        flag_modified(state, "cart_json")
        flag_modified(state, "current_step")
        await db.commit()

        var_label = chosen_variant_item.variant or "Standard"
        reply = f"Added {pending_qty} x {chosen_variant_item.name} ({var_label}) at Rs. {chosen_variant_item.current_price:.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    # --- STEP 7: AWAITING TOPPING SELECTION ---
    elif current_step == "awaiting_topping_selection":
        cart = copy.deepcopy(state.cart_json or {})
        pending_pizza = cart.get("pending_pizza", {})
        toppings = await get_shop_topping_items(state.selected_shop_id, db)
        skip_idx = len(toppings) + 1

        selection = parse_item_selection(message_text)
        is_skip = (clean_text in ["none", "skip", "no", "n"]) or (selection and selection[0] == skip_idx)

        if not is_skip and (not selection or selection[0] < 1 or selection[0] > len(toppings)):
            var_str = f" ({pending_pizza.get('variant_name')})" if pending_pizza.get("variant_name") else ""
            body_text = f"Invalid selection. Would you like to add a topping to your {pending_pizza.get('name', 'Pizza')}{var_str}? (Optional)"
            options = []
            for idx, t_item in enumerate(toppings, 1):
                options.append({"id": str(idx), "title": f"{idx}. {t_item.name}"})
            options.append({"id": str(skip_idx), "title": f"{skip_idx}. None / Skip"})

            if len(options) <= 3:
                await send_whatsapp_interactive_buttons(phone_number, body_text, options)
            else:
                rows = [{"id": o["id"], "title": o["title"][:24]} for o in options]
                await send_whatsapp_interactive_list(phone_number, body_text, "Select Topping", rows)
            return {"status": "ok", "response": body_text}

        if "items" not in cart:
            cart["items"] = {}

        p_key = pending_pizza["menu_item_id"]
        cart["items"][p_key] = {
            "menu_item_id": pending_pizza["menu_item_id"],
            "name": pending_pizza["name"],
            "variant_name": pending_pizza.get("variant_name"),
            "price": float(pending_pizza["price"]),
            "qty": cart["items"].get(p_key, {}).get("qty", 0) + pending_pizza.get("qty", 1)
        }

        if not is_skip:
            chosen_topping = toppings[selection[0] - 1]
            t_key = str(chosen_topping.id)
            cart["items"][t_key] = {
                "menu_item_id": str(chosen_topping.id),
                "name": chosen_topping.name,
                "variant_name": chosen_topping.variant,
                "price": float(chosen_topping.current_price),
                "qty": cart["items"].get(t_key, {}).get("qty", 0) + pending_pizza.get("qty", 1)
            }

        cart.pop("pending_pizza", None)
        state.cart_json = cart
        state.current_step = "awaiting_menu_selection"
        flag_modified(state, "cart_json")
        flag_modified(state, "current_step")
        await db.commit()

        var_label = f" ({pending_pizza.get('variant_name')})" if pending_pizza.get("variant_name") else ""
        if not is_skip:
            reply = f"Added {pending_pizza['qty']} x {pending_pizza['name']}{var_label} at Rs. {pending_pizza['price']:.2f} and {pending_pizza['qty']} x {chosen_topping.name} at Rs. {chosen_topping.current_price:.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."
        else:
            reply = f"Added {pending_pizza['qty']} x {pending_pizza['name']}{var_label} at Rs. {pending_pizza['price']:.2f} to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."

        await send_whatsapp_message(phone_number, reply)
        return {"status": "ok", "response": reply}

    return {"status": "ok"}


@router.post("/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Receives, validates HMAC SHA256 signatures against RAZORPAY_WEBHOOK_SECRET,
    and verifies payment link completions. Confirmed payments transition orders to
    confirmed, log audit history, refresh live vendor dashboard, and alert student.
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
        
    if order.status != OrderStatus.awaiting_payment:
        return {"status": "ok", "detail": f"Order status is {order.status.value}, ignored"}
        
    order.status = OrderStatus.confirmed
    
    audit = AuditLog(
        order_id=order.id,
        staff_id=None,
        action="payment_confirmed"
    )
    db.add(audit)
    await db.commit()
    
    # Notify live vendor dashboard
    manager.notify(order.shop_id, "refresh")
    
    student_phone = order.phone_number or "+19876543210"
    order_ref = order.order_number or str(order.id)[-6:].upper()
    msg = f"Your payment has been successfully verified! Your order #{order_ref} is now confirmed and being prepared."
    await send_whatsapp_message(student_phone, msg)
    
    return {"status": "ok", "detail": "Payment confirmed successfully"}
