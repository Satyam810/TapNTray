"""Replay tests: "hi" mid-flow, session staleness, finished sessions, duplicate states and the cancel keyword."""
import datetime as dt

from app.models import ConversationState, OrderStatus
from tests.bot.harness import PHONE

WELCOME_START = "Welcome to Tap N Tray!\n\nHow would you like to order today?"


async def test_hi_mid_flow_clears_selection_and_cart(bot, campus):
    await bot.say("hi", "1", "1", "1", "1", "2", "1 x2")
    assert (await bot.state()).cart_json["items"]

    await bot.say("Menu")
    assert bot.last_text().startswith(WELCOME_START)
    state = await bot.state()
    assert state.current_step == "awaiting_mode"
    assert state.cart_json == {}
    assert (state.selected_area_id, state.selected_sub_area_id, state.selected_shop_id,
            state.selected_category_id) == (None, None, None, None)
    bot.check_snapshot()


async def test_state_older_than_staleness_window_restarts(bot, campus):
    await bot.say("hi", "1")
    await bot.set_state_age(minutes=16)
    await bot.say("1")

    assert bot.last_text().startswith(WELCOME_START)
    assert (await bot.state()).current_step == "awaiting_mode"
    bot.check_snapshot()


async def test_state_inside_staleness_window_continues(bot, campus):
    await bot.say("hi", "1")
    await bot.set_state_age(minutes=14)
    await bot.say("1")

    assert bot.last_text().startswith("Great! Select a Block/Sub-Area in North Campus")
    state = await bot.state()
    assert state.current_step == "awaiting_sub_area"
    assert state.updated_at.replace(tzinfo=dt.timezone.utc) == bot.now.astimezone(dt.timezone.utc)
    bot.check_snapshot()


async def test_completed_or_unknown_step_handling(bot, campus):
    await bot.add(ConversationState(phone_number=PHONE, current_step="completed", cart_json={},
                                    updated_at=bot.now.astimezone(dt.timezone.utc)))
    await bot.say("2")
    assert bot.last_text().startswith(WELCOME_START)

    async with bot.session_factory() as s:
        st = await s.get(ConversationState, PHONE)
        st.current_step = "some_retired_step"
        await s.commit()
    out = await bot.say("2")
    assert out == []   # unknown steps are silently ignored today
    bot.check_snapshot()


async def test_hi_merges_duplicate_state_rows_for_same_number(bot, campus):
    now = bot.now.astimezone(dt.timezone.utc)
    await bot.add(
        ConversationState(phone_number=PHONE, current_step="awaiting_area", cart_json={"ordering_mode": "instant"},
                          updated_at=now - dt.timedelta(minutes=1)),
        ConversationState(phone_number=f"+{PHONE}", current_step="awaiting_shop", cart_json={},
                          updated_at=now - dt.timedelta(minutes=2)),
    )
    await bot.say("hi")

    states = await bot.all_states()
    assert [(s.phone_number, s.current_step) for s in states] == [(PHONE, "awaiting_mode")]
    bot.check_snapshot()


async def test_cancel_without_active_order(bot, campus):
    await bot.say("cancel")

    assert bot.last_text() == "You do not have any active orders to cancel. Reply 'hi' to start a new order."
    bot.check_snapshot()


async def test_cancel_latest_active_order_mid_flow(bot, campus):
    await bot.say("hi", "1", "1", "1", "1", "2", "1", "done")
    await bot.say("hi", "1")
    out = await bot.say("Cancel Order")

    assert out == [
        {"to": PHONE, "kind": "order_message",
         "text": "Your order #1 has been cancelled. An automatic 90% refund of Rs. 0.00 has been initiated."},
        {"to": PHONE, "kind": "text", "text": (
            "Order #1 has been successfully cancelled.\n\n"
            "Automatic 90% Refund: Rs. 0.00\n"
            "Razorpay Refund ID: N/A\n\n"
            "Reply 'hi' if you wish to place a new order."
        )},
    ]
    [order] = await bot.orders()
    assert order.status == OrderStatus.cancelled
    # The conversation itself is left where it was.
    assert (await bot.state()).current_step == "awaiting_area"
    bot.check_snapshot()


async def test_cancel_scheduled_order_refunds_ninety_percent(bot, campus):
    await bot.say("hi", "2", "1", "1", "1", "2", "1", "done", "1")
    [order] = await bot.orders()
    await bot.say("cancel_order")

    [order] = await bot.orders()
    assert order.status == OrderStatus.cancelled
    assert order.refund_amount == round(order.checkout_amount * 9 / 10, 2)
    assert bot.last_text().startswith(f"Order #1 has been successfully cancelled.\n\nAutomatic 90% Refund: Rs. {order.refund_amount:.2f}\nRazorpay Refund ID: rfnd_mock_")
    bot.check_snapshot()
