"""
Step awaiting_area: pick an area, then list its shops (there is no block step). Only areas with
shops to list are offered; with just one, Browse skips this step (state.start_browse).
"""
from app.bot import messages
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.handlers.shop import browsable_areas, shop_list
from app.bot.parsing import parse_item_selection
from app.bot.pickers import paging, pick_list, set_page


def area_list(areas, page: int = 0, commit: bool = False) -> Reply:
    return pick_list(messages.AREA_BODY, messages.AREA_BUTTON, messages.AREA_SECTION, [a.name for a, _, _ in areas],
                     page, commit=commit)


async def handle(turn: Turn) -> Reply:
    areas = await browsable_areas(turn.db)
    if (page := paging(turn, len(areas))) is not None:
        return area_list(areas, page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(areas):
        return unknown()

    selected_area, shops, open_ids = areas[selection[0] - 1]
    update_state(turn.state, selected_area_id=selected_area.id, current_step="awaiting_shop")
    set_page(turn.state, 0)
    return shop_list(selected_area.name, shops, open_ids, commit=True)
