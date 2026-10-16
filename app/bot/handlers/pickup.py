"""Step awaiting_pickup_choice: ⚡ ASAP, ⏰ Pick a time, Edit cart, or a typed time."""
from app.bot import messages
from app.bot.catalog import list_categories
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers.shop import category_list
from app.bot.ordering import (
    SLOT_ID, id_time, parse_pickup_time, pickup_prompt, place_asap, place_slot_id, slot_list, typed_time,
)
from app.models import Shop


async def edit_cart(turn: Turn) -> Reply:
    """Back to the shop's categories; the cart is kept."""
    state = turn.state
    shop = await turn.db.get(Shop, state.selected_shop_id)
    categories = await list_categories(turn.db, state.selected_shop_id)
    update_state(state, current_step="awaiting_category")
    return category_list(shop.name, categories, commit=True)


async def handle(turn: Turn) -> Reply:
    reply_id = turn.message_text.strip()
    if reply_id == messages.ASAP_ID:
        return await place_asap(turn)
    if reply_id == messages.CHOOSE_ID:
        return await slot_list(turn)
    if reply_id == messages.EDIT_CART_ID:
        return await edit_cart(turn)
    if (start := id_time(SLOT_ID, reply_id)) is not None:
        return await place_slot_id(turn, start)
    if turn.clean_text == messages.CHECKOUT_ID:
        return await pickup_prompt(turn)
    if (wanted := parse_pickup_time(turn.message_text)) is not None:
        return await typed_time(turn, wanted)
    return unknown()
