"""Step awaiting_shop: pick a shop that is open for online orders and has pickup times left today."""
import copy
from datetime import datetime, timezone

from app.bot import messages
from app.bot.catalog import list_categories, list_shops
from app.bot.context import Reply, Turn, text, update_state
from app.bot.parsing import parse_item_selection
from app.slots.availability import booking_opens_at, shop_has_slots_today
from app.slots.engine import ist_now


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
        return text(messages.shop_closed(selected_shop.name, shops))

    now = datetime.now(timezone.utc)
    if not await shop_has_slots_today(turn.db, selected_shop, now):
        if ist_now(now).time() < booking_opens_at():
            return text(messages.booking_not_open(messages.time_label(booking_opens_at())))
        return text(messages.shop_no_times_left(selected_shop.name, shops))

    categories = await list_categories(turn.db, selected_shop.id)
    if not categories:
        return text(messages.shop_has_no_categories(selected_shop.name))

    cart = copy.deepcopy(state.cart_json or {})
    cart["items"] = cart.get("items", {})
    cart["menu_page"] = 1
    update_state(state, current_step="awaiting_category", cart_json=cart)
    return text(messages.category_list(selected_shop.name, categories), commit=True)
