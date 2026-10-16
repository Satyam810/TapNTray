"""Steps awaiting_cart_edit / awaiting_cart_line (filled in by the cart task)."""
from app.bot.context import Reply, Turn, unknown


async def handle(turn: Turn) -> Reply:
    return unknown()


async def handle_line(turn: Turn) -> Reply:
    return unknown()
