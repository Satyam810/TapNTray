"""Step awaiting_area: pick an area, then list its sub-areas."""
from app.bot import messages
from app.bot.catalog import list_areas, list_sub_areas
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.parsing import parse_item_selection
from app.bot.pickers import paging, pick_list, set_page


def area_list(areas, page: int = 0, body: str = messages.AREA_BODY, commit: bool = False) -> Reply:
    return pick_list(body, messages.AREA_BUTTON, messages.AREA_SECTION, [a.name for a in areas], page,
                     commit=commit)


async def handle(turn: Turn) -> Reply:
    areas = await list_areas(turn.db)
    if (page := paging(turn, len(areas))) is not None:
        return area_list(areas, page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(areas):
        return unknown()

    selected_area = areas[selection[0] - 1]
    update_state(turn.state, selected_area_id=selected_area.id)

    sub_areas = await list_sub_areas(turn.db, selected_area.id)
    if not sub_areas:
        return area_list(areas, body=messages.area_has_no_sub_areas(selected_area.name))

    update_state(turn.state, current_step="awaiting_sub_area")
    set_page(turn.state, 0)
    return pick_list(messages.sub_area_list(selected_area.name), messages.SUB_AREA_BUTTON, messages.SUB_AREA_SECTION,
                     [s.name for s in sub_areas], commit=True)
