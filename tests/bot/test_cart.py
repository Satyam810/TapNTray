"""
Replay tests: the cart while browsing and Edit cart.

- Every items list ends its body with "Cart: 3 items · ₹140" (today's menu prices) and has a
  Checkout row once the cart has something.
- Edit cart (from "Added ..." or the checkout buttons) lists the cart's lines; a line gets
  [−1] [+1] [Remove], then the list again with what changed on its first line.
- At checkout an item that went out of stock is taken out and a changed price is used, and the
  first line says so.

Replaced: test_pickup_slots.py::test_edit_cart_goes_back_to_the_categories_and_keeps_the_cart
(Edit cart now edits the cart; "Add items" in it goes back to the categories).
"""
from decimal import Decimal

from app.models import MenuItem
from tests.bot import campus as c
from tests.bot.harness import PHONE

SNACK_01, TEA = f"line_{c.snack_id(1)}", f"line_{c.TEA}"
CART_END = [{"id": "done", "title": "Checkout"}, {"id": "add_more", "title": "Add items"}]
QTY_BUTTONS = [{"id": "qty_dec", "title": "−1"}, {"id": "qty_inc", "title": "+1"},
               {"id": "qty_remove", "title": "Remove"}]


async def snack_and_tea(bot):
    """2× Snack 01 (₹11.50 each) and 1× Tea (₹15) at Alpha Cafe."""
    await bot.say("hi", "browse", "1", "1", "2", "1 x2")
    await bot.tap("edit_cart")
    await bot.tap("add_more", kind="list")   # Add items: back to the categories
    await bot.say("1", "2")                   # Beverages, Tea


async def set_item(bot, item_id, **fields):
    async with bot.session_factory() as s:
        item = await s.get(MenuItem, item_id)
        for name, value in fields.items():
            setattr(item, name, value)
        await s.commit()


async def test_items_list_shows_the_cart_and_a_checkout_row(bot, campus):
    await bot.say("hi", "browse", "1", "1", "2")
    assert bot.last_text() == "Snacks · page 1/3\nTap an item. Type 1 x2 for two."   # empty cart: no summary

    out = await bot.say("1 x2")
    assert out[0]["buttons"] == [{"id": "done", "title": "Checkout"}, {"id": "add_more", "title": "Add more"},
                                 {"id": "edit_cart", "title": "Edit cart"}]
    out = await bot.tap("add_more")
    assert out[0]["text"] == "Snacks · page 1/3\nTap an item. Type 1 x2 for two.\nCart: 2 items · ₹23"
    assert out[0]["rows"][-1] == {"id": "done", "title": "Checkout"}
    bot.check_snapshot()


async def test_edit_cart_changes_quantities_and_removes_lines(bot, campus):
    await snack_and_tea(bot)
    out = await bot.tap("edit_cart")
    assert out[0]["text"] == "Your cart · 3 items · ₹38\nTap an item to change it."
    assert out[0]["rows"] == [
        {"id": SNACK_01, "title": "Snack 01", "description": "2× · ₹23"},
        {"id": TEA, "title": "Tea", "description": "1× · ₹15"},
    ] + CART_END
    assert (await bot.state()).current_step == "awaiting_cart_edit"

    out = await bot.tap(SNACK_01, kind="list")
    assert out == [{"to": PHONE, "kind": "buttons", "text": "2× Snack 01 ₹23", "buttons": QTY_BUTTONS}]
    out = await bot.tap("qty_inc")
    assert out[0]["text"] == "Snack 01: 3 in cart.\nYour cart · 4 items · ₹49.50\nTap an item to change it."

    await bot.tap(TEA, kind="list")
    out = await bot.tap("qty_remove")
    assert out[0]["text"] == "Removed Tea.\nYour cart · 3 items · ₹34.50\nTap an item to change it."
    assert [r["id"] for r in out[0]["rows"]] == [SNACK_01, "done", "add_more"]

    await bot.tap(SNACK_01, kind="list")
    out = await bot.tap("qty_dec")
    assert out[0]["text"].startswith("Snack 01: 2 in cart.\nYour cart · 2 items · ₹23")
    assert await bot.say("7") == [{"to": PHONE, "kind": "buttons", "text": "Didn't get that. Tap an option below.",
                                   "buttons": [{"id": "menu", "title": "Menu"}]}]

    out = await bot.tap("done", kind="list")
    assert out[0]["text"] == "Alpha Cafe\n2× Snack 01 ₹23\nTotal ₹23.56 incl. ₹0.56 payment fee"
    assert (await bot.state()).current_step == "awaiting_pickup_choice"
    bot.check_snapshot()


async def test_edit_cart_from_the_checkout_buttons(bot, campus):
    await bot.say("hi", "browse", "1", "1", "2", "1 x2", "done")
    out = await bot.tap("edit_cart")

    assert out[0]["kind"] == "list" and out[0]["text"].startswith("Your cart · 2 items · ₹23")
    bot.check_snapshot()


async def test_removing_the_last_line_goes_back_to_the_categories(bot, campus):
    await bot.say("hi", "browse", "1", "1", "2", "1 x2")
    await bot.tap("edit_cart")
    await bot.tap(SNACK_01, kind="list")
    out = await bot.tap("qty_remove")

    assert out[0]["text"] == "Cart is empty.\nAlpha Cafe: pick a category"
    state = await bot.state()
    assert (state.current_step, state.cart_json["items"]) == ("awaiting_category", {})
    bot.check_snapshot()


async def test_item_out_of_stock_while_in_the_cart_is_taken_out_at_checkout(bot, campus):
    await snack_and_tea(bot)
    await set_item(bot, c.TEA, out_of_stock_manual=True)

    out = await bot.tap("edit_cart")
    assert out[0]["rows"][1] == {"id": TEA, "title": "Tea", "description": "Sold out · tap to remove"}
    assert out[0]["text"].startswith("Your cart · 2 items · ₹23")   # only what can be ordered counts
    out = await bot.tap("done", kind="list")

    assert out[0]["text"] == "Alpha Cafe · Tea sold out, removed\n2× Snack 01 ₹23\nTotal ₹23.56 incl. ₹0.56 payment fee"
    assert list((await bot.state()).cart_json["items"]) == [str(c.snack_id(1))]
    await bot.tap("when_asap")
    [order] = await bot.orders()
    assert [line.menu_item_id for line in order.order_items] == [c.snack_id(1)]
    bot.check_snapshot()


async def test_everything_out_of_stock_goes_back_to_the_categories(bot, campus):
    await bot.say("hi", "browse", "1", "1", "2", "1 x2")
    await set_item(bot, c.snack_id(1), is_active=False)
    out = await bot.say("done")

    assert out[0]["text"] == "Snack 01 sold out. Cart is empty.\nAlpha Cafe: pick a category"
    assert (await bot.state()).current_step == "awaiting_category"
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_price_changed_while_in_the_cart_is_shown_and_charged(bot, campus):
    await bot.say("hi", "browse", "1", "1", "2", "1 x2")
    await set_item(bot, c.snack_id(1), current_price=Decimal("12.00"))

    out = await bot.tap("add_more")
    assert out[0]["text"].endswith("Cart: 2 items · ₹24")   # the summary uses today's price
    out = await bot.say("done")
    assert out[0]["text"] == "Alpha Cafe · Snack 01 now ₹12\n2× Snack 01 ₹24\nTotal ₹24.58 incl. ₹0.58 payment fee"
    out = await bot.tap("edit_cart")
    await bot.tap("done", kind="list")
    assert bot.last_text().startswith("Alpha Cafe\n")   # said once: the cart has the new price now
    bot.check_snapshot()
