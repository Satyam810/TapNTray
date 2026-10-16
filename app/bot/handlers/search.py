"""
Search. [Search] on the main menu asks for words (step awaiting_search); typed words on the main
menu, or inside a shop's categories or items, search straight away. Results come as one list
(10 at most): shops (campus-wide only) and items with their shop and price. Tapping a shop opens
its categories; tapping an item picks it as if from the shop's menu (sizes, toppings, cart).
Typing again while results are shown searches again, in the same shop when it was a shop search.
"""
import copy
import uuid
from datetime import datetime, timezone

from app.bot import messages
from app.bot.catalog import get_grouped_distinct_items, list_categories, list_menu_items
from app.bot.context import Reply, Turn, buttons, list_message, text, unknown, update_state, with_menu
from app.bot.handlers import menu
from app.bot.handlers.shop import category_list, enter_shop, open_shop, shop_unavailable
from app.bot.search import clean_query, search
from app.bot.smalltalk import is_search_words
from app.menu.stock import is_available
from app.models import MenuItem, Shop
from app.bot.state import start_browse
from app.slots.availability import open_shop_ids

NO_RESULTS_BUTTONS = [messages.BROWSE_BUTTON, messages.MENU_BUTTON]


def looks_like_query(message_text: str) -> bool:
    """Words to search (a word of 3+ letters, not small talk); never a button or row id."""
    words = clean_query(message_text)
    if "_" in words and " " not in words:   # ids have an underscore and no space
        return False
    return is_search_words(words)


def prompt(turn: Turn) -> Reply:
    _set_scope(turn, None)
    return text(messages.SEARCH_PROMPT, commit=True)


def _set_scope(turn: Turn, shop_id) -> None:
    cart = copy.deepcopy(turn.state.cart_json or {})
    cart["search_shop_id"] = str(shop_id) if shop_id else None
    update_state(turn.state, current_step="awaiting_search", cart_json=cart)


async def run(turn: Turn, query: str, shop_id=None) -> Reply:
    db = turn.db
    query = clean_query(query)
    if not is_search_words(query):
        return text(messages.QUERY_TOO_SHORT)
    results = await search(db, query, shop_id=shop_id)
    shop = await db.get(Shop, shop_id) if shop_id else None

    if not results:
        if shop is not None:   # stay in the shop
            update_state(turn.state, current_step="awaiting_category")
            return category_list(shop.name, await list_categories(db, shop.id),
                                 body=messages.no_search_results_in_shop(query, shop.name), commit=True)
        _set_scope(turn, None)
        return buttons(messages.no_search_results(query), NO_RESULTS_BUTTONS, commit=True)

    shown = results.shops + [hit.shop for hit in results.items]
    open_ids = await open_shop_ids(db, list({s.id: s for s in shown}.values()), datetime.now(timezone.utc))
    # Items from open shops first; shops keep their place at the top
    items = sorted(results.items, key=lambda hit: hit.shop.id not in open_ids)
    rows = [messages.search_shop_row(s, s.id in open_ids) for s in results.shops]
    rows += [messages.search_item_row(hit, hit.shop.id in open_ids, with_shop=shop is None) for hit in items]
    _set_scope(turn, shop_id)
    return list_message(messages.search_results(query, shop.name if shop else None), messages.SEARCH_LIST_BUTTON,
                        rows, commit=True, section_title=messages.SEARCH_SECTION)


def _result_id(reply_id: str, prefix: str) -> uuid.UUID | None:
    if not reply_id.startswith(prefix):
        return None
    try:
        return uuid.UUID(reply_id[len(prefix):])
    except ValueError:
        return None


async def _pick_shop(turn: Turn, shop_id: uuid.UUID) -> Reply:
    shop = await turn.db.get(Shop, shop_id)
    if shop is None or not shop.is_active:
        return unknown()
    if (why := await shop_unavailable(turn.db, shop)) is not None:
        return with_menu(why)
    return await open_shop(turn, shop)


async def _pick_item(turn: Turn, item_id: uuid.UUID) -> Reply:
    db, state = turn.db, turn.state
    item = await db.get(MenuItem, item_id)
    if item is None or not is_available(item) or item.category_id is None:
        return with_menu(messages.ITEM_SOLD_OUT)
    shop = await db.get(Shop, item.shop_id)
    if (why := await shop_unavailable(db, shop)) is not None:
        return with_menu(why)
    entry = next((e for e in get_grouped_distinct_items(await list_menu_items(db, item.category_id))
                  if e["name"] == (item.name or "Item").strip()), None)
    if entry is None:
        return with_menu(messages.ITEM_SOLD_OUT)

    await enter_shop(turn, shop)   # a cart from another shop is emptied (one shop per order)
    cart = copy.deepcopy(state.cart_json)
    cart.pop("search_shop_id", None)
    update_state(state, selected_category_id=item.category_id, current_step="awaiting_menu_selection", cart_json=cart)
    return await menu.pick_entry(turn, cart, entry, 1)


async def handle(turn: Turn) -> Reply:
    reply_id = turn.message_text.strip()
    if (shop_id := _result_id(reply_id, messages.SHOP_RESULT_PREFIX)) is not None:
        return await _pick_shop(turn, shop_id)
    if (item_id := _result_id(reply_id, messages.ITEM_RESULT_PREFIX)) is not None:
        return await _pick_item(turn, item_id)
    if turn.clean_text == messages.BROWSE_ID:
        return await start_browse(turn.db, turn.phone_number, turn.state)
    if any(ch.isalpha() for ch in reply_id) and (looks_like_query(reply_id) or "_" not in reply_id):
        scope = (turn.state.cart_json or {}).get("search_shop_id")
        return await run(turn, turn.message_text, shop_id=uuid.UUID(scope) if scope else None)
    return unknown()
