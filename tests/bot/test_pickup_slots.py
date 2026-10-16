"""
Replay tests: checkout with a pickup time (docs/plans/pickup-slots-v2.md, Task 9).

After "done": buttons ⚡ ASAP / ⏰ Choose a time. A slot with room at a shop with auto-accept on
is accepted at once and the student has 2 minutes to pay; otherwise the order goes to the shop
as a request. Frozen at Thursday 15 Jan 2026, 10:00 IST: Alpha Cafe (3 orders per 15-min slot,
10-min prep lead) can do 10:15 AM first.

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
"""
from datetime import timedelta, timezone
from decimal import Decimal

import app.services.payment as payment_module
from app.models import OrderStatus
from app.services.payment import calculate_checkout_amount
from tests.bot import campus as c
from tests.bot.harness import PHONE, patch_everywhere

LEGEND = "🟢 Available · 🟡 Few left · 🔴 Full (can't be picked)"


async def snacks_in_cart(bot, *picks: str):
    await bot.say("hi", "1", "1", "1", "2", *(picks or ("1 x2",)))


def pay_text(n: int, start: str, end: str, total: Decimal, link: int) -> str:
    return f"Order #{n} accepted · Pickup {start}–{end} · Pay ₹{total:.2f} within 2 minutes: https://rzp.io/i/fake{link}"


def row(start: str, end: str, hhmm: str, description: str = "🟢 Available") -> dict:
    return {"id": f"slot_{hhmm}", "title": f"{start}–{end}", "description": description}


# ── after the cart ──

