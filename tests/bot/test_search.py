"""
Replay tests: Search.

[Search] on the main menu asks for words; words typed on the main menu, or inside a shop's
categories or items, search at once. One list, 10 rows at most: shops first (campus-wide only),
then items with shop and price, items from open shops first. A shop row opens its categories;
an item row picks the item like the menu does (sizes, toppings, cart), then the normal checkout.

These run on SQLite, where search is ILIKE only. The typo match ("biriyani" -> Biryani) needs
pg_trgm and is tested on Postgres in tests/test_search_postgres.py.
"""
from app.bot.search import search
from app.models import MenuItem
from tests.bot import campus as c
from tests.bot.harness import PHONE

MENU_BUTTON = {"id": "menu", "title": "Menu"}
COFFEE_ROW = {"id": f"i_{c.COFFEE_SMALL}", "title": "Coffee", "description": "Alpha Cafe · 4 sizes · ₹20–₹35"}


async def test_search_then_pick_an_item_then_pay(bot, campus):
    await bot.say("hi")
    out = await bot.tap("search")
    assert out == [{"to": PHONE, "kind": "text", "text": "Type a dish or shop name, e.g. dosa."}]
    assert (await bot.state()).current_step == "awaiting_search"

    out = await bot.say("coffee")
    assert out == [{"to": PHONE, "kind": "list", "text": 'Results for "coffee"\nTap one to order.',
                    "button": "Results", "rows": [COFFEE_ROW], "section": "Results"}]

    out = await bot.tap(f"i_{c.COFFEE_SMALL}", kind="list")
    assert out[0]["text"] == "Coffee: pick a size" and len(out[0]["rows"]) == 4
    await bot.tap(f"var_{c.COFFEE_MEDIUM}", kind="list")
    assert bot.last_text() == "Added 1× Coffee (Medium) ₹25\nCart: 1 item"
    state = await bot.state()
    assert (state.selected_shop_id, state.selected_category_id) == (c.ALPHA, c.BEVERAGES)

    await bot.tap("done")
    assert bot.last_text().startswith("Alpha Cafe\n1× Coffee (Medium) ₹25\n")
    await bot.tap("when_asap")
    await bot.pay(await bot.last_order())
    assert bot.last_text().startswith("Paid ✓ Order #1 confirmed for 10:15 AM.")
    bot.check_snapshot()


async def test_words_on_the_main_menu_search_shops_and_items(bot, campus):
    await bot.say("hi")
    out = await bot.say("Grill")
    assert out[0]["rows"] == [{"id": f"s_{c.GAMMA}", "title": "Gamma Grill", "description": "Shop · Closed"}]

    out = await bot.say("biryani")   # still searching: typing again searches again
    assert out[0]["rows"] == [{"id": f"i_{c.BIRYANI}", "title": "Biryani",   # display_name
                               "description": "Chicken Biryani Full Plate · Gamma Grill · ₹140 · Closed"}]
    out = await bot.tap(f"i_{c.BIRYANI}", kind="list")
    assert out == [{"to": PHONE, "kind": "buttons", "text": "Gamma Grill is closed.", "buttons": [MENU_BUTTON]}]
    bot.check_snapshot()


async def test_a_shop_result_opens_its_categories(bot, campus):
    await bot.say("hi", "beta")
    assert bot.outbox[-1]["rows"] == [{"id": f"s_{c.BETA}", "title": "Beta Pizza", "description": "Shop · Open"}]

    await bot.tap(f"s_{c.BETA}", kind="list")
    assert bot.last_text() == "Beta Pizza: pick a category"
    state = await bot.state()
    assert (state.current_step, state.selected_shop_id, state.selected_area_id) == (
        "awaiting_category", c.BETA, c.NORTH)
    bot.check_snapshot()


async def test_empty_search_says_so_and_another_word_works(bot, campus):
    await bot.say("hi")
    await bot.tap("search")
    out = await bot.say("zzzz")
    assert out == [{"to": PHONE, "kind": "buttons", "text": 'No match for "zzzz". Try another word.',
                    "buttons": [{"id": "browse", "title": "Browse"}, MENU_BUTTON]}]
    assert await bot.say("t") == [{"to": PHONE, "kind": "text", "text": "Type a word of at least 3 letters to search."}]

    out = await bot.say("tea")
    assert [r["title"] for r in out[0]["rows"]] == ["Tea"]
    await bot.tap("browse")
    assert bot.last_text() == "Shops in North Campus"   # one area with shops: straight to them
    bot.check_snapshot()


async def test_words_inside_a_shop_search_only_that_shop(bot, campus):
    await bot.say("hi", "browse", "1")   # Alpha Cafe's categories
    out = await bot.say("snack 1")
    assert out[0]["text"] == 'Results for "snack 1" at Alpha Cafe\nTap one to order.'
    assert [(r["title"], r["description"]) for r in out[0]["rows"]][:2] == [("Snack 10", "₹20.50"),
                                                                             ("Snack 11", "₹21.50")]
    assert len(out[0]["rows"]) == 8   # Snack 10 to 17

    await bot.say("olives")   # Beta Pizza's topping: not in this shop
    assert bot.last_text() == 'No match for "olives" at Alpha Cafe.\nAlpha Cafe: pick a category'
    assert (await bot.state()).current_step == "awaiting_category"

    await bot.say("2", "tea")   # from the items list too
    await bot.tap(f"i_{c.TEA}", kind="list")
    assert bot.last_text() == "Added 1× Tea ₹15\nCart: 1 item"
    bot.check_snapshot()


async def test_item_that_sold_out_after_the_results_were_shown(bot, campus):
    await bot.say("hi", "tea")
    async with bot.session_factory() as s:
        (await s.get(MenuItem, c.TEA)).out_of_stock_manual = True
        await s.commit()
    out = await bot.tap(f"i_{c.TEA}", kind="list")

    assert out == [{"to": PHONE, "kind": "buttons", "text": "That item just sold out. Search again or tap Menu.",
                    "buttons": [MENU_BUTTON]}]
    bot.check_snapshot()


async def test_search_only_finds_what_can_be_ordered(bot, campus):
    async with bot.session_factory() as s:
        (await s.get(MenuItem, c.SAMOSA)).is_active = False
        await s.flush()
        assert not await search(s, "samosa")
        assert not await search(s, "delta")   # a shop with nothing to sell
        assert [h.name for h in (await search(s, "%")).items] == []   # LIKE wildcards are literal
        assert [h.name for h in (await search(s, "snack", shop_id=c.BETA)).items] == []
        results = await search(s, "a")
        assert len(results.shops) <= 3 and len(results.shops) + len(results.items) <= 10
