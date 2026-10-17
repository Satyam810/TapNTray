"""
Replay tests: the main menu, then Browse: area -> shop -> category, closed shops, invalid inputs.

Since the Browse/Search/Reorder redesign, "hi" (and any first message) gets the main menu
"What would you like to do?" with [Browse] [Search] [Reorder]; Reorder only once the student
has a paid order. Browse lists the areas, then the area's shops from all its blocks together
(the block step is gone): open shops first, closed ones (including shops without opening hours)
at the bottom marked "Closed", 9 a page plus "More shops". Shops with nothing to sell are not listed.
Replaced tests:
- test_hi_shows_welcome_with_the_area_list -> test_hi_shows_the_main_menu
- test_hi_with_no_active_areas_sends_notice_and_keeps_no_state -> test_browse_with_no_active_areas_says_so
- test_area_and_sub_area_selection_with_invalid_and_empty_choices -> test_two_areas_with_shops_ask_for_the_area
  (with one area that has shops, Browse goes straight to them: test_one_area_with_shops_skips_the_area_list)
- test_shop_without_categories_and_then_category_list -> test_shop_with_nothing_to_sell_is_not_listed

The pick lists are WhatsApp lists whose row ids are the 1-based position, so tapping a row and
typing its number are the same reply.
"""
from datetime import time
from decimal import Decimal

from sqlalchemy import select

from app.models import Category, MenuItem, Shop, ShopOpeningHours, SubArea
from tests.bot import campus as c
from tests.bot.harness import PHONE

MAIN_MENU = {"to": PHONE, "kind": "buttons", "text": "What would you like to do?",
             "buttons": [{"id": "browse", "title": "Browse"}, {"id": "search", "title": "Search"}]}
WELCOME = "Pick your area."
AREA_ROWS = [{"id": "1", "title": "North Campus"}, {"id": "2", "title": "South Campus"}]
SHOP_ROWS = [
    {"id": "1", "title": "Alpha Cafe", "description": "Open"},
    {"id": "2", "title": "Beta Pizza", "description": "Open"},
    {"id": "3", "title": "Closed Corner", "description": "Closed"},
    {"id": "4", "title": "Gamma Grill", "description": "Closed"},
]
UNKNOWN = {"to": PHONE, "kind": "buttons", "text": "Didn't get that. Tap an option below.",
           "buttons": [{"id": "menu", "title": "Menu"}]}


async def test_hi_shows_the_main_menu(bot, campus):
    out = await bot.say("hi")

    assert out == [MAIN_MENU]   # no Reorder: no paid orders yet
    state = await bot.state()
    assert state.current_step == "awaiting_main_menu"
    assert state.cart_json == {}
    bot.check_snapshot()


async def test_browse_with_no_active_areas_says_so(bot):
    await bot.say("Hello")
    out = await bot.tap("browse")

    assert out == [{**UNKNOWN, "text": "No areas are taking orders right now."}]
    assert (await bot.state()).current_step == "awaiting_main_menu"
    bot.check_snapshot()


async def test_any_text_or_media_without_state_starts_welcome(bot, campus):
    await bot.say("1")
    assert (await bot.state()).current_step == "awaiting_main_menu"
    # Non-text messages (images, stickers...) are treated as "hi".
    await bot.send({"type": "image", "image": {"id": "media-1"}}, "[image]")

    assert [m["text"] for m in bot.outbox] == ["What would you like to do?"] * 2
    bot.check_snapshot()


async def test_delivery_status_callbacks_send_nothing(bot, campus):
    out = await bot.send(None, "[status update]")

    assert out == []
    assert await bot.all_states() == []
    bot.check_snapshot()


async def test_one_area_with_shops_skips_the_area_list(bot, campus):
    """South Campus has no shops, so North Campus is the only choice: straight to its shops."""
    await bot.say("hi")
    out = await bot.tap("browse")

    assert out[0]["text"] == "Shops in North Campus"
    assert out[0]["rows"] == SHOP_ROWS   # Block A and Block B together
    state = await bot.state()
    assert (state.current_step, state.selected_area_id) == ("awaiting_shop", c.NORTH)
    bot.check_snapshot()


