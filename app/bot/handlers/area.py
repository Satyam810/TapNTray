"""Step awaiting_area: pick an area, then list its sub-areas."""
from app.bot import messages
from app.bot.catalog import list_areas, list_sub_areas
from app.bot.context import Reply, Turn, text, update_state
from app.bot.parsing import parse_item_selection


async def handle(turn: Turn) -> Reply:
    areas = await list_areas(turn.db)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(areas):
        return text(messages.invalid_area(areas))

    selected_area = areas[selection[0] - 1]
    update_state(turn.state, selected_area_id=selected_area.id)

    sub_areas = await list_sub_areas(turn.db, selected_area.id)
    if not sub_areas:
        return text(messages.area_has_no_sub_areas(selected_area.name, areas))

    update_state(turn.state, current_step="awaiting_sub_area")
    return text(messages.sub_area_list(selected_area.name, sub_areas), commit=True)
