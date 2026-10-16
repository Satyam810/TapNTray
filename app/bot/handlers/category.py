"""Step awaiting_category: pick a category, then show page 1 of its menu."""
import copy

from app.bot import messages
from app.bot.catalog import get_grouped_distinct_items, list_categories, list_menu_items
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers import cart_edit, checkout, search
from app.bot.handlers.menu import menu_list, total_pages_for
from app.bot.handlers.shop import category_list
from app.bot.parsing import parse_item_selection
from app.bot.pickers import current_page, paging
from app.models import Shop


async def handle(turn: Turn) -> Reply:
    state = turn.state
    categories = await list_categories(turn.db, state.selected_shop_id)
    shop = await turn.db.get(Shop, state.selected_shop_id)
    if turn.clean_text == messages.EDIT_CART_ID:
        return await cart_edit.cart_edit_list(turn)
    if turn.clean_text == messages.CHECKOUT_ID:
        return await checkout.handle_done(turn, copy.deepcopy(state.cart_json or {}))
    if (page := paging(turn, len(categories))) is not None:
        return category_list(shop.name, categories, page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection and search.looks_like_query(turn.message_text):
        return await search.run(turn, turn.message_text, shop_id=state.selected_shop_id)
    if not selection or selection[0] > len(categories):
        return unknown()

    selected_cat = categories[selection[0] - 1]
    update_state(state, selected_category_id=selected_cat.id)

    items = await list_menu_items(turn.db, selected_cat.id)
    if not items:
        return category_list(shop.name, categories, current_page(turn),
                             body=messages.category_has_no_items(selected_cat.name))

    grouped_items = get_grouped_distinct_items(items)
    cart = copy.deepcopy(state.cart_json or {})
    cart["menu_page"] = 1
    update_state(state, cart_json=cart, current_step="awaiting_menu_selection")
    return await menu_list(turn.db, grouped_items, selected_cat.name, 1, total_pages_for(grouped_items), cart,
                           commit=True)
