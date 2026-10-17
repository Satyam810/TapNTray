"""Step awaiting_main_menu: [Browse] [Search] [Reorder]. Typed words search the whole campus."""
from app.bot import messages
from app.bot.context import Reply, Turn, unknown
from app.bot.handlers import reorder, search
from app.bot.state import start_browse


async def handle(turn: Turn) -> Reply:
    if turn.clean_text == messages.BROWSE_ID:
        return await start_browse(turn.db, turn.phone_number, turn.state)
    if turn.clean_text == messages.SEARCH_ID:
        return search.prompt(turn)
    if turn.clean_text == messages.REORDER_ID:
        return await reorder.order_list(turn)
    if search.looks_like_query(turn.message_text):
        return await search.run(turn, turn.message_text)
    return unknown()
