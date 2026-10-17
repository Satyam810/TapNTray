"""Step awaiting_slot_choice: a tapped time, list paging, a typed time, or "Other shops"."""
from app.bot import messages
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers.shop import area_shops, shop_list
from app.bot.ordering import (
    SLOT_ID, SLOTS_AFTER_ID, SLOTS_BEFORE_ID, id_time, parse_pickup_time, pickup_prompt, place_asap,
    place_slot_id, slot_list, typed_time,
)
from app.bot.state import start_browse
from app.models import Area


async def other_shops(turn: Turn) -> Reply:
    """Back to the shop list of the same area; the cart belonged to the old shop, so it is emptied."""
    state = turn.state
    area = await turn.db.get(Area, state.selected_area_id) if state.selected_area_id else None
    update_state(state, selected_shop_id=None, selected_category_id=None, cart_json={"items": {}, "menu_page": 1})
    if area is None:
        return await start_browse(turn.db, turn.phone_number, state)
    shops, open_ids = await area_shops(turn.db, area.id)
    update_state(state, current_step="awaiting_shop")
    return shop_list(area.name, shops, open_ids, commit=True)


async def handle(turn: Turn) -> Reply:
    reply_id = turn.message_text.strip()
    if (start := id_time(SLOT_ID, reply_id)) is not None:
        return await place_slot_id(turn, start)
    if (after := id_time(SLOTS_AFTER_ID, reply_id)) is not None:
        return await slot_list(turn, after=after)
    if (before := id_time(SLOTS_BEFORE_ID, reply_id)) is not None:
        return await slot_list(turn, before=before)
    if reply_id == messages.CHOOSE_ID:
        return await slot_list(turn)
    if reply_id == messages.ASAP_ID:
        return await place_asap(turn)
    if reply_id == messages.OTHER_SHOPS_ID:
        return await other_shops(turn)
    if turn.clean_text == messages.CHECKOUT_ID:
        return await pickup_prompt(turn)
    if (wanted := parse_pickup_time(turn.message_text)) is not None:
        return await typed_time(turn, wanted)
    return unknown()
