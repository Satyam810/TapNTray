"""
Entry point for one incoming WhatsApp message.

Every message id is claimed in the database first; a repeat delivery does nothing (bug #13,
app/bot/dedup.py). Then, in order:
  1. greeting ("hi", "menu", ...)          -> restart at the main menu (Browse / Search / Reorder)
  2. cancel keyword                        -> cancel the latest active order
  2b. acknowledgement ("ok", "thanks")     -> no reply at all (app/bot/smalltalk.py)
  3. no state, or a finished conversation  -> restart
  4. state older than the staleness window -> restart
  5. otherwise the handler for state.current_step (unknown or retired steps restart, bug #12)

One session per message. The handler returns a Reply; this module commits or rolls back,
then sends. Any exception rolls back and sends a short error with a Menu button. Even when nothing else is
saved (an invalid reply), the session's updated_at is, so mistyping doesn't let it expire
(bug #1). Phone numbers are normalised once here (bug #2).
"""
import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

from sqlalchemy import update

from app.bot import messages
from app.bot.dedup import claim_message
from app.bot.context import Buttons, ListMessage, Reply, Text, Turn, update_state
from app.bot.handlers import (
    area, cancel, cart_edit, category, main_menu, menu, pickup, reorder, search, shop, slot_choice, topping, variant,
    vendor_wait,
)
from app.bot.parsing import CANCEL_COMMANDS, parse_whatsapp_payload
from app.bot.smalltalk import is_ack, is_greeting
from app.bot.state import is_stale, load_state, start_welcome
from app.core.database import AsyncSessionLocal
from app.core.logging_utils import mask_phone
from app.core.phone import normalize_phone
from app.models import ConversationState
from app.services.whatsapp import (
    send_whatsapp_interactive_buttons,
    send_whatsapp_interactive_list,
    send_whatsapp_message,
)
from app.services.whatsapp_window import record_inbound
from app.shops.visibility import viewing_as

logger = logging.getLogger("app.bot.dispatcher")

Handler = Callable[[Turn], Awaitable[Reply]]

STEP_HANDLERS: dict[str, Handler] = {
    "awaiting_main_menu": main_menu.handle,
    "awaiting_search": search.handle,
    "awaiting_reorder": reorder.handle,
    "awaiting_area": area.handle,
    "awaiting_shop": shop.handle,
    "awaiting_category": category.handle,
    "awaiting_menu_selection": menu.handle,
    "awaiting_variant_selection": variant.handle,
    "awaiting_topping_selection": topping.handle,
    "awaiting_pickup_choice": pickup.handle,
    "awaiting_slot_choice": slot_choice.handle,
    "awaiting_vendor_decision": vendor_wait.handle,
    "awaiting_cart_edit": cart_edit.handle,
    "awaiting_cart_line": cart_edit.handle_line,
}


# Steps where "done" is the checkout word, not an acknowledgement
CHECKOUT_STEPS = frozenset({
    "awaiting_category", "awaiting_menu_selection", "awaiting_cart_edit", "awaiting_cart_line",
    "awaiting_pickup_choice", "awaiting_slot_choice",
})


def is_silent_ack(turn: Turn) -> bool:
    """"ok", "thanks", 👍 ...: no reply (app/bot/smalltalk.py)."""
    if not is_ack(turn.message_text):
        return False
    state = turn.state
    checking_out = (turn.clean_text == messages.CHECKOUT_ID and state is not None and not is_stale(state)
                    and state.current_step in CHECKOUT_STEPS)
    return not checking_out


async def route(turn: Turn) -> Reply:
    with viewing_as(turn.phone_number):   # demo shops only for test phones (app/shops/visibility.py)
        return await _route(turn)


async def _route(turn: Turn) -> Reply:
    if is_greeting(turn.message_text):
        return await start_welcome(turn.db, turn.phone_number)

    if turn.clean_text in CANCEL_COMMANDS:
        return await cancel.handle(turn)

    if is_silent_ack(turn):
        return Reply()

    state = turn.state
    if not state or state.current_step == "completed" or is_stale(state):
        return await start_welcome(turn.db, turn.phone_number)

    update_state(state, updated_at=datetime.now(timezone.utc))

    handler = STEP_HANDLERS.get(state.current_step)
    if handler is None:
        return await start_welcome(turn.db, turn.phone_number)
    return await handler(turn)


async def send_reply(phone_number: str, reply: Reply) -> None:
    for message in reply.messages:
        if isinstance(message, Text):
            await send_whatsapp_message(phone_number, message.text)
        elif isinstance(message, Buttons):
            await send_whatsapp_interactive_buttons(phone_number, message.body, message.buttons)
        elif isinstance(message, ListMessage):
            await send_whatsapp_interactive_list(phone_number, message.body, message.button_label, message.rows,
                                                 section_title=message.section_title)


async def _touch(db, state_key: str) -> None:
    """An unanswered or invalid message is still activity: keep the session alive."""
    await db.execute(update(ConversationState).where(ConversationState.phone_number == state_key)
                     .values(updated_at=datetime.now(timezone.utc)))
    await db.commit()


async def process_whatsapp_payload_background(payload: dict):
    phone_number, message_text, message_id = parse_whatsapp_payload(payload)
    phone_number = normalize_phone(phone_number)
    if not phone_number or message_text is None:
        return

    async with AsyncSessionLocal() as db:
        if message_id:
            # Committed on its own, before any work: a crash after this loses the message rather
            # than handling it twice.
            if not await claim_message(db, message_id):
                await db.rollback()
                logger.info(f"Skipped repeat WhatsApp message from {mask_phone(phone_number)}")
                return {"status": "duplicate"}
        # The 24-hour window opens again with every message (app/services/whatsapp_window.py)
        await record_inbound(db, phone_number, datetime.now(timezone.utc))
        await db.commit()
        try:
            state = await load_state(db, phone_number)
            state_key = state.phone_number if state is not None else None
            turn = Turn(db, phone_number, message_text, message_text.strip().lower(), state)
            reply = await route(turn)
            if reply.commit:
                await db.commit()
                for callback in reply.after_commit:
                    callback()
            else:
                await db.rollback()
                if state_key is not None:
                    await _touch(db, state_key)
            await send_reply(phone_number, reply)
            return reply.result()
        except Exception as err:
            logger.error(f"Error handling WhatsApp webhook for {mask_phone(phone_number)}: {err}", exc_info=True)
            try:
                await db.rollback()
            except Exception:
                pass
            try:
                await send_whatsapp_interactive_buttons(phone_number, messages.UNEXPECTED_ERROR, [messages.MENU_BUTTON])
            except Exception as inner_err:
                logger.error(f"Failed to send error fallback to {mask_phone(phone_number)}: {inner_err}")