async def test_two_areas_with_shops_ask_for_the_area(bot, campus):
    south_block, shop_id, cat_id = c.uid(0xF001), c.uid(0xF002), c.uid(0xF003)
    await bot.add(SubArea(id=south_block, area_id=c.SOUTH, name="Hostel Row"))
    await bot.add(Shop(id=shop_id, sub_area_id=south_block, name="South Mess"))
    await bot.add(Category(id=cat_id, shop_id=shop_id, name="Meals", display_order=0))
    await bot.add(MenuItem(id=c.uid(0xF004), shop_id=shop_id, category_id=cat_id, name="Thali",
                           current_price=Decimal("60.00")))

    await bot.say("hi")
    await bot.tap("browse")
    assert bot.outbox[-1] == {"to": PHONE, "kind": "list", "text": WELCOME, "button": "Areas", "rows": AREA_ROWS,
                              "section": "Areas"}
    assert await bot.say("9") == [UNKNOWN]     # out of range
    assert await bot.say("abc") == [UNKNOWN]   # not a number
    await bot.say("2. South")  # leading number is enough
    assert bot.last_text() == "Shops in South Campus"
    assert bot.outbox[-1]["rows"] == [{"id": "1", "title": "South Mess", "description": "Closed"}]   # no hours
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_closed_shop_is_shown_closed_and_cannot_be_ordered_from(bot, campus):
    await bot.say("hi", "browse")
    assert await bot.say("0") == [UNKNOWN]   # zero is not a valid index
    await bot.say("3")   # Closed Corner: online orders closed

    assert bot.last_text() == "Closed Corner is closed."
    assert bot.outbox[-1]["rows"] == SHOP_ROWS
    await bot.say("4")   # Gamma Grill: no opening hours set
    assert bot.last_text() == "Gamma Grill is closed."
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_shop_with_nothing_to_sell_is_not_listed(bot, campus):
    await bot.say("hi", "browse")
    assert "Delta Empty" not in [r["title"] for r in bot.outbox[-1]["rows"]]   # no categories, no items

    await bot.say("1")
    assert bot.last_text() == "Alpha Cafe: pick a category"
    assert [r["title"] for r in bot.outbox[-1]["rows"]] == ["Beverages", "Snacks", "Empty Cat"]
    state = await bot.state()
    assert state.current_step == "awaiting_category"
    assert state.cart_json["items"] == {}
    assert state.cart_json["menu_page"] == 1
    bot.check_snapshot()


async def test_out_of_stock_only_shop_is_not_listed(bot, campus):
    async with bot.session_factory() as s:
        item = await s.get(MenuItem, c.SAMOSA)
        item.out_of_stock_manual = True
        await s.commit()
    await bot.say("hi", "browse")

    assert [r["title"] for r in bot.outbox[-1]["rows"]] == ["Alpha Cafe", "Beta Pizza", "Gamma Grill"]
    bot.check_snapshot()


async def add_open_shops(bot, n: int) -> None:
    """n more open shops in Block A, named "Shop 01".. (each with one item and 09:00-17:00 hours)."""
    for i in range(1, n + 1):
        shop_id, cat_id = c.uid(0xB000 + i), c.uid(0xC000 + i)
        await bot.add(Shop(id=shop_id, sub_area_id=c.BLOCK_A, name=f"Shop {i:02d}"))
        await bot.add(Category(id=cat_id, shop_id=shop_id, name="Food", display_order=0),
                      *[ShopOpeningHours(id=c.uid(0xD000 + i * 10 + d), shop_id=shop_id, weekday=d,
                                         opens_at=time(9), closes_at=time(17)) for d in range(7)])
        await bot.add(MenuItem(id=c.uid(0xE000 + i), shop_id=shop_id, category_id=cat_id, name="Thali",
                               current_price=Decimal("60.00")))


