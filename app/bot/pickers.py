"""
Numbered pick lists (areas, blocks, shops, categories) sent as WhatsApp lists, 8 rows a page.

Row ids are the 1-based position, so a tapped row and a typed number read the same. The page
being shown is kept in cart_json["pick_page"]; "next"/"prev" move it.
"""
import copy

from app.bot import messages
from app.bot.context import Reply, Turn, list_message, update_state

NEXT_WORDS = (messages.NEXT_ID, "n", "more")
PREV_WORDS = (messages.PREV_ID, "p", "previous")


def current_page(turn: Turn) -> int:
    return int(((turn.state.cart_json if turn.state else None) or {}).get("pick_page", 0))


def set_page(state, page: int) -> None:
    cart = copy.deepcopy(state.cart_json or {})
    cart["pick_page"] = page
    update_state(state, cart_json=cart)


def paging(turn: Turn, count: int) -> int | None:
    """The new page when the student asked for the next/previous page, else None."""
    if turn.clean_text in NEXT_WORDS:
        page = min(current_page(turn) + 1, messages.pick_pages(count) - 1)
    elif turn.clean_text in PREV_WORDS:
        page = max(current_page(turn) - 1, 0)
    else:
        return None
    set_page(turn.state, page)
    return page


def pick_list(body: str, button: str, section: str, names: list[str], page: int = 0,
              descriptions: list[str] | None = None, commit: bool = False) -> Reply:
    return list_message(body, button, messages.picker_rows(names, page, descriptions), commit=commit,
                        section_title=section)
