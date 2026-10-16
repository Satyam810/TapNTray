"""
Replay tests: "hi" mid-flow, session staleness, finished sessions, duplicate states, cancel.

Changed in Task 9 (pickup slots v2):
- test_completed_or_unknown_step_handling: an unknown or retired step (e.g. the removed
  "awaiting_mode") used to get no reply at all (bug #12); it now restarts with the welcome.
- test_cancel_latest_active_order_mid_flow / test_cancel_scheduled_order_refunds_ninety_percent ->
  the accept-first cancel rules: unpaid -> cancelled, nothing charged
  (test_cancel_an_unpaid_order); paid and before "slot start - prep lead" -> 100% refund
  (test_order_lifecycle.py::test_e_student_cancels_before_prep); later -> refused
  (test_cancel_after_preparation_started_is_refused). Cancel also resets the conversation (bug #10).
New: test_invalid_input_keeps_the_session_alive (bug #1), test_number_with_plus_finds_the_same_session
(bug #2 / #10, phone numbers normalised once).
"""
import datetime as dt

from app.models import ConversationState, OrderStatus
from tests.bot.harness import PHONE

WELCOME_START = "Welcome to Tap N Tray!\n\nSelect an Area by replying with its number:"


async def test_hi_mid_flow_clears_selection_and_cart(bot, campus):
    await bot.say("hi", "1", "1", "1", "2", "1 x2")
    assert (await bot.state()).cart_json["items"]

    await bot.say("Menu")
    assert bot.last_text().startswith(WELCOME_START)
    state = await bot.state()
    assert state.current_step == "awaiting_area"
    assert state.cart_json == {}
    assert (state.selected_area_id, state.selected_sub_area_id, state.selected_shop_id,
            state.selected_category_id) == (None, None, None, None)
    bot.check_snapshot()


async def test_state_older_than_staleness_window_restarts(bot, campus):
    await bot.say("hi")
    await bot.set_state_age(minutes=16)
    await bot.say("1")

    assert bot.last_text().startswith(WELCOME_START)
    assert (await bot.state()).current_step == "awaiting_area"
    bot.check_snapshot()


async def test_state_inside_staleness_window_continues(bot, campus):
    await bot.say("hi")
    await bot.set_state_age(minutes=14)
    await bot.say("1")

    assert bot.last_text().startswith("Great! Select a Block/Sub-Area in North Campus")
    state = await bot.state()
    assert state.current_step == "awaiting_sub_area"
    assert state.updated_at.replace(tzinfo=dt.timezone.utc) == bot.now.astimezone(dt.timezone.utc)
    bot.check_snapshot()


async def test_invalid_input_keeps_the_session_alive(bot, campus):
    """Bug #1: mistyping used to leave updated_at untouched, so the session expired mid-conversation."""
    await bot.say("hi")
    await bot.set_state_age(minutes=14)
    await bot.say("not a number")          # invalid, but it is activity

    state = await bot.state()
    assert state.updated_at.replace(tzinfo=dt.timezone.utc) == bot.now.astimezone(dt.timezone.utc)
    bot.set_now(bot.now + dt.timedelta(minutes=14))
    out = await bot.say("1")               # 28 min after "hi", 14 after the last message: still going
    assert out[0]["text"].startswith("Great! Select a Block/Sub-Area in North Campus")
    bot.check_snapshot()


async def test_completed_or_unknown_step_handling(bot, campus):
    await bot.add(ConversationState(phone_number=PHONE, current_step="completed", cart_json={},
                                    updated_at=bot.now.astimezone(dt.timezone.utc)))
    await bot.say("2")
    assert bot.last_text().startswith(WELCOME_START)

    for retired in ("awaiting_mode", "awaiting_slot_selection", "some_unknown_step"):
        async with bot.session_factory() as s:
            st = await s.get(ConversationState, PHONE)
            st.current_step = retired
            await s.commit()
        out = await bot.say("2")
        assert out[0]["text"].startswith(WELCOME_START), retired
        assert (await bot.state()).current_step == "awaiting_area"
    bot.check_snapshot()


async def test_hi_merges_duplicate_state_rows_for_same_number(bot, campus):
    now = bot.now.astimezone(dt.timezone.utc)
    await bot.add(
        ConversationState(phone_number=PHONE, current_step="awaiting_area", cart_json={},
                          updated_at=now - dt.timedelta(minutes=1)),
        ConversationState(phone_number=f"+{PHONE}", current_step="awaiting_shop", cart_json={},
                          updated_at=now - dt.timedelta(minutes=2)),
    )
    await bot.say("hi")

    states = await bot.all_states()
    assert [(s.phone_number, s.current_step) for s in states] == [(PHONE, "awaiting_area")]
    bot.check_snapshot()


async def test_number_with_plus_finds_the_same_session(bot, campus):
    await bot.add(ConversationState(phone_number=f"+{PHONE}", current_step="awaiting_area", cart_json={},
                                    updated_at=bot.now.astimezone(dt.timezone.utc)))
    out = await bot.say("1")

    assert out[0]["text"].startswith("Great! Select a Block/Sub-Area in North Campus")
    bot.check_snapshot()


async def test_cancel_without_active_order(bot, campus):
    await bot.say("cancel")

    assert bot.last_text() == "You do not have any active orders to cancel. Reply 'hi' to start a new order."
    bot.check_snapshot()


async def test_cancel_an_unpaid_order(bot, campus):
    await bot.say("hi", "1", "1", "1", "2", "1", "done")
    await bot.tap("when_asap")
    out = await bot.say("Cancel Order")

    assert out == [{"to": PHONE, "kind": "text", "text": "Order #1 is cancelled. Nothing was charged."}]
    [order] = await bot.orders()
    assert (order.status, order.cancel_reason) == (OrderStatus.cancelled, "student_cancelled")
    assert bot.razorpay.cancelled == [order.razorpay_payment_link_id]
    assert bot.razorpay.refunds == []
    assert await bot.state() is None          # the conversation starts fresh afterwards (bug #10)
    bot.check_snapshot()


async def test_cancel_a_request_while_waiting(bot, campus):
    await bot.say("hi", "1", "1", "2", "1", "1", "3", "done")    # Beta Pizza: every order is a request
    await bot.tap("when_asap")
    out = await bot.say("cancel")

    assert out[0]["text"] == "Order #1 is cancelled. Nothing was charged."
    assert (await bot.last_order()).status == OrderStatus.cancelled
    bot.check_snapshot()


async def test_cancel_after_preparation_started_is_refused(bot, campus):
    await bot.say("hi", "1", "1", "1", "2", "1", "done")
    await bot.tap("when_asap")
    order = await bot.last_order()
    await bot.pay(order)
    bot.set_now(bot.now + dt.timedelta(minutes=6))       # 10:06: cancellations closed at 10:05
    out = await bot.say("cancel")

    assert out[0]["text"] == ("Sorry, order #1 can't be cancelled now because Alpha Cafe has started preparing it. "
                              "Cancellations closed at 10:05 AM. Please pick it up by 10:50 AM.")
    assert (await bot.last_order()).status == OrderStatus.confirmed
    assert bot.razorpay.refunds == []
    bot.check_snapshot()
