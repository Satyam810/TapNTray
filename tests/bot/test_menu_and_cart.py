"""Replay tests: menu paging, item picks with quantity, variant buttons, pizza toppings, instant checkout."""
from decimal import Decimal

from app.models import OrderStatus
from tests.bot import campus as c
from tests.bot.harness import PHONE

ADDED_TAIL = "to your cart.\nReply with another item number, 'next' for more items, or 'done' to confirm your order."


async def open_snacks(bot):
    await bot.say("hi", "1", "1", "1", "1", "2")


async def open_beverages(bot):
    await bot.say("hi", "1", "1", "1", "1", "1")


async def open_pizza(bot):
    await bot.say("hi", "1", "1", "1", "2", "1")


def items_of(order):
    return sorted((i.menu_item_id, i.variant_name, i.qty, i.price_at_order_time) for i in order.order_items)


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
    assert items[str(c.snack_id(1))] == {
        "menu_item_id": str(c.snack_id(1)), "name": "Snack 01", "variant_name": None, "price": 11.5, "qty": 3,
    }
    bot.check_snapshot()


async def test_done_with_empty_cart(bot, campus):
    await open_snacks(bot)
    await bot.say("done")

    assert bot.last_text() == "Your cart is empty! Select at least one item first."
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_instant_done_creates_pending_vendor_order_and_clears_state(bot, campus):
    await open_snacks(bot)
    await bot.say("1 x2", "3", "DONE ")

    assert bot.last_text() == (
        "We have notified the vendor with your exact items and variants. "
        "You will receive a notification once the shop accepts your order."
    )
    [order] = await bot.orders()
    assert order.status == OrderStatus.pending_vendor
    assert order.phone_number == PHONE
    assert order.shop_id == c.ALPHA
    assert order.order_number == 1
    assert order.pickup_token
    assert order.checkout_amount is None
    assert order.razorpay_payment_link_id is None
    assert items_of(order) == sorted([
        (c.snack_id(1), None, 2, Decimal("11.50")),
        (c.snack_id(3), None, 1, Decimal("13.50")),
    ])
    assert [a.action for a in order.audit_logs] == ["placed"]
    assert await bot.state() is None
    bot.check_snapshot()


async def test_second_instant_order_gets_next_order_number(bot, campus):
    await open_snacks(bot)
    await bot.say("1", "done")
    await open_snacks(bot)
    await bot.say("2", "done")

    assert [o.order_number for o in await bot.orders()] == [1, 2]
    bot.check_snapshot()


async def test_variant_buttons_show_first_three_sizes(bot, campus):
    await open_beverages(bot)
    out = await bot.say("1 x2")

    assert out == [{
        "to": PHONE, "kind": "buttons", "text": "Please select a variant/size for Coffee:",
        "buttons": [
            {"id": f"var_{c.COFFEE_SMALL}", "title": "Small - Rs.20"},
            {"id": f"var_{c.COFFEE_MEDIUM}", "title": "Medium - Rs.25"},
            {"id": f"var_{c.COFFEE_LARGE}", "title": "Large - Rs.30"},
        ],
    }]
    state = await bot.state()
    assert state.current_step == "awaiting_variant_selection"
    assert state.cart_json["pending_item_name"] == "Coffee"
    assert state.cart_json["pending_qty"] == 2
    bot.check_snapshot()


async def test_variant_button_tap_adds_item_and_returns_to_menu(bot, campus):
    await open_beverages(bot)
    await bot.say("1 x2")
    await bot.tap(f"var_{c.COFFEE_LARGE}")

    assert bot.last_text() == f"Added 2 x Coffee (Large) at Rs. 30.00 {ADDED_TAIL}"
    state = await bot.state()
    assert state.current_step == "awaiting_menu_selection"
    assert "pending_item_name" not in state.cart_json
    assert state.cart_json["items"][str(c.COFFEE_LARGE)]["qty"] == 2
    bot.check_snapshot()


async def test_variant_by_number_reaches_fourth_size_and_invalid_reprompts(bot, campus):
    await open_beverages(bot)
    await bot.say("1")
    out = await bot.say("9")
    assert out[0]["kind"] == "buttons"
    assert out[0]["text"] == "Invalid choice. Please select a variant for Coffee:"
    await bot.tap("var_not-a-real-id")
    assert (await bot.state()).current_step == "awaiting_variant_selection"

    await bot.say("4")
    assert bot.last_text() == f"Added 1 x Coffee (Extra Large Mug) at Rs. 35.00 {ADDED_TAIL}"
    await bot.say("2")      # Tea has a single variant: added straight away
    assert bot.last_text() == f"Added 1 x Tea at Rs. 15.00 {ADDED_TAIL}"
    bot.check_snapshot()


async def test_pizza_without_variants_offers_deduplicated_toppings(bot, campus):
    await open_pizza(bot)
    out = await bot.say("1 x2")   # Farmhouse

    assert out == [{
        "to": PHONE, "kind": "list",
        "text": (
            "Would you like to add a topping to your Farmhouse? (Optional)\n\n"
            "1. Olives - Rs. 20.00\n2. Cheese - Rs. 30.00\n\n3. None / Skip"
        ),
        "button": "Select Topping",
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


async def test_topping_choices_by_list_tap_number_skip_and_garbage(bot, campus):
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
    await bot.say("1", "whatever")  # unrecognised reply: item is added without a topping

    state = await bot.state()
    assert state.current_step == "awaiting_menu_selection"
    assert {k: v["qty"] for k, v in state.cart_json["items"].items()} == {
        str(c.FARMHOUSE): 6, str(c.CHEESE): 2, str(c.OLIVES): 1,
    }
    assert not any(k.startswith("pending_") for k in state.cart_json)
    bot.check_snapshot()


async def test_pizza_variant_then_topping_then_instant_order(bot, campus):
    await open_pizza(bot)
    await bot.say("2")              # Margherita: Regular / Large
    out = await bot.tap(f"var_{c.MARGHERITA_LARGE}")
    assert out[0]["kind"] == "list"
    assert out[0]["text"].startswith("Would you like to add a topping to your Margherita (Large)? (Optional)")
    await bot.tap(f"top_{c.OLIVES}", kind="list")
    assert bot.last_text() == f"Added 1 x Margherita (Large) at Rs. 150.00 and 1 x Olives at Rs. 20.00 {ADDED_TAIL}"
    await bot.say("done")

    [order] = await bot.orders()
    assert order.status == OrderStatus.pending_vendor
    assert order.shop_id == c.BETA
    assert items_of(order) == sorted([
        (c.MARGHERITA_LARGE, "Large", 1, Decimal("150.00")),
        (c.OLIVES, None, 1, Decimal("20.00")),
    ])
    bot.check_snapshot()
