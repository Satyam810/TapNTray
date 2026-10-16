"""Step awaiting_search (filled in by the search task)."""
from app.bot.context import Reply, Turn, unknown


def prompt(turn: Turn) -> Reply:
    return unknown()


def looks_like_query(message_text: str) -> bool:
    return False


async def run(turn: Turn, query: str) -> Reply:
    return unknown()


async def handle(turn: Turn) -> Reply:
    return unknown()
