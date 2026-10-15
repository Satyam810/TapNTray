"""Step awaiting_category: pick a category, then show page 1 of its menu."""
import copy

from app.bot import messages
from app.bot.catalog import get_grouped_distinct_items, list_categories, list_menu_items
from app.bot.context import Reply, Turn, text, update_state
from app.bot.handlers.menu import total_pages_for
from app.bot.parsing import parse_item_selection


async def handle(turn: Turn) -> Reply:
    state = turn.state
    categories = await list_categories(turn.db, state.selected_shop_id)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(categories):
        return text(messages.invalid_category(categories))

    selected_cat = categories[selection[0] - 1]
    update_state(state, selected_category_id=selected_cat.id)

    items = await list_menu_items(turn.db, selected_cat.id)
    if not items:
        return text(messages.category_has_no_items(selected_cat.name, categories))

    grouped_items = get_grouped_distinct_items(items)
    cart = copy.deepcopy(state.cart_json or {})
    cart["menu_page"] = 1
    update_state(state, cart_json=cart, current_step="awaiting_menu_selection")
    return text(messages.menu_page(grouped_items, selected_cat.name, 1, total_pages_for(grouped_items)), commit=True)
