"""Step awaiting_slot_selection: pick a pickup slot, create the order and send the payment link."""
import copy
import logging
import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from app.bot import messages
from app.bot.context import Reply, Turn, text
from app.bot.orders import get_next_order_number
from app.bot.slots import offered_slots, pick_slot
from app.models import AuditLog, Order, OrderItem, OrderStatus
from app.services.payment import calculate_checkout_amount, create_razorpay_payment_link

logger = logging.getLogger("app.bot.handlers.slot")


async def handle(turn: Turn) -> Reply:
    db, state = turn.db, turn.state
    cart = copy.deepcopy(state.cart_json or {})
    all_slots = offered_slots(cart)
    active_items = cart.get("items", {})

    selected_slot_data = pick_slot(turn.message_text, turn.clean_text, all_slots)
    if not selected_slot_data:
        return text(messages.invalid_slot(all_slots))

    slot_start = selected_slot_data["slot_start"]
    slot_end = selected_slot_data["slot_end"]
    try:
        scheduled_date_obj = datetime.strptime(selected_slot_data["date_str"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        scheduled_date_obj = datetime.now(timezone.utc)

    shop_id_val = state.selected_shop_id
    if not shop_id_val and "shop_id" in cart:
        try:
            shop_id_val = uuid.UUID(str(cart["shop_id"]))
        except (ValueError, TypeError):
            pass

    next_num = await get_next_order_number(db, shop_id_val)
    new_order = Order(
        student_reg_no="PLACEHOLDER_REG_NO",
        phone_number=turn.phone_number,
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
    db.add(AuditLog(order_id=new_order.id, staff_id=None, action="placed_scheduled"))

    item_total = Decimal("0.00")
    for entry in active_items.values():
        line_price = Decimal(str(entry["price"]))
        line_qty = int(entry["qty"])
        item_total += line_price * line_qty
        db.add(OrderItem(
            order_id=new_order.id,
            menu_item_id=uuid.UUID(entry["menu_item_id"]),
            variant_name=entry.get("variant_name"),
            qty=line_qty,
            price_at_order_time=line_price
        ))

    checkout_amount = calculate_checkout_amount(item_total)
    try:
        link_id, short_url = await create_razorpay_payment_link(
            order_id=new_order.id,
            item_total=item_total,
            checkout_amount=checkout_amount,
            phone_number=turn.phone_number
        )
    except Exception as pay_err:
        logger.error(f"Razorpay link creation failed for scheduled order {new_order.id}: {pay_err}")
        # Nothing is saved: the dispatcher rolls back the order and keeps the state as it was.
        return text(messages.PAYMENT_SETUP_FAILED)

    new_order.razorpay_payment_link_id = link_id
    new_order.checkout_amount = checkout_amount
    await db.delete(state)
    return text(messages.scheduled_payment_link(slot_start, slot_end, checkout_amount, short_url), commit=True)