async def test_more_than_ten_shops_page_with_more_shops(bot, campus):
    await add_open_shops(bot, 9)   # 11 open + 2 closed = 13 shops
    await bot.say("hi", "browse")
    page1 = bot.outbox[-1]["rows"]
    assert len(page1) == 10 and page1[-1] == {"id": "next", "title": "More shops"}
    assert [r["description"] for r in page1[:9]] == ["Open"] * 9

    await bot.tap("next", kind="list")
    page2 = bot.outbox[-1]["rows"]
    assert [(r["id"], r["title"], r["description"]) for r in page2] == [
        ("10", "Shop 08", "Open"), ("11", "Shop 09", "Open"),
        ("12", "Closed Corner", "Closed"), ("13", "Gamma Grill", "Closed")]
    await bot.say("2")   # numbers are positions in the whole list: Beta Pizza
    assert bot.last_text() == "Beta Pizza: pick a category"
    bot.check_snapshot()


async def test_open_flags_match_shop_has_slots_today(bot, campus):
    """The shop list's batched check gives the same answer as the per-shop check used on selection."""
    import datetime as dt

    from app.slots.availability import open_shop_ids, shop_has_slots_today

    async with bot.session_factory() as s:
        shops = list((await s.execute(select(Shop))).scalars().all())
        for hour, minute in ((5, 30), (10, 0), (13, 50), (16, 55), (18, 0)):
            now = bot.now.replace(hour=hour, minute=minute).astimezone(dt.timezone.utc)
            expected = {sh.id for sh in shops if await shop_has_slots_today(s, sh, now)}
            assert await open_shop_ids(s, shops, now) == expected, (hour, minute)


def test_shop_pages_are_nine_plus_more_or_ten_when_they_fit():
    from app.bot import messages

    assert messages.shop_page_bounds(10, 0) == (0, 10)
    assert [messages.shop_page_bounds(11, p) for p in range(2)] == [(0, 9), (9, 11)]
    assert [messages.shop_page_bounds(25, p) for p in range(3)] == [(0, 9), (9, 18), (18, 25)]
    assert messages.shop_pages(19) == 2 and messages.shop_pages(20) == 3
    assert messages.shop_page_bounds(11, 5) == (9, 11)   # past the end: the last page


async def test_shop_with_no_pickup_times_left_today(bot, campus):
    bot.set_now(bot.now.replace(hour=16, minute=55))
    await bot.say("hi", "browse", "1")

    assert bot.last_text() == "Alpha Cafe has no pickup times left today."
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_before_online_ordering_opens(bot, campus):
    bot.set_now(bot.now.replace(hour=5, minute=30))
    await bot.say("hi", "browse", "1")

    assert bot.last_text() == "Alpha Cafe is closed. Opens 6:00 AM."
    bot.check_snapshot()


async def test_category_selection_invalid_and_empty_then_menu(bot, campus):
    await bot.say("hi", "browse", "1")
    assert await bot.say("7") == [UNKNOWN]
    await bot.say("3")
    assert bot.last_text() == "Nothing in Empty Cat right now. Pick another category."
    await bot.say("2")
    assert bot.last_text() == "Snacks · page 1/3\nTap an item. Type 1 x2 for two."
    assert (await bot.state()).current_step == "awaiting_menu_selection"
    bot.check_snapshot()


async def test_long_pick_lists_page_with_more_and_previous(bot, campus):
    """More than 8 entries: 8 rows plus "More"; "next"/"prev" move the page, numbers stay global."""
    from app.bot import messages

    names = [f"Shop {n}" for n in range(1, 12)]
    page0 = messages.picker_rows(names, 0)
    assert [r["id"] for r in page0] == [str(n) for n in range(1, 9)] + ["next"]
    page1 = messages.picker_rows(names, 1)
    assert [r["id"] for r in page1] == ["prev", "9", "10", "11"]
    long_name = "A Very Long Shop Name That Overflows"
    row = messages.picker_rows([long_name], 0, ["🟢 Open"])[0]
    assert len(row["title"]) <= 24 and row["description"] == f"{long_name} · 🟢 Open"
