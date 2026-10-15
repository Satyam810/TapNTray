"""Step awaiting_shop: pick a shop (open, and with slots when scheduling), then list its categories."""
import copy

from app.bot import messages
from app.bot.catalog import list_categories, list_shops
from app.bot.context import Reply, Turn, text, update_state
from app.bot.parsing import parse_item_selection
from app.bot.slots import is_shop_has_scheduled_availability


async def handle(turn: Turn) -> Reply:
    state = turn.state
    shops = await list_shops(turn.db, state.selected_sub_area_id)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(shops):
        return text(messages.invalid_shop(shops))

    selected_shop = shops[selection[0] - 1]
    cart = copy.deepcopy(state.cart_json or {})
    cart["shop_id"] = str(selected_shop.id)
    update_state(state, selected_shop_id=selected_shop.id, cart_json=cart)

    if not selected_shop.is_accepting_orders:
        return text(messages.shop_paused(selected_shop.name, shops))

    ordering_mode = (state.cart_json or {}).get("ordering_mode", "instant")
    if ordering_mode == "scheduled" and not await is_shop_has_scheduled_availability(turn.db, selected_shop.id):
        return text(messages.shop_has_no_slots(selected_shop.name, shops))

    categories = await list_categories(turn.db, selected_shop.id)
    if not categories:
        return text(messages.shop_has_no_categories(selected_shop.name))

    cart = copy.deepcopy(state.cart_json or {})
    cart["items"] = cart.get("items", {})
    cart["menu_page"] = 1
    update_state(state, current_step="awaiting_category", cart_json=cart)
    return text(messages.category_list(selected_shop.name, categories), commit=True)
