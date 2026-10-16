"""'done' at the menu: ask for the pickup time (⚡ ASAP / ⏰ Choose a time). See app/bot/ordering.py."""
from app.bot import messages
from app.bot.context import Reply, Turn, text
from app.bot.ordering import pickup_prompt


async def handle_done(turn: Turn, cart: dict) -> Reply:
    if not cart.get("items"):
        return text(messages.EMPTY_CART)
    return await pickup_prompt(turn)
