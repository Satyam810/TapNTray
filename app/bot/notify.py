"""
Telling the student what the shop decided about a request (accept first, then pay).

Used by the vendor endpoints and the request-expiry job, after their own commit:
- accepted: the pay link (2-minute window); the waiting conversation is closed;
- rejected or not answered in time: nothing was charged; up to 2 free times as buttons plus
  "Other shops". The conversation goes back to the time choice (same cart) so those buttons
  work. If the student has meanwhile started something else, they get the text with a Menu button.
Orders from the old flow keep their old wording.
"""
import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import messages
from app.bot.context import Buttons, Text, update_state
from app.bot.state import load_state
from app.models import ConversationState, Order, OrderItem, PickupSlot, Shop
from app.billing.wa_costs import about_shop
from app.services.whatsapp import send_order_whatsapp, send_whatsapp_interactive_buttons, send_whatsapp_message
from app.slots.engine import SlotTime
from app.slots.suggest import free_slots_near

logger = logging.getLogger("app.bot.notify")


async def _waiting_state(db: AsyncSession, order: Order) -> ConversationState | None:
    if not order.phone_number:   # no conversation to look up
        return None
    state = await load_state(db, order.phone_number)
    if (state is not None and state.current_step == "awaiting_vendor_decision"
            and (state.cart_json or {}).get("pending_order_id") == str(order.id)):
        return state
    return None


async def _send(order: Order, message: Text | Buttons) -> None:
    # Called after the caller's commit: a missing number must never turn a done action into an error
    if not order.phone_number:
        logger.error(f"Order {order.id} has no phone number; skipping WhatsApp message.")
        return
    try:
        with about_shop(order.shop_id):
            if isinstance(message, Buttons):
                await send_whatsapp_interactive_buttons(order.phone_number, message.body, message.buttons)
            else:
                await send_whatsapp_message(order.phone_number, message.text)
    except Exception as err:
        logger.error(f"Message about order {order.id} failed: {err}")


async def notify_request_accepted(db: AsyncSession, order: Order, url: str) -> Text:
    state = await _waiting_state(db, order)
    if state is not None:
        await db.delete(state)
        await db.commit()
    slot_row = await db.get(PickupSlot, order.pickup_slot_id)
    message = Text(messages.order_accepted_pay(order.order_number, slot_row.starts_at, slot_row.ends_at,
                                               order.checkout_amount, url))
    await _send(order, message)
    return message


async def notify_request_declined(db: AsyncSession, order: Order, *, timed_out: bool,
                                  now_utc: datetime) -> Text | Buttons:
    if order.pickup_slot_id is None:   # old flow
        ref = order.order_number or str(order.id)[-6:].upper()
        legacy = messages.legacy_request_declined(ref, timed_out)
        try:
            await send_order_whatsapp(order, legacy)
        except Exception as err:
            logger.error(f"Message about order {order.id} failed: {err}")
        return Text(legacy)

    shop = await db.get(Shop, order.shop_id)
    slot_row = await db.get(PickupSlot, order.pickup_slot_id)
    lines = (await db.execute(select(OrderItem.menu_item_id, OrderItem.qty).where(OrderItem.order_id == order.id))).all()
    cart = {item_id: qty for item_id, qty in lines}
    free = await free_slots_near(db, shop, SlotTime(slot_row.starts_at, slot_row.ends_at), cart, now_utc)

    state = await _waiting_state(db, order)
    if state is not None:
        kept = {k: v for k, v in (state.cart_json or {}).items() if k != "pending_order_id"}
        update_state(state, current_step="awaiting_slot_choice", cart_json=kept, updated_at=now_utc)
        await db.commit()
    body = messages.request_declined(shop.name)
    if state is None:
        message: Text | Buttons = Buttons(body, [messages.MENU_BUTTON])
    else:
        message = Buttons(body, [messages.book_button(s.start) for s in free[:2]] + [messages.OTHER_SHOPS_BUTTON])
    await _send(order, message)
    return message


async def order_for(db: AsyncSession, order_id: uuid.UUID) -> Order:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()
