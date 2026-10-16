"""Step awaiting_area: pick an area, then list its shops (there is no block step)."""
from app.bot import messages
from app.bot.catalog import list_areas
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers.shop import area_shops, shop_list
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
    shops, open_ids = await area_shops(turn.db, selected_area.id)
    if not shops:
        return area_list(areas, body=messages.area_has_no_shops(selected_area.name))

    update_state(turn.state, selected_area_id=selected_area.id, current_step="awaiting_shop")
    set_page(turn.state, 0)
    return shop_list(selected_area.name, shops, open_ids, commit=True)