async def test_done_offers_asap_and_choose_a_time(bot, campus):
    await snacks_in_cart(bot)
    out = await bot.say("done")

    assert out == [{
        "to": PHONE, "kind": "buttons",
        "text": ("Your order from Alpha Cafe:\n2 x Snack 01 - Rs. 23.00\nItems total: Rs. 23.00\n\n"
                 "⚡ ASAP: ready by 10:15 AM\n⏰ Or choose a later pickup time."),
        "buttons": [{"id": "when_asap", "title": "⚡ ASAP"}, {"id": "when_choose", "title": "⏰ Choose a time"}],
    }]
    assert (await bot.state()).current_step == "awaiting_pickup_choice"
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_asap_with_room_is_accepted_with_a_two_minute_pay_link(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("when_asap")

    total = calculate_checkout_amount(Decimal("23.00"))
    assert out == [{"to": PHONE, "kind": "text", "text": pay_text(1, "10:15 AM", "10:30 AM", total, 1)}]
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

    assert "2 x Snack 01 - Rs. 24.00\nItems total: Rs. 24.00" in out[0]["text"]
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
        "to": PHONE, "kind": "list",
        "text": f"Pickup times at Alpha Cafe today:\n{LEGEND}\nOr type a time, like 1:15 pm.",
        "button": "See times", "section": "Pickup times",
        "rows": [
            row("10:15 AM", "10:30 AM", "1015"), row("10:30 AM", "10:45 AM", "1030"),
            row("10:45 AM", "11:00 AM", "1045"), row("11:00 AM", "11:15 AM", "1100"),
            row("11:15 AM", "11:30 AM", "1115"), row("11:30 AM", "11:45 AM", "1130"),
            row("11:45 AM", "12:00 PM", "1145"), row("12:00 PM", "12:15 PM", "1200"),
            {"id": "slots_after_1200", "title": "More times", "description": "After 12:00 PM"},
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
    assert last[0]["rows"][-1]["id"] == "slot_1645"     # last slot of the day, no "More times"
    bot.check_snapshot()


async def test_full_slot_is_shown_full_and_not_offered(bot, campus):
    await bot.fill_slot(c.ALPHA, "10:30", "10:45", c.snack_id(5), n=3)
    await bot.fill_slot(c.ALPHA, "10:15", "10:30", c.snack_id(5), n=1)
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.tap("when_choose")

    assert out[0]["text"] == (f"Pickup times at Alpha Cafe today:\n{LEGEND}\n🔴 Full now: 10:30 AM\n"
                              "Or type a time, like 1:15 pm.")
    rows = out[0]["rows"]
    assert rows[0] == row("10:15 AM", "10:30 AM", "1015", "🟡 Only 2 left")
    assert "slot_1030" not in [r["id"] for r in rows]
    bot.check_snapshot()


async def test_tapping_a_listed_time_books_it(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")
    out = await bot.tap("slot_1130", kind="list")

    total = calculate_checkout_amount(Decimal("23.00"))
    assert out[0]["text"] == pay_text(1, "11:30 AM", "11:45 AM", total, 1)
    bot.check_snapshot()


async def test_a_time_that_filled_up_after_listing_becomes_a_request(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")
    await bot.fill_slot(c.ALPHA, "10:15", "10:30", c.snack_id(5), n=3)   # three others took it meanwhile
    out = await bot.tap("slot_1015", kind="list")

    assert out[0]["text"] == ("This slot's limit is full. We've sent your order to the shop for approval "
                              "— please wait up to 2 minutes.")
    order = await bot.last_order()
    assert order.status == OrderStatus.pending_vendor
    assert bot.razorpay.links == []
    assert (await bot.state()).current_step == "awaiting_vendor_decision"
    bot.check_snapshot()


# ── typed times (bug #3) ──

async def test_typed_times_book_the_slot_they_fall_in(bot, campus):
    total = calculate_checkout_amount(Decimal("23.00"))
    for n, typed, start, end in ((1, "1:15", "1:15 PM", "1:30 PM"), (2, "13:20", "1:15 PM", "1:30 PM"),
                                 (3, "2 pm", "2:00 PM", "2:15 PM")):
        await snacks_in_cart(bot)
        await bot.say("done")
        out = await bot.say(typed)       # typed right at the ASAP / Choose a time buttons
        assert out[0]["text"] == pay_text(n, start, end, total, n), typed
    bot.check_snapshot()


async def test_typed_time_that_is_full_or_closed_offers_the_nearest_free_times(bot, campus):
    await bot.fill_slot(c.ALPHA, "10:30", "10:45", c.snack_id(5), n=3)
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_choose")

    out = await bot.say("10:35")
    assert out == [{"to": PHONE, "kind": "buttons",
                    "text": "10:35 AM isn't available. The closest free times are 10:45 AM and 10:15 AM.",
                    "buttons": [{"id": "slot_1045", "title": "Book 10:45 AM"},
                                {"id": "slot_1015", "title": "Book 10:15 AM"},
                                {"id": "when_choose", "title": "See all times"}]}]
    out = await bot.say("7:30 pm")       # after closing
    assert out[0]["text"] == "7:30 PM isn't available. The closest free times are 4:45 PM and 4:30 PM."
    out = await bot.tap("slot_1645")
    assert out[0]["text"].startswith("Order #4 accepted · Pickup 4:45 PM–5:00 PM")   # #1-#3 filled 10:30
    bot.check_snapshot()


async def test_typed_numbers_are_never_list_rows(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    out = await bot.say("1")
    assert out[0]["kind"] == "buttons"
    assert out[0]["text"] == ("Please tap ⚡ ASAP or ⏰ Choose a time, or type a pickup time like 1:15 pm.")
    await bot.tap("when_choose")
    out = await bot.say("2")
    assert [m["kind"] for m in out] == ["text", "list"]
    assert out[0]["text"] == "Please tap a time from the list, or type one like 1:15 pm."
    assert await bot.orders() == []
    bot.check_snapshot()


# ── requests ──

async def test_auto_accept_paused_every_order_is_a_request(bot, campus):
    await bot.say("hi", "1", "1", "2", "1", "1", "3")     # Beta Pizza, Farmhouse, no topping
    out = await bot.say("done")
    assert "⚡ ASAP: ready by 10:15 AM, if the shop approves" in out[0]["text"]
    out = await bot.tap("when_asap")

    assert out[0]["text"] == ("Beta Pizza is approving orders by hand right now. We've sent your order for "
                              "approval — please wait up to 2 minutes.")
    assert (await bot.last_order()).status == OrderStatus.pending_vendor
    out = await bot.say("hello?")
    assert out[0]["text"] == ("Your order #1 is waiting for Beta Pizza to accept it. You'll hear back within "
                              "2 minutes. Reply 'cancel' to withdraw it.")
    bot.check_snapshot()


async def test_item_cap_turns_the_order_into_a_request(bot, campus):
    await bot.say("hi", "1", "1", "1", "1", "2 x2")      # Tea: at most 1 per slot
    out = await bot.say("done")
    assert "⚡ ASAP: ready by 10:15 AM, if the shop approves" in out[0]["text"]
    out = await bot.tap("when_choose")
    assert out[0]["kind"] == "buttons"
    assert out[0]["text"].startswith("All pickup times at Alpha Cafe today are full for this order.")
    out = await bot.tap("when_asap")
    assert out[0]["text"].startswith("This slot's limit is full.")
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

    assert out[0]["text"] == "Alpha Cafe isn't taking online orders right now. Reply 'hi' to choose another shop."
    assert await bot.orders() == []
    bot.check_snapshot()


async def test_payment_link_failure_is_honest_and_the_cart_stays(bot, campus):
    await snacks_in_cart(bot)
    await bot.say("done")
    bot.razorpay.fail_links = True
    out = await bot.tap("when_asap")

    assert out[0]["text"] == ("We couldn't create the payment link, so the order was not placed and nothing was "
                              "charged. Your cart is still here: reply 'done' to try again.")
    [order] = await bot.orders()
    assert (order.status, order.cancel_reason) == (OrderStatus.cancelled, "payment_link_failed")
    assert (await bot.state()).current_step == "awaiting_pickup_choice"

    bot.razorpay.fail_links = False
    await bot.say("done")
    out = await bot.tap("when_asap")
    assert out[0]["text"].startswith("Order #2 accepted · Pickup 10:15 AM–10:30 AM")   # the spot was freed
    bot.check_snapshot()


async def test_unexpected_error_sends_fallback_message(bot, campus, monkeypatch):
    def broken_checkout(item_total):
        raise ValueError("boom")

    patch_everywhere(monkeypatch, payment_module.calculate_checkout_amount, broken_checkout)
    await snacks_in_cart(bot)
    await bot.say("done")
    await bot.tap("when_asap")

    assert bot.last_text() == (
        "Sorry, an unexpected error occurred while processing your selection. "
        "Please reply to try again, or reply 'hi' to restart."
    )
    bot.check_snapshot()
