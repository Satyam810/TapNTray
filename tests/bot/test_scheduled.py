"""Replay tests: scheduled ordering, slot lists, slot capacity and payment link creation."""
import datetime as dt
import uuid
from decimal import Decimal

import app.services.payment as payment_module
from app.models import Order, OrderItem, OrderStatus
from app.services.payment import calculate_checkout_amount
from tests.bot import campus as c
from tests.bot.harness import PHONE, ist, patch_everywhere


async def scheduled_snacks(bot):
    await bot.say("hi", "2", "1", "1", "1", "2")


async def test_scheduled_done_lists_todays_remaining_slots(bot, campus):
    await scheduled_snacks(bot)
    await bot.say("1 x2", "done")

    text = bot.last_text()
    assert text.startswith("Available pickup slots:\n\n--- Today (15 Jan) ---\n1. 10:30 AM - 11:00 AM\n")
    assert text.endswith(
        "13. 4:30 PM - 5:00 PM\n\nReply with slot # (e.g. '1'), or reply with a specific time (e.g. '1:15' or '13:15')."
    )
    state = await bot.state()
    assert state.current_step == "awaiting_slot_selection"
    slots = state.cart_json["open_slots_data"]
    assert len(slots) == 13
    assert slots[0] == {"date_str": "2026-01-15", "date_label": "Today", "slot_start": "10:30", "slot_end": "11:00"}
    bot.check_snapshot()


async def test_slot_pick_by_time_creates_order_awaiting_payment(bot, campus):
    await scheduled_snacks(bot)
    await bot.say("1 x2", "4", "done")
    await bot.say("whenever")   # no number at all
    assert bot.last_text().startswith(
        "Invalid slot choice. Please reply with a valid slot number or a time like '1:15' or '13:15':\n\n"
        "--- Today ---\n1. 10:30 AM - 11:00 AM\n"
    )
    # Leading number above the slot count is read as a time: 14:15 -> nearest start 14:00.
    out = await bot.say("14:15")

    item_total = Decimal("11.50") * 2 + Decimal("14.50")
    checkout = calculate_checkout_amount(item_total)
    assert out[0]["text"].startswith(f"Slot: 2:00 PM - 2:30 PM\nTotal: Rs. {checkout:.2f}\nPay to confirm: https://rzp.io/i/mock_")
    assert out[0]["text"].endswith("(expires in 3 mins)")

    [order] = await bot.orders()
    assert order.status == OrderStatus.scheduled_awaiting_payment
    assert order.phone_number == PHONE
    assert order.shop_id == c.ALPHA
    assert (order.scheduled_slot_start, order.scheduled_slot_end) == ("14:00", "14:30")
    assert order.scheduled_date.date() == dt.date(2026, 1, 15)
    assert order.checkout_amount == checkout
    assert order.razorpay_payment_link_id.startswith("plink_mock_")
    assert order.reminder_sent is False
    assert sorted((i.menu_item_id, i.qty, i.price_at_order_time) for i in order.order_items) == sorted([
        (c.snack_id(1), 2, Decimal("11.50")), (c.snack_id(4), 1, Decimal("14.50")),
    ])
    assert [a.action for a in order.audit_logs] == ["placed_scheduled"]
    assert await bot.state() is None
    bot.check_snapshot()


async def test_time_reply_starting_with_a_valid_slot_number_picks_that_slot(bot, campus):
    # Current behaviour (listed as a bug): "1:15" is read as slot #1, not as 1:15 PM.
    await scheduled_snacks(bot)
    await bot.say("1", "done", "1:15")

    [order] = await bot.orders()
    assert order.scheduled_slot_start == "10:30"
    bot.check_snapshot()


async def test_evening_shows_tomorrows_slots_and_pick_by_number(bot, campus):
    bot.set_now(ist(2026, 1, 15, 18, 0))
    await scheduled_snacks(bot)
    await bot.say("2", "done")
    assert bot.last_text().startswith("Available pickup slots:\n\n--- Tomorrow (16 Jan) ---\n1. 9:00 AM - 9:30 AM\n")
    assert len((await bot.state()).cart_json["open_slots_data"]) == 16
    await bot.say("1")

    [order] = await bot.orders()
    assert order.scheduled_date.date() == dt.date(2026, 1, 16)
    assert order.scheduled_slot_start == "09:00"
    bot.check_snapshot()


async def test_shop_without_open_slots_is_refused_for_scheduling(bot, campus):
    bot.set_now(ist(2026, 1, 15, 16, 50))
    await bot.say("hi", "2", "1", "1", "1")

    assert bot.last_text().startswith(
        "Sorry, Alpha Cafe has no open pickup slots available for scheduled orders today or tomorrow."
    )
    assert (await bot.state()).current_step == "awaiting_shop"
    bot.check_snapshot()


async def test_slot_capacity_full_for_requested_quantity(bot, campus):
    await bot.say("hi", "2", "1", "1", "1", "1")   # Beverages
    await bot.say("2 x2", "done")                   # Tea allows 1 per slot

    assert bot.last_text() == (
        "Sorry, all pickup slots are currently at full capacity for your selected items! "
        "You can reply 'hi' to start over or select another shop."
    )
    assert (await bot.state()).current_step == "awaiting_menu_selection"
    bot.check_snapshot()


async def test_existing_bookings_close_a_slot(bot, campus):
    booked = Order(
        id=uuid.uuid4(), student_reg_no="PLACEHOLDER_REG_NO", phone_number="910000000000", shop_id=c.ALPHA,
        status=OrderStatus.scheduled, order_number=1, pickup_token="tok",
        scheduled_date=dt.datetime(2026, 1, 15, tzinfo=dt.timezone.utc),
        scheduled_slot_start="10:30", scheduled_slot_end="11:00",
    )
    await bot.add(booked, OrderItem(order_id=booked.id, menu_item_id=c.TEA, qty=1,
                                    price_at_order_time=Decimal("15.00")))
    await bot.say("hi", "2", "1", "1", "1", "1", "2", "done")

    assert bot.last_text().startswith("Available pickup slots:\n\n--- Today (15 Jan) ---\n1. 11:00 AM - 11:30 AM\n")
    bot.check_snapshot()


async def test_payment_link_failure_keeps_state_and_creates_no_order(bot, campus, monkeypatch):
    async def failing_link(**kwargs):
        raise RuntimeError("razorpay down")

    patch_everywhere(monkeypatch, payment_module.create_razorpay_payment_link, failing_link)
    await scheduled_snacks(bot)
    await bot.say("1", "done", "2")

    assert bot.last_text() == "Your slot is saved but payment setup failed. Please reply 'hi' to try again."
    assert await bot.orders() == []
    assert (await bot.state()).current_step == "awaiting_slot_selection"
    bot.check_snapshot()


async def test_unexpected_error_sends_fallback_message(bot, campus, monkeypatch):
    def broken_checkout(item_total):
        raise ValueError("boom")

    patch_everywhere(monkeypatch, payment_module.calculate_checkout_amount, broken_checkout)
    await scheduled_snacks(bot)
    await bot.say("1", "done", "2")

    assert bot.last_text() == (
        "Sorry, an unexpected error occurred while processing your selection. "
        "Please reply to try again, or reply 'hi' to restart."
    )
    assert await bot.orders() == []
    assert (await bot.state()).current_step == "awaiting_slot_selection"
    bot.check_snapshot()
