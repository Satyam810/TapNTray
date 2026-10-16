"""
Replay tests: greeting, area -> sub-area -> shop -> category, closed shops, invalid inputs.

Pickup slots v2 (Task 9) removed the "Order now / Schedule for later" question: every order gets
a pickup time at checkout, so "hi" goes straight to the area list. Replaced tests:
- test_hi_creates_state_and_shows_mode_menu, test_order_now_lists_active_areas,
  test_schedule_for_later_lists_areas_with_header -> test_hi_shows_welcome_with_the_area_list
- test_invalid_mode_choice_reprompts -> gone with the question (unknown steps: test_resets_and_cancel)
"""
from tests.bot.harness import PHONE

WELCOME = (
    "Welcome to Tap N Tray!\n\n"
    "Select an Area by replying with its number:\n\n1. North Campus\n2. South Campus\n"
)
SHOPS = "1. Alpha Cafe\n2. Beta Pizza\n3. Closed Corner (closed)\n4. Delta Empty\n"


async def test_hi_shows_welcome_with_the_area_list(bot, campus):
    out = await bot.say("hi")

    assert out == [{"to": PHONE, "kind": "text", "text": WELCOME}]
    state = await bot.state()
    assert state.current_step == "awaiting_area"
    assert state.cart_json == {}
    bot.check_snapshot()


async def test_hi_with_no_active_areas_sends_notice_and_keeps_no_state(bot):
    out = await bot.say("Hello")

    assert out[0]["text"] == "Welcome to Tap N Tray! Currently, there are no active areas on campus."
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
    await bot.say("9")   # out of range
    await bot.say("abc")  # not a number
    await bot.say("2")   # South Campus has no sub-areas
    assert bot.last_text().startswith("No active blocks/sub-areas found in South Campus.")
    assert (await bot.state()).current_step == "awaiting_area"

    await bot.say("1. North")  # leading number is enough
    assert bot.last_text() == (
        "Great! Select a Block/Sub-Area in North Campus by replying with its number:\n\n1. Block A\n2. Block Empty\n"
    )
    await bot.say("5")   # out of range
    await bot.say("2")   # Block Empty has no shops
    assert bot.last_text().startswith("No active shops found in Block Empty.")
    await bot.say("1")
    assert bot.last_text() == f"Select a shop in Block A:\n\n{SHOPS}"
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_closed_shop_is_shown_closed_and_cannot_be_ordered_from(bot, campus):
    await bot.say("hi", "1", "1")
    await bot.say("0")   # zero is not a valid index
    await bot.say("3")   # Closed Corner: online orders closed

    assert bot.last_text() == f"Closed Corner isn't taking online orders right now. Please choose another shop:\n\n{SHOPS}"
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_shop_without_categories_and_then_category_list(bot, campus):
    await bot.say("hi", "1", "1")
    await bot.say("4")   # Delta Empty has no categories
    assert bot.last_text() == "No menu categories found for Delta Empty."
    assert (await bot.state()).current_step == "awaiting_shop"

    await bot.say("1")
    assert bot.last_text() == "Welcome to Alpha Cafe! Select a Category:\n\n1. Beverages\n2. Snacks\n3. Empty Cat\n"
    state = await bot.state()
    assert state.current_step == "awaiting_category"
    assert state.cart_json["items"] == {}
    assert state.cart_json["menu_page"] == 1
    bot.check_snapshot()


async def test_shop_with_no_pickup_times_left_today(bot, campus):
    bot.set_now(bot.now.replace(hour=16, minute=55))
    await bot.say("hi", "1", "1", "1")

    assert bot.last_text() == f"Sorry, Alpha Cafe has no pickup times left today. Please choose another shop:\n\n{SHOPS}"
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_before_online_ordering_opens(bot, campus):
    bot.set_now(bot.now.replace(hour=5, minute=30))
    await bot.say("hi", "1", "1", "1")

    assert bot.last_text() == "Online ordering for today opens at 6:00 AM. Please message us again then."
    bot.check_snapshot()


async def test_category_selection_invalid_and_empty_then_menu(bot, campus):
    await bot.say("hi", "1", "1", "1")
    await bot.say("7")
    assert bot.last_text().startswith("Invalid category selection.")
    await bot.say("3")
    assert bot.last_text().startswith("No active items in Empty Cat. Select another category:")
    await bot.say("2")
    assert bot.last_text().startswith("Menu for Snacks (Page 1 of 2):")
    assert (await bot.state()).current_step == "awaiting_menu_selection"
    bot.check_snapshot()
