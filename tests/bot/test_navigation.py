"""
Replay tests: greeting, area -> sub-area -> shop -> category, closed shops, invalid inputs.

Pickup slots v2 (Task 9) removed the "Order now / Schedule for later" question: every order gets
a pickup time at checkout, so "hi" goes straight to the area list. Replaced tests:
- test_hi_creates_state_and_shows_mode_menu, test_order_now_lists_active_areas,
  test_schedule_for_later_lists_areas_with_header -> test_hi_shows_welcome_with_the_area_list
- test_invalid_mode_choice_reprompts -> gone with the question (unknown steps: test_resets_and_cancel)

Since the copy rewrite (docs/bot-copy.md) the pick lists are WhatsApp lists whose row ids are the
1-based position, so tapping a row and typing its number are the same reply.
"""
from tests.bot.harness import PHONE

WELCOME = "Pick your area."
AREA_ROWS = [{"id": "1", "title": "North Campus"}, {"id": "2", "title": "South Campus"}]
SHOP_ROWS = [
    {"id": "1", "title": "Alpha Cafe", "description": "🟢 Open"},
    {"id": "2", "title": "Beta Pizza", "description": "🟢 Open"},
    {"id": "3", "title": "Closed Corner", "description": "🔴 Closed"},
    {"id": "4", "title": "Delta Empty", "description": "🟢 Open"},
]
UNKNOWN = {"to": PHONE, "kind": "buttons", "text": "Didn't get that. Tap an option below.",
           "buttons": [{"id": "menu", "title": "Menu"}]}


async def test_hi_shows_welcome_with_the_area_list(bot, campus):
    out = await bot.say("hi")

    assert out == [{"to": PHONE, "kind": "list", "text": WELCOME, "button": "Areas", "rows": AREA_ROWS,
                    "section": "Areas"}]
    state = await bot.state()
    assert state.current_step == "awaiting_area"
    assert state.cart_json == {}
    bot.check_snapshot()


async def test_hi_with_no_active_areas_sends_notice_and_keeps_no_state(bot):
    out = await bot.say("Hello")

    assert out[0]["text"] == "No areas are taking orders right now."
    assert await bot.all_states() == []
    bot.check_snapshot()


async def test_any_text_or_media_without_state_starts_welcome(bot, campus):
    await bot.say("I want food")
    assert (await bot.state()).current_step == "awaiting_area"
    # Non-text messages (images, stickers...) are treated as "hi".
    await bot.send({"type": "image", "image": {"id": "media-1"}}, "[image]")

    assert [m["text"] for m in bot.outbox] == [WELCOME, WELCOME]
    bot.check_snapshot()


async def test_delivery_status_callbacks_send_nothing(bot, campus):
    out = await bot.send(None, "[status update]")

    assert out == []
    assert await bot.all_states() == []
    bot.check_snapshot()


async def test_area_and_sub_area_selection_with_invalid_and_empty_choices(bot, campus):
    await bot.say("hi")
    assert await bot.say("9") == [UNKNOWN]     # out of range
    assert await bot.say("abc") == [UNKNOWN]   # not a number
    await bot.say("2")   # South Campus has no sub-areas
    assert bot.last_text() == "No blocks in South Campus are taking orders. Pick another area."
    assert (await bot.state()).current_step == "awaiting_area"

    await bot.say("1. North")  # leading number is enough
    assert bot.last_text() == "Blocks in North Campus"
    assert [r["title"] for r in bot.outbox[-1]["rows"]] == ["Block A", "Block Empty"]
    await bot.say("5")   # out of range
    await bot.say("2")   # Block Empty has no shops
    assert bot.last_text() == "No shops in Block Empty are taking orders. Pick another block."
    await bot.say("1")
    assert bot.last_text() == "Shops in Block A"
    assert bot.outbox[-1]["rows"] == SHOP_ROWS
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_closed_shop_is_shown_closed_and_cannot_be_ordered_from(bot, campus):
    await bot.say("hi", "1", "1")
    assert await bot.say("0") == [UNKNOWN]   # zero is not a valid index
    await bot.say("3")   # Closed Corner: online orders closed

    assert bot.last_text() == "Closed Corner is closed."
    assert bot.outbox[-1]["rows"] == SHOP_ROWS
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_shop_without_categories_and_then_category_list(bot, campus):
    await bot.say("hi", "1", "1")
    await bot.say("4")   # Delta Empty has no categories
    assert bot.last_text() == "Delta Empty has no menu up yet."
    assert (await bot.state()).current_step == "awaiting_shop"

    await bot.say("1")
    assert bot.last_text() == "Alpha Cafe: pick a category"
    assert [r["title"] for r in bot.outbox[-1]["rows"]] == ["Beverages", "Snacks", "Empty Cat"]
    state = await bot.state()
    assert state.current_step == "awaiting_category"
    assert state.cart_json["items"] == {}
    assert state.cart_json["menu_page"] == 1
    bot.check_snapshot()


async def test_shop_with_no_pickup_times_left_today(bot, campus):
    bot.set_now(bot.now.replace(hour=16, minute=55))
    await bot.say("hi", "1", "1", "1")

    assert bot.last_text() == "Alpha Cafe has no pickup times left today."
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_before_online_ordering_opens(bot, campus):
    bot.set_now(bot.now.replace(hour=5, minute=30))
    await bot.say("hi", "1", "1", "1")

    assert bot.last_text() == "Alpha Cafe is closed. Opens 6:00 AM."
    bot.check_snapshot()


async def test_category_selection_invalid_and_empty_then_menu(bot, campus):
    await bot.say("hi", "1", "1", "1")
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
