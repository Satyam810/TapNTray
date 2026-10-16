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

Copy rewrite (docs/bot-copy.md): the menu is a WhatsApp list (7 items a page, row id = item number),
"Added ..." comes with [Checkout] [Add more] buttons, and an unreadable reply gets the short
"Didn't get that" message with a Menu button instead of the whole page again
(test_invalid_menu_input_repeats_current_page -> test_invalid_menu_input_says_so_with_a_menu_button).
"""
from tests.bot import campus as c
from tests.bot.harness import PHONE

ADDED_BUTTONS = [{"id": "done", "title": "Checkout"}, {"id": "add_more", "title": "Add more"},
                 {"id": "edit_cart", "title": "Edit cart"}]
UNKNOWN = "Didn't get that. Tap an option below."


async def open_snacks(bot):
    await bot.say("hi", "browse", "1", "1", "2")


async def open_beverages(bot):
    await bot.say("hi", "browse", "1", "1", "1")


async def open_pizza(bot):
    await bot.say("hi", "browse", "1", "2", "1")


def row_ids(bot) -> list[str]:
    return [r["id"] for r in bot.outbox[-1]["rows"]]


async def test_menu_paging_next_and_prev(bot, campus):
    await open_snacks(bot)
    first_page = bot.outbox[-1]
    assert first_page["kind"] == "list"
    assert first_page["text"] == "Snacks · page 1/3\nTap an item. Type 1 x2 for two."
    assert first_page["rows"][0] == {"id": "1", "title": "Snack 01", "description": "₹11.50"}
    assert row_ids(bot) == ["1", "2", "3", "4", "5", "6", "7", "next"]

    await bot.say("next")
    assert row_ids(bot) == ["prev", "8", "9", "10", "11", "12", "13", "14", "next"]
    await bot.tap("next", kind="list")
    assert row_ids(bot) == ["prev", "15", "16", "17"]
    assert (await bot.state()).cart_json["menu_page"] == 3
    await bot.say("n")      # already on the last page: same page again
    await bot.say("prev", "p")
    assert bot.outbox[-1] == first_page
    await bot.say("p")      # already on the first page
    assert bot.outbox[-1] == first_page
    assert (await bot.state()).cart_json["menu_page"] == 1
    bot.check_snapshot()


async def test_invalid_menu_input_says_so_with_a_menu_button(bot, campus):
    await open_snacks(bot)
    out = await bot.say("n", "?!")   # words would search the shop (test_search.py); this is unreadable
    assert out == [{"to": PHONE, "kind": "buttons", "text": UNKNOWN, "buttons": [{"id": "menu", "title": "Menu"}]}]
    await bot.say("18")
    assert bot.last_text() == UNKNOWN
    assert (await bot.state()).cart_json["menu_page"] == 2
    bot.check_snapshot()


async def test_item_pick_with_quantity_accumulates_in_cart(bot, campus):
    await open_snacks(bot)
    out = await bot.say("1 x2")
    assert out == [{"to": PHONE, "kind": "buttons", "text": "Added 2× Snack 01 ₹23\nCart: 2 items",
                    "buttons": ADDED_BUTTONS}]
    await bot.tap("add_more")
    assert row_ids(bot)[-1] == "done"   # the menu again, now with Checkout
    await bot.say("1")
    await bot.say("16*3")   # global item number works from any page
    await bot.say("2.")
    assert bot.last_text() == "Added 1× Snack 02 ₹12.50\nCart: 7 items"

    items = (await bot.state()).cart_json["items"]
    assert {k: v["qty"] for k, v in items.items()} == {
        str(c.snack_id(1)): 3, str(c.snack_id(16)): 3, str(c.snack_id(2)): 1,
    }
    bot.check_snapshot()


async def test_done_with_empty_cart(bot, campus):
    await open_snacks(bot)
    await bot.say("done")

    assert bot.last_text() == "Your cart is empty. Tap an item first."
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_up_to_three_sizes_come_as_buttons(bot, campus):
    await open_pizza(bot)
    out = await bot.say("2 x2")   # Margherita: Regular / Large

    assert out == [{
        "to": PHONE, "kind": "buttons", "text": "Margherita: pick a size",
        "buttons": [
            {"id": f"var_{c.MARGHERITA_REGULAR}", "title": "Regular ₹100"},
            {"id": f"var_{c.MARGHERITA_LARGE}", "title": "Large ₹150"},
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
        "to": PHONE, "kind": "list", "text": "Coffee: pick a size",
        "button": "See sizes", "section": "Sizes",
        "rows": [
            {"id": f"var_{c.COFFEE_SMALL}", "title": "Small", "description": "₹20"},
            {"id": f"var_{c.COFFEE_MEDIUM}", "title": "Medium", "description": "₹25"},
            {"id": f"var_{c.COFFEE_LARGE}", "title": "Large", "description": "₹30"},
            {"id": f"var_{c.COFFEE_XL}", "title": "Extra Large Mug", "description": "₹35"},
        ],
    }]
    await bot.tap(f"var_{c.COFFEE_XL}", kind="list")
    assert bot.last_text() == "Added 2× Coffee (Extra Large Mug) ₹70\nCart: 2 items"
    bot.check_snapshot()


async def test_invalid_size_choice_asks_again(bot, campus):
    await open_beverages(bot)
    await bot.say("1")
    out = await bot.say("9")
    assert (out[0]["kind"], out[0]["text"]) == ("buttons", UNKNOWN)
    await bot.tap("var_not-a-real-id", kind="list")
    assert (await bot.state()).current_step == "awaiting_variant_selection"

    await bot.say("2")      # typed number still works
    assert bot.last_text() == "Added 1× Coffee (Medium) ₹25\nCart: 1 item"
    await bot.say("2")      # Tea has a single variant: added straight away
    assert bot.last_text() == "Added 1× Tea ₹15\nCart: 2 items"
    bot.check_snapshot()


async def test_pizza_without_sizes_offers_deduplicated_toppings(bot, campus):
    await open_pizza(bot)
    out = await bot.say("1 x2")   # Farmhouse

    assert out == [{
        "to": PHONE, "kind": "list", "text": "Add a topping to Farmhouse?",
        "button": "Toppings", "section": "Toppings",
        "rows": [
            {"id": f"top_{c.OLIVES}", "title": "Olives", "description": "₹20"},
            {"id": f"top_{c.CHEESE}", "title": "Cheese", "description": "₹30"},
            {"id": "top_skip", "title": "No topping"},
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
    assert bot.last_text() == "Added 2× Farmhouse ₹400 + 2× Cheese ₹60\nCart: 4 items"

    await bot.say("1")
    await bot.tap("top_skip", kind="list")
    assert bot.last_text() == "Added 1× Farmhouse ₹200\nCart: 5 items"

    await bot.say("1", "1")         # topping 1 = Olives
    assert bot.last_text() == "Added 1× Farmhouse ₹200 + 1× Olives ₹20\nCart: 7 items"
    await bot.say("1", "3")         # 3 = no topping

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

    assert (out[0]["kind"], out[0]["text"]) == ("buttons", UNKNOWN)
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
    assert out[0]["text"] == "Add a topping to Margherita (Large)?"
    await bot.tap(f"top_{c.OLIVES}", kind="list")
    assert bot.last_text() == "Added 1× Margherita (Large) ₹150 + 1× Olives ₹20\nCart: 2 items"
    out = await bot.tap("done")

    assert out[0]["kind"] == "buttons"
    assert out[0]["text"] == ("Beta Pizza\n1× Margherita (Large) ₹150, 1× Olives ₹20\n"
                              "Total ₹174.11 incl. ₹4.11 payment fee")
    bot.check_snapshot()
