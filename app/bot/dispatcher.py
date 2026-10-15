"""
Entry point for one incoming WhatsApp message.

Order of checks for every message:
  1. greeting ("hi", "menu", ...)          -> restart at the ordering-mode question
  2. cancel keyword                        -> cancel the latest active order
  3. no state, or a finished conversation  -> restart
  4. state older than the staleness window -> restart
  5. otherwise the handler for state.current_step

One session per message. The handler returns a Reply; this module commits or rolls back,
then sends. Any exception rolls back and sends a generic apology.
"""
import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

from app.bot import messages
from app.bot.context import Buttons, ListMessage, Reply, Text, Turn, update_state
from app.bot.handlers import area, cancel, category, menu, mode, shop, slot, sub_area, topping, variant
from app.bot.parsing import CANCEL_COMMANDS, GREETINGS, parse_whatsapp_payload
from app.bot.state import is_stale, load_state, start_welcome
from app.core.database import AsyncSessionLocal
from app.core.logging_utils import mask_phone
from app.services.whatsapp import (
    send_whatsapp_interactive_buttons,
    send_whatsapp_interactive_list,
    send_whatsapp_message,
)

logger = logging.getLogger("app.bot.dispatcher")

Handler = Callable[[Turn], Awaitable[Reply]]

STEP_HANDLERS: dict[str, Handler] = {
    "awaiting_mode": mode.handle,
    "awaiting_area": area.handle,
    "awaiting_sub_area": sub_area.handle,
    "awaiting_shop": shop.handle,
    "awaiting_category": category.handle,
    "awaiting_menu_selection": menu.handle,
    "awaiting_variant_selection": variant.handle,
    "awaiting_topping_selection": topping.handle,
    "awaiting_slot_selection": slot.handle,
}


async def route(turn: Turn) -> Reply:
    if turn.clean_text in GREETINGS:
        return await start_welcome(turn.db, turn.phone_number)

    if turn.clean_text in CANCEL_COMMANDS:
        return await cancel.handle(turn)

    state = turn.state
    if not state or state.current_step == "completed" or is_stale(state):
        return await start_welcome(turn.db, turn.phone_number)

    update_state(state, updated_at=datetime.now(timezone.utc))

    handler = STEP_HANDLERS.get(state.current_step)
    if handler is None:
        return Reply()
    return await handler(turn)


async def send_reply(phone_number: str, reply: Reply) -> None:
    for message in reply.messages:
        if isinstance(message, Text):
            await send_whatsapp_message(phone_number, message.text)
        elif isinstance(message, Buttons):
            await send_whatsapp_interactive_buttons(phone_number, message.body, message.buttons)
        elif isinstance(message, ListMessage):
            await send_whatsapp_interactive_list(phone_number, message.body, message.button_label, message.rows)


async def process_whatsapp_payload_background(payload: dict):
    phone_number, message_text, _ = parse_whatsapp_payload(payload)
    if not phone_number or message_text is None:
        return

    async with AsyncSessionLocal() as db:
        try:
            state = await load_state(db, phone_number)
            turn = Turn(db, phone_number, message_text, message_text.strip().lower(), state)
            reply = await route(turn)
            if reply.commit:
                await db.commit()
                for callback in reply.after_commit:
                    callback()
            else:
                await db.rollback()
            await send_reply(phone_number, reply)
            return reply.result()
        except Exception as err:
            logger.error(f"Error handling WhatsApp webhook for {mask_phone(phone_number)}: {err}", exc_info=True)
            try:
                await db.rollback()
            except Exception:
                pass
            try:
                await send_whatsapp_message(phone_number, messages.UNEXPECTED_ERROR)
            except Exception as inner_err:
                logger.error(f"Failed to send error fallback to {mask_phone(phone_number)}: {inner_err}")
