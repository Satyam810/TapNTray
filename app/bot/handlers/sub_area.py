"""Step awaiting_sub_area: pick a block, then list its shops."""
from app.bot import messages
from app.bot.catalog import list_shops, list_sub_areas
from app.bot.context import Reply, Turn, unknown, update_state
from app.bot.parsing import parse_item_selection
from app.bot.pickers import paging, pick_list, set_page
from app.models import Area


def shop_list(sub_area_name: str, shops, page: int = 0, body: str | None = None, commit: bool = False) -> Reply:
    return pick_list(body or messages.shop_list(sub_area_name), messages.SHOP_BUTTON, messages.SHOP_SECTION,
                     [s.name for s in shops], page, messages.shop_descriptions(shops), commit=commit)


async def handle(turn: Turn) -> Reply:
    sub_areas = await list_sub_areas(turn.db, turn.state.selected_area_id)
    if (page := paging(turn, len(sub_areas))) is not None:
        area = await turn.db.get(Area, turn.state.selected_area_id)
        return pick_list(messages.sub_area_list(area.name), messages.SUB_AREA_BUTTON, messages.SUB_AREA_SECTION,
                         [s.name for s in sub_areas], page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(sub_areas):
        return unknown()

    selected_sub = sub_areas[selection[0] - 1]
    update_state(turn.state, selected_sub_area_id=selected_sub.id)

    shops = await list_shops(turn.db, selected_sub.id)
    if not shops:
        return pick_list(messages.sub_area_has_no_shops(selected_sub.name), messages.SUB_AREA_BUTTON,
                         messages.SUB_AREA_SECTION, [s.name for s in sub_areas], commit=False)

    update_state(turn.state, current_step="awaiting_shop")
    set_page(turn.state, 0)
    return shop_list(selected_sub.name, shops, commit=True)
