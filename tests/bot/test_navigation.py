"""Replay tests: greeting, ordering mode, area -> sub-area -> shop -> category, and invalid inputs."""
from tests.bot.harness import PHONE

WELCOME = (
    "Welcome to Tap N Tray!\n\nHow would you like to order today?\n\n"
    "1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"
)


async def test_hi_creates_state_and_shows_mode_menu(bot, campus):
    out = await bot.say("hi")

    assert out == [{"to": PHONE, "kind": "text", "text": WELCOME}]
    state = await bot.state()
    assert state.current_step == "awaiting_mode"
    assert state.cart_json == {}
    bot.check_snapshot()


async def test_hi_with_no_active_areas_sends_notice_and_keeps_no_state(bot):
    out = await bot.say("Hello")

    assert out[0]["text"] == "Welcome to Tap N Tray! Currently, there are no active areas on campus."
    assert await bot.all_states() == []
    bot.check_snapshot()


async def test_any_text_or_media_without_state_starts_welcome(bot, campus):
    await bot.say("I want food")
    assert (await bot.state()).current_step == "awaiting_mode"
    # Non-text messages (images, stickers...) are treated as "hi".
    await bot.send({"type": "image", "image": {"id": "media-1"}}, "[image]")

    assert [m["text"] for m in bot.outbox] == [WELCOME, WELCOME]
    bot.check_snapshot()


async def test_delivery_status_callbacks_send_nothing(bot, campus):
    out = await bot.send(None, "[status update]")

    assert out == []
    assert await bot.all_states() == []
    bot.check_snapshot()


async def test_invalid_mode_choice_reprompts(bot, campus):
    await bot.say("hi", "3")

    assert bot.last_text() == (
        "Invalid choice. Please reply:\n1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"
    )
    assert (await bot.state()).current_step == "awaiting_mode"
    bot.check_snapshot()


async def test_order_now_lists_active_areas(bot, campus):
    await bot.say("hi", "1")

    assert bot.last_text() == "Select an Area by replying with its number:\n\n1. North Campus\n2. South Campus\n"
    state = await bot.state()
    assert state.current_step == "awaiting_area"
    assert state.cart_json == {"ordering_mode": "instant"}
    bot.check_snapshot()


async def test_schedule_for_later_lists_areas_with_header(bot, campus):
    await bot.say("hi", "schedule")

    assert bot.last_text().startswith("Schedule Order - Select an Area by replying with its number:")
    assert (await bot.state()).cart_json == {"ordering_mode": "scheduled"}
    bot.check_snapshot()


async def test_area_and_sub_area_selection_with_invalid_and_empty_choices(bot, campus):
    await bot.say("hi", "1")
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
    assert bot.last_text() == (
        "Select a shop in Block A:\n\n1. Alpha Cafe\n2. Beta Pizza\n3. Closed Corner\n4. Delta Empty\n"
    )
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_shop_selection_closed_and_empty_shops_then_category_list(bot, campus):
    await bot.say("hi", "1", "1", "1")
    await bot.say("0")   # zero is not a valid index
    await bot.say("3")   # Closed Corner is paused
    assert bot.last_text().startswith("Sorry, Closed Corner is currently paused and not accepting new orders.")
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


async def test_category_selection_invalid_and_empty_then_menu(bot, campus):
    await bot.say("hi", "1", "1", "1", "1")
    await bot.say("7")
    assert bot.last_text().startswith("Invalid category selection.")
    await bot.say("3")
    assert bot.last_text().startswith("No active items in Empty Cat. Select another category:")
    await bot.say("2")
    assert bot.last_text().startswith("Menu for Snacks (Page 1 of 2):")
    assert (await bot.state()).current_step == "awaiting_menu_selection"
    bot.check_snapshot()
