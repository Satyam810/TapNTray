"""Step awaiting_sub_area: pick a block, then list its shops."""
from app.bot import messages
from app.bot.catalog import list_shops, list_sub_areas
from app.bot.context import Reply, Turn, text, update_state
from app.bot.parsing import parse_item_selection


async def handle(turn: Turn) -> Reply:
    sub_areas = await list_sub_areas(turn.db, turn.state.selected_area_id)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(sub_areas):
        return text(messages.invalid_sub_area(sub_areas))

    selected_sub = sub_areas[selection[0] - 1]
    update_state(turn.state, selected_sub_area_id=selected_sub.id)

    shops = await list_shops(turn.db, selected_sub.id)
    if not shops:
        return text(messages.sub_area_has_no_shops(selected_sub.name, sub_areas))

    update_state(turn.state, current_step="awaiting_shop")
    return text(messages.shop_list(selected_sub.name, shops), commit=True)
