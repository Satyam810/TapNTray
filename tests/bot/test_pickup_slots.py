"""
Replay tests: checkout with a pickup time (docs/plans/pickup-slots-v2.md, Task 9).

After "done": the cart with buttons ⚡ ASAP · time / ⏰ Pick a time / Edit cart. A slot with room
at a shop with auto-accept on is accepted at once and the student has 2 minutes to pay; otherwise
the order goes to the shop as a request. Frozen at Thursday 15 Jan 2026, 10:00 IST: Alpha Cafe
(3 orders per 15-min slot, 10-min prep lead) can do 10:15 AM first.

Replaces tests/bot/test_scheduled.py (the "Schedule for later" flow is gone; every order has a
slot, today only):
- test_scheduled_done_lists_todays_remaining_slots -> test_choose_a_time_lists_free_slots
- test_slot_pick_by_time_creates_order_awaiting_payment -> test_tapping_a_listed_time_books_it,
  test_typed_times_book_the_slot_they_fall_in
- test_time_reply_starting_with_a_valid_slot_number_picks_that_slot (documented bug #3: "1:15"
  booked row 1) -> test_typed_numbers_are_never_list_rows
- test_evening_shows_tomorrows_slots_and_pick_by_number -> today only now:
  test_navigation.py::test_shop_with_no_pickup_times_left_today
- test_shop_without_open_slots_is_refused_for_scheduling -> same as above
- test_slot_capacity_full_for_requested_quantity -> test_item_cap_turns_the_order_into_a_request
- test_existing_bookings_close_a_slot -> test_full_slot_is_shown_full_and_not_offered
- test_payment_link_failure_keeps_state_and_creates_no_order (said "Your slot is saved", bug #11)
  -> test_payment_link_failure_is_honest_and_the_cart_stays
- test_unexpected_error_sends_fallback_message -> kept, same name

Copy rewrite (docs/bot-copy.md): full slots are left out of the list (no "Full now" line), and a
reply that isn't a time gets one "Didn't get that" message instead of a text plus the list again.
"""
from datetime import timedelta, timezone
from decimal import Decimal

import app.services.payment as payment_module
from app.models import OrderStatus
from app.services.payment import calculate_checkout_amount
from tests.bot import campus as c
from tests.bot.harness import PHONE, patch_everywhere

SLOT_BODY = "Pickup today · 🟢 open 🟡 few left\nOr type a time, e.g. 1:15 pm"
UNKNOWN = "Didn't get that. Tap an option below."
MENU_BUTTON = {"id": "menu", "title": "Menu"}


async def snacks_in_cart(bot, *picks: str):
    await bot.say("hi", "browse", "1", "1", "2", *(picks or ("1 x2",)))


def pay_text(n: int, pickup: str, total: Decimal, link: int) -> str:
    return f"Order #{n} accepted · Pickup {pickup}\nPay ₹{total:.2f} within 2 min: https://rzp.io/i/fake{link}"


def row(title: str, hhmm: str, description: str = "🟢 Open") -> dict:
    return {"id": f"slot_{hhmm}", "title": title, "description": description}


# ── after the cart ──

