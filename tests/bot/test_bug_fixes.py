"""
Task 11 (docs/plans/pickup-slots-v2.md): the remaining bot bugs, one replay each.

Already covered elsewhere, so not repeated here:
- #1 invalid input refreshes the staleness window: test_resets_and_cancel.py::test_invalid_input_keeps_the_session_alive
- #12 unknown or retired step restarts: test_resets_and_cancel.py::test_completed_or_unknown_step_handling
- #7 unrecognised topping reply asks again: test_menu_and_cart.py::test_unrecognised_topping_reply_asks_again
- #8 sizes cheapest first, more than 3 as a list: test_menu_and_cart.py::test_more_than_three_sizes_come_as_a_list
- C1/C2/C3 cancel rules: test_resets_and_cancel.py and test_order_lifecycle.py::test_e_student_cancels_before_prep;
  the deadline boundary is below.
"""
import datetime as dt

from sqlalchemy import select

import app.api.webhook as webhook_module
from app.models import ProcessedWhatsAppMessage
from tests.bot.harness import PHONE, text_message


def payload(message_id: str, body: str, sender: str = PHONE) -> dict:
    msg = {"from": sender, "id": message_id, **text_message(body)}
    return {"entry": [{"changes": [{"value": {"messages": [msg]}}]}]}


async def deliver(bot, p: dict) -> list[dict]:
    """Meta delivers p; the queued payload is handled like in production."""
    before = len(bot.outbox)
    resp = await bot.client.post("/webhook/whatsapp", json=p)
    assert resp.status_code == 200
    while not webhook_module.whatsapp_queue.empty():
        await webhook_module.process_whatsapp_payload_background(webhook_module.whatsapp_queue.get_nowait())
    return bot.outbox[before:]


async def test_duplicate_message_id_processed_once_across_restart(bot, campus):
    """#13: the same message id is handled once, also after a restart (nothing kept in memory)."""
    first = await deliver(bot, payload("wamid.same", "hi"))
    assert [m["text"] for m in first] == ["What would you like to do?"]
    assert await deliver(bot, payload("wamid.same", "hi")) == []   # Meta retried

    # Nothing is remembered in the process, so a restart can't forget it: the id is in the database
    assert not hasattr(webhook_module, "processed_message_ids")
    assert await deliver(bot, payload("wamid.same", "hi")) == []
    assert [m["text"] for m in await deliver(bot, payload("wamid.other", "browse"))] == ["Pick your area."]

    async with bot.session_factory() as s:
        ids = sorted((await s.execute(select(ProcessedWhatsAppMessage.message_id))).scalars().all())
    assert ids == ["wamid.other", "wamid.same"]


async def test_state_and_orders_use_normalized_phone(bot, campus):
    """#2 / #10: a number with + or spaces is one student: one state row, orders under the same number."""
    for n, text in enumerate(("hi", "browse", "1", "1", "2", "1 x2", "done", "when_asap")):
        sender = "+919876500001" if n % 2 else "919876500001"
        await deliver(bot, payload(f"wamid.n{n}", text, sender))

    states = await bot.all_states()
    assert states == []   # the pay link was sent: the conversation is closed
    order = await bot.last_order()
    assert order.phone_number == PHONE
    out = await deliver(bot, payload("wamid.cancel", "cancel", f"+{PHONE}"))
    assert out[0]["text"] == "Order #1 cancelled. Not charged."
    assert [s.phone_number for s in await bot.all_states()] == []


async def test_topping_prompt_without_variant_has_no_none(bot, campus):
    """#9: a pizza without sizes is named without "(None)"."""
    await bot.say("hi", "browse", "1", "2", "1", "1")   # Beta Pizza, Pizza, Farmhouse
    assert bot.last_text() == "Add a topping to Farmhouse?"


async def test_cancel_at_deadline_boundary(bot, campus):
    """Exactly at cancel_deadline is refused (C3); one second before is a full refund (C1)."""
    async def paid_order():
        await bot.say("hi", "browse", "1", "1", "2", "1 x2", "done")
        await bot.tap("when_asap")
        order = await bot.last_order()
        await bot.pay(order, payment_id=f"pay_{order.order_number}")
        return await bot.order(order.id)

    start = bot.now
    first = await paid_order()
    deadline = first.cancel_deadline.replace(tzinfo=dt.timezone.utc)
    bot.set_now(deadline)
    out = await bot.say("cancel")
    assert out[0]["text"].startswith("Can't cancel. Alpha Cafe has started preparing. Pick up by ")

    bot.set_now(start)
    second = await paid_order()
    bot.set_now(second.cancel_deadline.replace(tzinfo=dt.timezone.utc) - dt.timedelta(seconds=1))
    out = await bot.say("cancel")
    assert out[0]["text"].startswith("Order #2 cancelled. ₹")
    assert "refund started" in out[0]["text"]
