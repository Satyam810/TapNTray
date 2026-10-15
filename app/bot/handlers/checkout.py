"""
'done' at the menu: instant orders go straight to the vendor (pending_vendor); scheduled orders
first get a slot list and move to awaiting_slot_selection (see handlers/slot.py).
"""
import copy
import secrets
import uuid
from decimal import Decimal

from sqlalchemy import select

from app.bot import messages
from app.bot.context import Reply, Turn, text, update_state
from app.bot.orders import get_next_order_number
from app.bot.slots import compute_checkout_slots
from app.core.events import manager
from app.models import AuditLog, ConversationState, Order, OrderItem, OrderStatus


async def handle_done(turn: Turn, cart: dict) -> Reply:
    active_items = cart.get("items", {})
    if not active_items:
        return text(messages.EMPTY_CART)

    if cart.get("ordering_mode", "instant") == "scheduled":
        return await _offer_slots(turn, cart, active_items)
    return await _place_instant_order(turn, active_items)


async def _offer_slots(turn: Turn, cart: dict, active_items: dict) -> Reply:
    all_slots = await compute_checkout_slots(turn.db, turn.state.selected_shop_id, active_items)
    if not all_slots:
        return text(messages.SLOTS_FULL)

    cart["open_slots_data"] = all_slots
    # Looked up again by the exact incoming number (kept as-is; see the bug list in the PR).
    stmt = select(ConversationState).where(ConversationState.phone_number == turn.phone_number)
    current_state = (await turn.db.execute(stmt)).scalars().first()
    if current_state:
        update_state(current_state, cart_json=copy.deepcopy(cart), current_step="awaiting_slot_selection")
    return text(messages.slot_list(all_slots), commit=current_state is not None)


async def _place_instant_order(turn: Turn, active_items: dict) -> Reply:
    db, state = turn.db, turn.state
    next_num = await get_next_order_number(db, state.selected_shop_id)
    new_order = Order(
        student_reg_no="PLACEHOLDER_REG_NO",
        phone_number=turn.phone_number,
        shop_id=state.selected_shop_id,
        status=OrderStatus.pending_vendor,
        order_number=next_num,
        pickup_token=secrets.token_urlsafe(32)
    )
    db.add(new_order)
    await db.flush()
    db.add(AuditLog(order_id=new_order.id, staff_id=None, action="placed"))

    for entry in active_items.values():
        if not isinstance(entry, dict) or "menu_item_id" not in entry:
            continue
        try:
            item_uuid = uuid.UUID(entry["menu_item_id"])
        except (ValueError, TypeError):
            continue
        db.add(OrderItem(
            order_id=new_order.id,
            menu_item_id=item_uuid,
            variant_name=entry.get("variant_name"),
            qty=int(entry.get("qty", 1)),
            price_at_order_time=Decimal(str(entry.get("price", 0)))
        ))

    await db.delete(state)
    reply = text(messages.INSTANT_ORDER_PLACED, commit=True)
    reply.after_commit.append(lambda: manager.notify(new_order.shop_id, "refresh"))
    return reply
