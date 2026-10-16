"""
Replay tests: the order status line and "already paid" (docs/plans/pickup-slots-v2.md Task 10).

Once an order is placed the conversation is closed, so whatever the student sends next gets the
main menu. The first line of that one message is the real status of their latest active order
for today:
- requested, waiting for the shop: "Order #12 · Waiting for {shop} to confirm"
- accepted, unpaid:                "Order #12 · Pay ₹120 within 2 min: {link}" (time left, rounded up)
- paid, or being prepared:         "Order #12 · Confirmed for 1:15 PM"
- ready:                           "Order #12 is ready. Show QR: {link}"
Finished, cancelled, expired and other days' orders show no line.

A second payment for a paid order is refunded with "Already paid ✓" on top (P6); the same
payment reported twice sends nothing the second time.
"""
import datetime as dt

from sqlalchemy import select, update

from app.bot import messages
from app.models import Order, OrderStatus, PaymentRefund
from tests.bot.harness import PHONE

MENU_LINE = "What would you like to do?"


async def accepted_order(bot):
    await bot.say("hi", "browse", "1", "2", "1 x2", "done")
    await bot.tap("when_asap")
    return await bot.last_order()


async def test_status_follows_the_order_from_unpaid_to_ready_then_disappears(bot, campus):
    order = await accepted_order(bot)
    total = (await bot.order(order.id)).checkout_amount
    out = await bot.say("hi")
    assert out[0]["text"] == f"Order #1 · Pay ₹{total} within 2 min: https://rzp.io/i/fake1\n{MENU_LINE}"
    bot.set_now(bot.now + dt.timedelta(seconds=75))
    await bot.say("hi")
    assert bot.last_text().startswith("Order #1 · Pay ₹23.56 within 1 min:")   # what is left, not 2 min

    await bot.pay(order)
    out = await bot.say("hi")
    assert out == [{"to": PHONE, "kind": "buttons", "text": f"Order #1 · Confirmed for 10:15 AM\n{MENU_LINE}",
                    "buttons": [{"id": "browse", "title": "Browse"}, {"id": "search", "title": "Search"},
                                {"id": "reorder", "title": "Reorder"}]}]

    await bot.vendor("start-preparing", order)
    await bot.say("hi")
    assert bot.last_text() == f"Order #1 · Confirmed for 10:15 AM\n{MENU_LINE}"

    await bot.vendor("mark-ready", order)
    await bot.say("hi")
    assert bot.last_text() == (f"Order #1 is ready. Show QR: https://tapntray.onrender.com/orders/receipt/{order.id}"
                               f"\n{MENU_LINE}")

    await bot.vendor("mark-picked-up", order)
    await bot.say("hi")
    assert bot.last_text() == MENU_LINE
    bot.check_snapshot()


async def test_status_of_a_request_waiting_for_the_shop(bot, campus):
    await bot.say("hi", "browse", "2", "1", "1", "3", "done")   # Beta Pizza: every order is a request
    await bot.tap("when_asap")
    await bot.say("hi")

    assert bot.last_text() == f"Order #1 · Waiting for Beta Pizza to confirm\n{MENU_LINE}"
    order = await bot.last_order()
    await bot.vendor("accept", order)   # the pay link still reaches the student
    assert bot.outbox[-1]["text"].startswith("Order #1 accepted · Pickup")
    await bot.say("hi")
    assert bot.last_text().startswith("Order #1 · Pay ₹")
    bot.check_snapshot()


async def test_no_status_once_the_order_is_dropped_or_cancelled(bot, campus):
    await accepted_order(bot)
    await bot.say("cancel")
    await bot.say("hi")
    assert bot.last_text() == MENU_LINE

    await accepted_order(bot)
    bot.set_now(bot.now.replace(minute=2, second=30))   # the 2-minute pay window has passed
    await bot.say("hi")
    assert bot.last_text() == MENU_LINE                  # not payable, even before the job drops it
    await bot.run_job("expire_unpaid")
    await bot.say("hi")
    assert bot.last_text() == MENU_LINE
    bot.check_snapshot()


async def test_no_status_for_an_order_on_another_day(bot, campus):
    order = await accepted_order(bot)
    await bot.pay(order)
    async with bot.session_factory() as s:   # pretend it was yesterday's order, never picked up
        await s.execute(update(Order).where(Order.id == order.id).values(
            ready_by=order.ready_by - dt.timedelta(days=1)))
        await s.commit()
    await bot.say("hi")

    assert bot.last_text() == MENU_LINE
    bot.check_snapshot()


async def test_already_paid_end_to_end(bot, campus):
    order = await accepted_order(bot)
    await bot.pay(order)
    assert bot.last_text().startswith("Paid ✓ Order #1 confirmed for 10:15 AM.")

    before = len(bot.outbox)
    await bot.pay(order)                               # Razorpay sends the same event again
    await bot.pay(order, event_id="evt_retry")         # the same payment in another event
    assert len(bot.outbox) == before                   # nothing sent, nothing refunded

    await bot.pay(order, payment_id="pay_2")           # the student paid a second time
    assert bot.last_text().startswith("Already paid ✓ Order #1 · 10:15 AM\n")
    assert "extra payment refund started" in bot.last_text()
    async with bot.session_factory() as s:
        refunds = (await s.execute(select(PaymentRefund))).scalars().all()
    assert [(r.razorpay_payment_id, r.amount) for r in refunds] == [("pay_2", (await bot.order(order.id)).checkout_amount)]
    assert (await bot.order(order.id)).status == OrderStatus.confirmed

    await bot.say("where is my order")   # any text: the conversation closed when the pay link went out
    assert bot.last_text() == f"Order #1 · Confirmed for 10:15 AM\n{MENU_LINE}"
    bot.check_snapshot()


def test_status_lines_without_optional_parts():
    assert messages.status_confirmed(7, None) == "Order #7 · Confirmed"
    assert messages.status_pay(7, 120, 2, None) == "Order #7 · Pay ₹120 within 2 min with the link above"
    assert messages.already_paid(7, None) == "Already paid ✓ Order #7"
