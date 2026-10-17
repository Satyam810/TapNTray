"""
Step awaiting_shop: the shops of the chosen area, open ones first, closed ones at the bottom
(a shop without opening hours is closed). Shops with nothing to sell are left out. 9 shops a
page plus "More shops"; row ids are positions in the whole list, so typing a number works too.
"""
import copy
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.admin.platform import ordering_paused
from app.bot import messages
from app.bot.catalog import list_area_shops, list_areas, list_categories
from app.bot.context import Reply, Turn, list_message, unknown, update_state
from app.bot.parsing import parse_item_selection
from app.bot.pickers import NEXT_WORDS, current_page, pick_list, set_page
from app.models import Area, Shop, SubArea
from app.slots.availability import booking_opens_at, load_shop_day, open_shop_ids, shop_has_slots_today
from app.slots.engine import ist_now


def category_list(shop_name: str, categories, page: int = 0, body: str | None = None,
                  commit: bool = False) -> Reply:
    return pick_list(body or messages.category_list(shop_name), messages.CATEGORY_BUTTON, messages.CATEGORY_SECTION,
                     [c.name for c in categories], page, commit=commit)


async def area_shops(db, area_id: uuid.UUID) -> tuple[list[Shop], set[uuid.UUID]]:
    shops = await list_area_shops(db, area_id)
    open_ids = await open_shop_ids(db, shops, datetime.now(timezone.utc))
    return sorted(shops, key=lambda s: s.id not in open_ids), open_ids   # stable: by name within each group


async def browsable_areas(db) -> list[tuple[Area, list[Shop], set[uuid.UUID]]]:
    """Active areas that have shops to list, by name, with those shops (sorted) and which are open."""
    found = []
    for area in await list_areas(db):
        shops, open_ids = await area_shops(db, area.id)
        if shops:
            found.append((area, shops, open_ids))
    return found


def shop_list(area_name: str, shops, open_ids, page: int = 0, body: str | None = None,
              commit: bool = False) -> Reply:
    return list_message(body or messages.shop_list(area_name), messages.SHOP_BUTTON,
                        messages.shop_rows(shops, open_ids, page), commit=commit, section_title=messages.SHOP_SECTION)


async def shop_unavailable(db, shop: Shop) -> str | None:
    """Why the student can't order from this shop right now, or None."""
    if await ordering_paused(db):
        return messages.ORDERING_PAUSED
    if not shop.is_accepting_orders:
        return messages.shop_closed(shop.name)
    now = datetime.now(timezone.utc)
    if not await shop_has_slots_today(db, shop, now):
        if not (await load_shop_day(db, shop, ist_now(now).date())).slots:   # no opening hours today
            return messages.shop_closed(shop.name)
        if ist_now(now).time() < booking_opens_at():
            return messages.shop_closed(shop.name, messages.time_label(booking_opens_at()))
        return messages.shop_no_times_left(shop.name)
    if not await list_categories(db, shop.id):
        return messages.shop_has_no_categories(shop.name)
    return None


async def enter_shop(turn: Turn, shop: Shop) -> None:
    """Points the conversation at the shop. A cart from another shop is emptied (one shop per order)."""
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    if cart.get("shop_id") != str(shop.id):
        cart["items"] = {}
    cart["shop_id"] = str(shop.id)
    cart.setdefault("items", {})
    cart["menu_page"] = 1
    cart["pick_page"] = 0
    area_id = await turn.db.scalar(select(SubArea.area_id).where(SubArea.id == shop.sub_area_id))
    update_state(state, selected_shop_id=shop.id, selected_area_id=area_id or state.selected_area_id,
                 selected_category_id=None, cart_json=cart)


async def open_shop(turn: Turn, shop: Shop, body: str | None = None) -> Reply:
    """The shop's categories (the caller has checked shop_unavailable)."""
    await enter_shop(turn, shop)
    update_state(turn.state, current_step="awaiting_category")
    return category_list(shop.name, await list_categories(turn.db, shop.id), body=body, commit=True)


async def handle(turn: Turn) -> Reply:
    state = turn.state
    area = await turn.db.get(Area, state.selected_area_id)
    shops, open_ids = await area_shops(turn.db, state.selected_area_id)
    if turn.clean_text in NEXT_WORDS:
        page = min(current_page(turn) + 1, messages.shop_pages(len(shops)) - 1)
        set_page(state, page)
        return shop_list(area.name, shops, open_ids, page, commit=True)
    selection = parse_item_selection(turn.message_text)
    if not selection or selection[0] > len(shops):
        return unknown()

    selected_shop = shops[selection[0] - 1]
    if (why := await shop_unavailable(turn.db, selected_shop)) is not None:
        return shop_list(area.name, shops, open_ids, current_page(turn), body=why)
    return await open_shop(turn, selected_shop)