async def test_done_offers_asap_and_choose_a_time(bot, campus):
    await snacks_in_cart(bot)
    out = await bot.say("done")

    assert out == [{
        "to": PHONE, "kind": "buttons",
        "text": "Alpha Cafe\n2× Snack 01 ₹23\nTotal ₹23.56 incl. ₹0.56 payment fee",
        "buttons": [{"id": "when_asap", "title": "⚡ ASAP · 10:15 AM"},
                    {"id": "when_choose", "title": "⏰ Pick a time"},
                    {"id": "edit_cart", "title": "Edit cart"}],
    }]
    assert (await bot.state()).current_step == "awaiting_pickup_choice"
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_edit_cart_goes_back_to_the_categories_and_keeps_the_cart(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("edit_cart")

    assert out[0]["kind"] == "list"
    assert out[0]["text"] == "Alpha Cafe: pick a category"
    state = await bot.state()
    assert state.current_step == "awaiting_category"
    assert {v["qty"] for v in state.cart_json["items"].values()} == {2}
    await bot.say("1", "2")             # Beverages, Tea
    assert bot.last_text() == "Added 1× Tea ₹15\nCart: 3 items"
    bot.check_snapshot()


async def test_asap_with_room_is_accepted_with_a_two_minute_pay_link(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("when_asap")

    total = calculate_checkout_amount(Decimal("23.00"))
    assert out == [{"to": PHONE, "kind": "text", "text": pay_text(1, "10:15–10:30 AM", total, 1)}]
    [order] = await bot.orders()
    assert (order.status, order.accept_mode, order.checkout_amount) == (OrderStatus.awaiting_payment, "auto", total)
    now_utc = bot.now.astimezone(timezone.utc)
    assert order.payment_expires_at.replace(tzinfo=timezone.utc) == now_utc + timedelta(minutes=2)
    assert bot.razorpay.links[0]["expire_by"] == now_utc + timedelta(minutes=16)   # Razorpay's 15-min minimum
    assert (order.scheduled_slot_start, order.scheduled_slot_end) == ("10:15", "10:30")
    assert bot.razorpay.links[0]["order_id"] == order.id
    assert await bot.state() is None
    bot.check_snapshot()


async def test_prices_come_from_the_menu_not_the_cart(bot, campus):
    await snacks_in_cart(bot)
    async with bot.session_factory() as s:
        from app.models import MenuItem
        item = await s.get(MenuItem, c.snack_id(1))
        item.current_price = Decimal("12.00")
        await s.commit()

    out = await bot.say("done")
    await bot.tap("when_asap")

    assert out[0]["text"] == "Alpha Cafe\n2× Snack 01 ₹24\nTotal ₹24.58 incl. ₹0.58 payment fee"
    [order] = await bot.orders()
    assert [line.price_at_order_time for line in order.order_items] == [Decimal("12.00")]
    bot.check_snapshot()


async def test_two_orders_get_consecutive_numbers(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_asap")
    await snacks_in_cart(bot, "2")
    await bot.say("done")
    await bot.tap("when_asap")

    assert [o.order_number for o in await bot.orders()] == [1, 2]
    bot.check_snapshot()


# ── choose a time ──

async def test_choose_a_time_lists_free_slots(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("when_choose")

    assert out == [{
        "to": PHONE, "kind": "list", "text": SLOT_BODY,
        "button": "See times", "section": "Pickup times",
        "rows": [
            row("10:15–10:30 AM", "1015"), row("10:30–10:45 AM", "1030"),
            row("10:45–11:00 AM", "1045"), row("11:00–11:15 AM", "1100"),
            row("11:15–11:30 AM", "1115"), row("11:30–11:45 AM", "1130"),
            row("11:45 AM–12:00 PM", "1145"), row("12:00–12:15 PM", "1200"),
            {"id": "slots_after_1200", "title": "Later times", "description": "After 12:00 PM"},
        ],
    }]
    assert (await bot.state()).current_step == "awaiting_slot_choice"
    bot.check_snapshot()


async def test_more_times_and_earlier_times(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")
    out = await bot.tap("slots_after_1200", kind="list")

    rows = out[0]["rows"]
    assert [r["id"] for r in rows] == ["slots_before_1215", "slot_1215", "slot_1230", "slot_1245", "slot_1300",
                                       "slot_1315", "slot_1330", "slot_1345", "slot_1400", "slots_after_1400"]
    assert rows[0] == {"id": "slots_before_1215", "title": "Earlier times", "description": "Before 12:15 PM"}
    back = await bot.tap("slots_before_1215", kind="list")
    assert back[0]["rows"][0]["id"] == "slot_1015"

    for _ in range(3):
        last = await bot.tap(bot.outbox[-1]["rows"][-1]["id"], kind="list")
    assert last[0]["rows"][-1]["id"] == "slot_1645"     # last slot of the day, no "Later times"
    bot.check_snapshot()


async def test_full_slot_is_shown_full_and_not_offered(bot, campus):
    await bot.fill_slot(c.ALPHA, "10:30", "10:45", c.snack_id(5), n=3)
    await bot.fill_slot(c.ALPHA, "10:15", "10:30", c.snack_id(5), n=1)
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("when_choose")

    assert out[0]["text"] == SLOT_BODY
    rows = out[0]["rows"]
    assert rows[0] == row("10:15–10:30 AM", "1015", "🟡 2 left")
    assert "slot_1030" not in [r["id"] for r in rows]
    bot.check_snapshot()


async def test_tapping_a_listed_time_books_it(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")
    out = await bot.tap("slot_1130", kind="list")

    total = calculate_checkout_amount(Decimal("23.00"))
    assert out[0]["text"] == pay_text(1, "11:30–11:45 AM", total, 1)
    bot.check_snapshot()


async def test_a_time_that_filled_up_after_listing_becomes_a_request(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")
    await bot.fill_slot(c.ALPHA, "10:15", "10:30", c.snack_id(5), n=3)   # three others took it meanwhile
    out = await bot.tap("slot_1015", kind="list")

    assert out[0]["text"] == "10:15 AM is full. Asked Alpha Cafe to fit you in. Answer within 2 min."
    order = await bot.last_order()
    assert order.status == OrderStatus.pending_vendor
    assert bot.razorpay.links == []
    assert (await bot.state()).current_step == "awaiting_vendor_decision"
    bot.check_snapshot()


# ── typed times (bug #3) ──

async def test_typed_times_book_the_slot_they_fall_in(bot, campus):
    total = calculate_checkout_amount(Decimal("23.00"))
    for n, typed, pickup in ((1, "1:15", "1:15–1:30 PM"), (2, "13:20", "1:15–1:30 PM"),
                             (3, "2 pm", "2:00–2:15 PM")):
        await snacks_in_cart(bot)
        await bot.say("done")
        out = await bot.say(typed)       # typed right at the ASAP / Pick a time buttons
        assert out[0]["text"] == pay_text(n, pickup, total, n), typed
    bot.check_snapshot()


async def test_typed_time_that_is_full_or_closed_offers_the_nearest_free_times(bot, campus):
    await bot.fill_slot(c.ALPHA, "10:30", "10:45", c.snack_id(5), n=3)
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")

    out = await bot.say("10:35")
    assert out == [{"to": PHONE, "kind": "buttons",
                    "text": "10:35 AM isn't free. Closest: 10:45 AM, 10:15 AM.",
                    "buttons": [{"id": "slot_1045", "title": "10:45 AM"},
                                {"id": "slot_1015", "title": "10:15 AM"},
                                {"id": "when_choose", "title": "See all times"}]}]
    out = await bot.say("7:30 pm")       # after closing
    assert out[0]["text"] == "7:30 PM isn't free. Closest: 4:45 PM, 4:30 PM."
    out = await bot.tap("slot_1645")
    assert out[0]["text"].startswith("Order #4 accepted · Pickup 4:45–5:00 PM")   # #1-#3 filled 10:30
    bot.check_snapshot()


async def test_typed_numbers_are_never_list_rows(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.say("1")
    assert out == [{"to": PHONE, "kind": "buttons", "text": UNKNOWN, "buttons": [MENU_BUTTON]}]
    await bot.tap("when_choose")
    out = await bot.say("2")
    assert out == [{"to": PHONE, "kind": "buttons", "text": UNKNOWN, "buttons": [MENU_BUTTON]}]
    assert await bot.orders() == []
    bot.check_snapshot()


# ── requests ──

async def test_auto_accept_paused_every_order_is_a_request(bot, campus):
    await bot.say("hi", "browse", "1", "2", "1", "1", "3")     # Beta Pizza, Farmhouse, no topping
    out = await bot.say("done")
    assert out[0]["buttons"][0]["title"] == "⚡ ASAP · 10:15 AM"
    out = await bot.tap("when_asap")

    assert out[0]["text"] == "Beta Pizza is confirming orders by hand. Answer within 2 min."
    assert (await bot.last_order()).status == OrderStatus.pending_vendor
    out = await bot.say("hello?")
    assert out[0]["text"] == "Order #1 is with Beta Pizza. Answer within 2 min.\nType cancel to withdraw it."
    bot.check_snapshot()


async def test_item_cap_turns_the_order_into_a_request(bot, campus):
    await bot.say("hi", "browse", "1", "1", "1", "2 x2")      # Tea: at most 1 per slot
    await bot.say("done")
    out = await bot.tap("when_choose")
    assert out == [{"to": PHONE, "kind": "buttons",
                    "text": "Every time at Alpha Cafe is full for this order.\nTap ASAP to ask the shop to fit you in.",
                    "buttons": [{"id": "when_asap", "title": "⚡ ASAP · 10:15 AM"}]}]
    out = await bot.tap("when_asap")
    assert out[0]["text"] == "10:15 AM is full. Asked Alpha Cafe to fit you in. Answer within 2 min."
    bot.check_snapshot()


# ── closed, failures ──

async def test_shop_closing_while_the_student_chooses(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    async with bot.session_factory() as s:
        from app.models import Shop
        (await s.get(Shop, c.ALPHA)).is_accepting_orders = False
        await s.commit()
    out = await bot.tap("when_asap")

    assert out == [{"to": PHONE, "kind": "buttons", "text": "Alpha Cafe is closed.", "buttons": [MENU_BUTTON]}]
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_payment_link_failure_is_honest_and_the_cart_stays(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    bot.razorpay.fail_links = True
    out = await bot.tap("when_asap")

    assert out == [{"to": PHONE, "kind": "buttons",
                    "text": "Couldn't create the payment link, so the order wasn't placed. Not charged.",
                    "buttons": [{"id": "when_choose", "title": "⏰ Pick a time"}]}]
    [order] = await bot.orders()
    assert (order.status, order.cancel_reason) == (OrderStatus.cancelled, "payment_link_failed")
    assert (await bot.state()).current_step == "awaiting_pickup_choice"

    bot.razorpay.fail_links = False
    await bot.say("done")
    out = await bot.tap("when_asap")
    assert out[0]["text"].startswith("Order #2 accepted · Pickup 10:15–10:30 AM")   # the spot was freed
    bot.check_snapshot()


async def test_unexpected_error_sends_fallback_message(bot, campus, monkeypatch):
    def broken_checkout(item_total):
        raise ValueError("boom")

    patch_everywhere(monkeypatch, payment_module.calculate_checkout_amount, broken_checkout)
    await snacks_in_cart(bot)
    out = await bot.say("done")         # the cart total needs the checkout amount

    assert out == [{"to": PHONE, "kind": "buttons", "text": "Something broke on our side. Tap Menu to start again.",
                    "buttons": [MENU_BUTTON]}]
    bot.check_snapshot()
