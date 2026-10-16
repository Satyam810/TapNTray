"""
Whole orders replayed end to end (student, shop, Razorpay, background jobs), accept first, then
pay. These transcripts are the sample conversations reviewed for wording:
  (a) ASAP, accepted at once, paid, reminder, ready
  (b) choose a time
  (c) slot limit full -> request -> shop accepts -> paid
  (d) request -> shop doesn't answer in 2 minutes -> free times offered -> booked
  (d2) request -> shop rejects -> "Other shops"
  (e) student cancels before preparation -> full refund
  (f) pays too late -> order not placed, full refund
Frozen at Thursday 15 Jan 2026, 10:00 IST; Alpha Cafe does 3 orders per 15-minute slot.
"""
import datetime as dt
from decimal import Decimal

from app.models import OrderStatus, PaymentRefund
from app.services.payment import calculate_checkout_amount
from tests.bot import campus as c

TOTAL = calculate_checkout_amount(Decimal("23.00"))   # 2 x Snack 01


async def cart_and_done(bot):
    await bot.say("hi", "1", "1", "1", "2", "1 x2", "done")


async def a_request_for_10_15(bot):
    """10:15 fills up between the list and the tap, so the order goes to the shop."""
    await cart_and_done(bot)
    await bot.tap("when_choose")
    await bot.fill_slot(c.ALPHA, "10:15", "10:30", c.snack_id(5), n=3)
    await bot.tap("slot_1015", kind="list")
    return await bot.last_order()


async def test_a_asap_accepted_paid_reminded_ready(bot, campus):
    await cart_and_done(bot)
    await bot.tap("when_asap")
    order = await bot.last_order()
    await bot.pay(order)
    assert bot.last_text() == "Payment received. Order #1 is confirmed for 10:15 AM. We'll message you when it's ready."

    bot.set_now(bot.now.replace(minute=5))
    assert await bot.run_job("send_reminders") == 1
    assert bot.last_text() == "Reminder: order #1 from Alpha Cafe will be ready at 10:15 AM. Please pick up by 10:50 AM."
    assert await bot.run_job("send_reminders") == 0

    await bot.vendor("mark-ready", order)
    assert bot.last_text().startswith("Your order #1 is ready! Please pick up by 10:50 AM.\n"
                                      "Show this QR code at the counter:\n")
    assert (await bot.order(order.id)).status == OrderStatus.ready
    bot.check_snapshot()


async def test_b_choose_a_time(bot, campus):
    await cart_and_done(bot)
    await bot.tap("when_choose")
    await bot.tap("slot_1130", kind="list")
    order = await bot.last_order()
    await bot.pay(order)

    assert bot.last_text() == "Payment received. Order #1 is confirmed for 11:30 AM. We'll message you when it's ready."
    bot.check_snapshot()


async def test_c_limit_full_request_accepted_by_the_shop(bot, campus):
    order = await a_request_for_10_15(bot)
    assert bot.last_text() == ("This slot's limit is full. We've sent your order to the shop for approval "
                               "— please wait up to 2 minutes.")

    resp = await bot.vendor("accept", order)

    assert resp["status"] == 200
    # orders #1-#3 are the three other students who filled 10:15 first
    assert bot.last_text() == (f"Order #4 accepted · Pickup 10:15 AM–10:30 AM · Pay ₹{TOTAL:.2f} within 2 minutes: "
                               "https://rzp.io/i/fake1")
    assert await bot.state() is None
    await bot.pay(order)
    assert (await bot.order(order.id)).status == OrderStatus.confirmed
    bot.check_snapshot()


async def test_d_request_not_answered_then_a_free_time_is_booked(bot, campus):
    order = await a_request_for_10_15(bot)
    bot.set_now(bot.now + dt.timedelta(minutes=2, seconds=1))

    assert await bot.run_job("expire_requests") == 1

    message = bot.outbox[-1]
    assert message == {
        "to": order.phone_number, "kind": "buttons",
        "text": "The shop couldn't take this order. Nothing was charged.\nFree times now: 10:30 AM, 10:45 AM.",
        "buttons": [{"id": "slot_1030", "title": "Book 10:30 AM"}, {"id": "slot_1045", "title": "Book 10:45 AM"},
                    {"id": "other_shops", "title": "Other shops"}],
    }
    assert (await bot.order(order.id)).status == OrderStatus.vendor_expired
    await bot.tap("slot_1030")
    assert bot.last_text().startswith(f"Order #5 accepted · Pickup 10:30 AM–10:45 AM · Pay ₹{TOTAL:.2f}")
    bot.check_snapshot()


async def test_d2_request_rejected_then_other_shops(bot, campus):
    order = await a_request_for_10_15(bot)
    await bot.vendor("reject", order)

    assert bot.outbox[-1]["kind"] == "buttons"
    assert bot.outbox[-1]["text"].startswith("The shop couldn't take this order. Nothing was charged.")
    out = await bot.tap("other_shops")
    assert out[0]["text"] == ("Select a shop in Block A:\n\n1. Alpha Cafe\n2. Beta Pizza\n"
                              "3. Closed Corner (closed)\n4. Delta Empty\n")
    state = await bot.state()
    assert (state.current_step, state.cart_json.get("items")) == ("awaiting_shop", {})
    bot.check_snapshot()


async def test_e_student_cancels_before_prep(bot, campus):
    await cart_and_done(bot)
    await bot.tap("when_asap")
    order = await bot.last_order()
    await bot.pay(order)
    bot.set_now(bot.now + dt.timedelta(minutes=1))           # 10:01, cancellations close at 10:05

    out = await bot.say("cancel")

    [refund] = bot.razorpay.refunds
    assert out[0]["text"] == (f"Order #1 is cancelled. A full refund of Rs. {TOTAL:.2f} has been started "
                              f"(refund ID {refund['id']}). It usually reaches your account in 5-7 working days.")
    assert (refund["payment_id"], refund["amount"]) == ("pay_1", TOTAL)
    assert (await bot.order(order.id)).status == OrderStatus.cancelled
    async with bot.session_factory() as s:
        row = (await s.execute(PaymentRefund.__table__.select())).one()
    assert (row.reason, row.status) == ("student_cancelled", "processed")
    bot.check_snapshot()


async def test_f_payment_too_late_is_refunded(bot, campus):
    await cart_and_done(bot)
    await bot.tap("when_asap")
    order = await bot.last_order()
    bot.set_now(bot.now + dt.timedelta(minutes=3))           # the 2 minutes ran out

    assert await bot.run_job("expire_unpaid") == 1
    assert bot.last_text() == ("You didn't pay for order #1 within 2 minutes, so it was not confirmed and the "
                               "10:15 AM pickup time was released. Nothing was charged. Reply 'hi' to order again.")
    await bot.pay(order)                                     # the payment still arrives

    [refund] = bot.razorpay.refunds
    assert bot.last_text() == (
        "Your payment for order #1 arrived after the payment time ran out, so the order was not placed. "
        f"A full refund of Rs. {TOTAL:.2f} has been started (refund ID {refund['id']}). "
        "It usually reaches your account in 5-7 working days. Reply 'hi' to order again.")
    assert (await bot.order(order.id)).status == OrderStatus.payment_expired
    bot.check_snapshot()
