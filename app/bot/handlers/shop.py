"""Step awaiting_shop: pick a shop that is open for online orders and has pickup times left today."""
import copy
from datetime import datetime, timezone

from app.bot import messages
from app.bot.catalog import list_categories, list_shops
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers.sub_area import shop_list
from app.bot.parsing import parse_item_selection
from app.bot.pickers import current_page, paging, pick_list
from app.models import SubArea
from app.slots.availability import booking_opens_at, shop_has_slots_today
from app.slots.engine import ist_now


def category_list(shop_name: str, categories, page: int = 0, body: str | None = None,
                  commit: bool = False) -> Reply:
    return pick_list(body or messages.category_list(shop_name), messages.CATEGORY_BUTTON, messages.CATEGORY_SECTION,
                     [c.name for c in categories], page, commit=commit)


async def handle(turn: Turn) -> Reply:
    state = turn.state
    shops = await list_shops(turn.db, state.selected_sub_area_id)
    sub_area = await turn.db.get(SubArea, state.selected_sub_area_id)
    if (page := paging(turn, len(shops))) is not None:
        return shop_list(sub_area.name, shops, page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(shops):
        return unknown()

    selected_shop = shops[selection[0] - 1]
    cart = copy.deepcopy(state.cart_json or {})
    cart["shop_id"] = str(selected_shop.id)
    update_state(state, selected_shop_id=selected_shop.id, cart_json=cart)
    page = current_page(turn)

    if not selected_shop.is_accepting_orders:
        return shop_list(sub_area.name, shops, page, body=messages.shop_closed(selected_shop.name))

    now = datetime.now(timezone.utc)
    if not await shop_has_slots_today(turn.db, selected_shop, now):
        if ist_now(now).time() < booking_opens_at():
            body = messages.shop_closed(selected_shop.name, messages.time_label(booking_opens_at()))
        else:
            body = messages.shop_no_times_left(selected_shop.name)
        return shop_list(sub_area.name, shops, page, body=body)

    categories = await list_categories(turn.db, selected_shop.id)
    if not categories:
        return shop_list(sub_area.name, shops, page, body=messages.shop_has_no_categories(selected_shop.name))

    cart = copy.deepcopy(state.cart_json or {})
    cart["items"] = cart.get("items", {})
    cart["menu_page"] = 1
    cart["pick_page"] = 0
    update_state(state, current_step="awaiting_category", cart_json=cart)
    return category_list(selected_shop.name, categories, commit=True)
