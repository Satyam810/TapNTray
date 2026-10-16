"""
Replay tests: menu paging, item picks with quantity, sizes, pizza toppings.
Checkout (pickup time, payment) is in test_pickup_slots.py and test_order_lifecycle.py.

Replaced in Task 9 (pickup slots v2):
- test_instant_done_creates_pending_vendor_order_and_clears_state -> "done" no longer places an
  order straight away; it asks for a pickup time (test_pickup_slots.py::test_done_offers_asap_and_choose_a_time).
- test_second_instant_order_gets_next_order_number -> test_pickup_slots.py::test_two_orders_get_consecutive_numbers
- test_variant_buttons_show_first_three_sizes / ..._reaches_fourth_size_... -> a product with more than
  3 sizes now comes as a list, so the 4th size can be tapped (bug #8):
  test_more_than_three_sizes_come_as_a_list, test_up_to_three_sizes_come_as_buttons
- test_topping_choices_..._and_garbage -> an unrecognised topping reply now asks again instead of
  silently adding the pizza without a topping (bug #7)
- test_pizza_variant_then_topping_then_instant_order -> test_pizza_size_then_topping_then_checkout
"""
from tests.bot import campus as c
from tests.bot.harness import PHONE

ADDED_TAIL = "to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."


async def open_snacks(bot):
    await bot.say("hi", "1", "1", "1", "2")


async def open_beverages(bot):
    await bot.say("hi", "1", "1", "1", "1")


async def open_pizza(bot):
    await bot.say("hi", "1", "1", "2", "1")


async def test_menu_paging_next_and_prev(bot, campus):
    await open_snacks(bot)
    first_page = bot.last_text()
    assert first_page.startswith(
        "Menu for Snacks (Page 1 of 2):\n"
        "Reply item # and optional quantity (e.g. '1' or '1 x2'), 'next' / 'n' for next page, "
        "or 'done' to confirm order:\n\n1. Snack 01 - Rs. 11.50\n"
    )
    assert first_page.endswith("15. Snack 15 - Rs. 25.50\n\n--- Page 1/2 --- (Reply 'next' or 'n' for more)")

    await bot.say("next")
    assert bot.last_text().endswith("17. Snack 17 - Rs. 27.50\n\n--- Page 2/2 --- (Reply 'prev' or 'p' for previous)")
    assert (await bot.state()).cart_json["menu_page"] == 2
    await bot.say("n")      # already on the last page: same page again
    await bot.say("prev")
    assert bot.last_text() == first_page
    await bot.say("p")      # already on the first page
    assert bot.last_text() == first_page
    assert (await bot.state()).cart_json["menu_page"] == 1
    bot.check_snapshot()


async def test_invalid_menu_input_repeats_current_page(bot, campus):
    await open_snacks(bot)
    await bot.say("n", "pizza please")
    assert bot.last_text().startswith("Invalid selection.\n\nMenu for Snacks (Page 2 of 2):")
    await bot.say("18")
    assert bot.last_text().startswith("Invalid selection.\n\n")
    bot.check_snapshot()


async def test_item_pick_with_quantity_accumulates_in_cart(bot, campus):
    await open_snacks(bot)
    await bot.say("1 x2")
    assert bot.last_text() == f"Added 2 x Snack 01 at Rs. 11.50 {ADDED_TAIL}"
    await bot.say("1")
    await bot.say("16*3")   # global item number works from any page
    await bot.say("2.")

    items = (await bot.state()).cart_json["items"]
    assert {k: v["qty"] for k, v in items.items()} == {
        str(c.snack_id(1)): 3, str(c.snack_id(16)): 3, str(c.snack_id(2)): 1,
    }
    bot.check_snapshot()


async def test_done_with_empty_cart(bot, campus):
    await open_snacks(bot)
    await bot.say("done")

    assert bot.last_text() == "Your cart is empty! Select at least one item first."
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_up_to_three_sizes_come_as_buttons(bot, campus):
    await open_pizza(bot)
    out = await bot.say("2 x2")   # Margherita: Regular / Large

    assert out == [{
        "to": PHONE, "kind": "buttons", "text": "Please select a variant/size for Margherita:",
        "buttons": [
            {"id": f"var_{c.MARGHERITA_REGULAR}", "title": "Regular - Rs.100"},
            {"id": f"var_{c.MARGHERITA_LARGE}", "title": "Large - Rs.150"},
        ],
    }]
    state = await bot.state()
    assert (state.current_step, state.cart_json["pending_item_name"], state.cart_json["pending_qty"]) == (
        "awaiting_variant_selection", "Margherita", 2)
    bot.check_snapshot()


async def test_more_than_three_sizes_come_as_a_list(bot, campus):
    await open_beverages(bot)
    out = await bot.say("1 x2")   # Coffee: 4 sizes

    assert out == [{
        "to": PHONE, "kind": "list", "text": "Please select a variant/size for Coffee:",
        "button": "See sizes", "section": "Sizes",
        "rows": [
            {"id": f"var_{c.COFFEE_SMALL}", "title": "Small", "description": "Rs. 20.00"},
            {"id": f"var_{c.COFFEE_MEDIUM}", "title": "Medium", "description": "Rs. 25.00"},
            {"id": f"var_{c.COFFEE_LARGE}", "title": "Large", "description": "Rs. 30.00"},
            {"id": f"var_{c.COFFEE_XL}", "title": "Extra Large Mug", "description": "Rs. 35.00"},
        ],
    }]
    await bot.tap(f"var_{c.COFFEE_XL}", kind="list")
    assert bot.last_text() == f"Added 2 x Coffee (Extra Large Mug) at Rs. 35.00 {ADDED_TAIL}"
    bot.check_snapshot()


