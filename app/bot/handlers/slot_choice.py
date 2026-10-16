"""Step awaiting_slot_choice: a tapped time, list paging, a typed time, or "Other shops"."""
from app.bot import messages
from app.bot.catalog import list_shops
from app.bot.context import Reply, Text, Turn, text, update_state
from app.bot.ordering import (
    SLOT_ID, SLOTS_AFTER_ID, SLOTS_BEFORE_ID, id_time, parse_pickup_time, pickup_prompt, place_asap,
    place_slot_id, slot_list, typed_time,
)
from app.models import SubArea


async def other_shops(turn: Turn) -> Reply:
    """Back to the shop list of the same block; the cart belonged to the old shop, so it is emptied."""
    state = turn.state
    sub_area = await turn.db.get(SubArea, state.selected_sub_area_id)
    shops = await list_shops(turn.db, state.selected_sub_area_id)
    update_state(state, current_step="awaiting_shop", selected_shop_id=None, selected_category_id=None,
                 cart_json={"items": {}, "menu_page": 1})
    return text(messages.shop_list(sub_area.name, shops), commit=True)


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
    if turn.clean_text == "done":
        return await pickup_prompt(turn)
    if (wanted := parse_pickup_time(turn.message_text)) is not None:
        return await typed_time(turn, wanted)
    reply = await slot_list(turn)
    reply.messages.insert(0, Text(messages.SLOT_CHOICE_INVALID))
    return reply