async def test_invalid_size_choice_asks_again(bot, campus):
    await open_beverages(bot)
    await bot.say("1")
    out = await bot.say("9")
    assert (out[0]["kind"], out[0]["text"]) == ("list", "Invalid choice. Please select a variant for Coffee:")
    await bot.tap("var_not-a-real-id", kind="list")
    assert (await bot.state()).current_step == "awaiting_variant_selection"

    await bot.say("2")      # typed number still works
    assert bot.last_text() == f"Added 1 x Coffee (Medium) at Rs. 25.00 {ADDED_TAIL}"
    await bot.say("2")      # Tea has a single variant: added straight away
    assert bot.last_text() == f"Added 1 x Tea at Rs. 15.00 {ADDED_TAIL}"
    bot.check_snapshot()


async def test_pizza_without_sizes_offers_deduplicated_toppings(bot, campus):
    await open_pizza(bot)
    out = await bot.say("1 x2")   # Farmhouse

    assert out == [{
        "to": PHONE, "kind": "list",
        "text": (
            "Would you like to add a topping to your Farmhouse? (Optional)\n\n"
            "1. Olives - Rs. 20.00\n2. Cheese - Rs. 30.00\n\n3. None / Skip"
        ),
        "button": "Select Topping", "section": "Toppings",
        "rows": [
            {"id": f"top_{c.OLIVES}", "title": "Olives", "description": "Rs. 20.00"},
            {"id": f"top_{c.CHEESE}", "title": "Cheese", "description": "Rs. 30.00"},
            {"id": "top_skip", "title": "None / Skip", "description": "No extra topping"},
        ],
    }]
    state = await bot.state()
    assert state.current_step == "awaiting_topping_selection"
    assert state.cart_json["pending_item_id"] == str(c.FARMHOUSE)
    assert state.cart_json["pending_qty"] == 2
    bot.check_snapshot()


async def test_topping_choices_by_tap_number_and_skip(bot, campus):
    await open_pizza(bot)
    await bot.say("1 x2")
    await bot.tap(f"top_{c.CHEESE}", kind="list")
    assert bot.last_text() == f"Added 2 x Farmhouse at Rs. 200.00 and 2 x Cheese at Rs. 30.00 {ADDED_TAIL}"

    await bot.say("1")
    await bot.tap("top_skip", kind="list")
    assert bot.last_text() == f"Added 1 x Farmhouse at Rs. 200.00 {ADDED_TAIL}"

    await bot.say("1", "1")         # topping 1 = Olives
    assert bot.last_text() == f"Added 1 x Farmhouse at Rs. 200.00 and 1 x Olives at Rs. 20.00 {ADDED_TAIL}"
    await bot.say("1", "3")         # 3 = None / Skip

    state = await bot.state()
    assert {k: v["qty"] for k, v in state.cart_json["items"].items()} == {
        str(c.FARMHOUSE): 5, str(c.CHEESE): 2, str(c.OLIVES): 1,
    }
    assert not any(k.startswith("pending_") for k in state.cart_json)
    bot.check_snapshot()


async def test_unrecognised_topping_reply_asks_again(bot, campus):
    await open_pizza(bot)
    await bot.say("1")
    out = await bot.say("whatever")

    assert out[0]["kind"] == "list"
    assert out[0]["text"].startswith("Please pick a topping from the list, or None / Skip.\n\n"
                                     "Would you like to add a topping to your Farmhouse?")
    state = await bot.state()
    assert state.current_step == "awaiting_topping_selection"
    assert state.cart_json["items"] == {}
    await bot.say("9")              # out of range: asked again too
    assert (await bot.state()).current_step == "awaiting_topping_selection"
    bot.check_snapshot()


async def test_pizza_size_then_topping_then_checkout(bot, campus):
    await open_pizza(bot)
    await bot.say("2")              # Margherita: Regular / Large
    out = await bot.tap(f"var_{c.MARGHERITA_LARGE}")
    assert out[0]["kind"] == "list"
    assert out[0]["text"].startswith("Would you like to add a topping to your Margherita (Large)? (Optional)")
    await bot.tap(f"top_{c.OLIVES}", kind="list")
    assert bot.last_text() == f"Added 1 x Margherita (Large) at Rs. 150.00 and 1 x Olives at Rs. 20.00 {ADDED_TAIL}"
    out = await bot.say("done")

    assert out[0]["kind"] == "buttons"
    assert out[0]["text"].startswith("Your order from Beta Pizza:\n1 x Margherita (Large) - Rs. 150.00\n"
                                     "1 x Olives - Rs. 20.00\nItems total: Rs. 170.00")
    bot.check_snapshot()
