"""
POST /webhook/razorpay for accept-first orders (docs/plans/pickup-slots-v2.md, section 3.3):
paid inside the pay window -> confirmed exactly once; paid late, or for an order that isn't
waiting for payment -> full automatic refund, never a confirmed order; a second payment for a
paid order -> the extra payment is refunded. Duplicate deliveries do nothing. The student is
told a refund has started only after Razorpay accepted it.
"""
import hashlib
import hmac
import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import AuditLog, Order, OrderStatus, PaymentEvent, PaymentRefund, PickupSlot

IST = timezone(timedelta(hours=5, minutes=30))


def signed(body: dict, event_id: str | None) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    headers = {"X-Razorpay-Signature": sig, "Content-Type": "application/json"}
    if event_id:
        headers["X-Razorpay-Event-Id"] = event_id
    return raw, headers


def paid(order: Order, payment_id: str, amount_paise: int | None = 8205, event: str = "payment_link.paid") -> dict:
    payment = {"id": payment_id, "status": "captured", "notes": {"order_id": str(order.id)}}
    if amount_paise is not None:
        payment["amount"] = amount_paise
    body = {"event": event, "payload": {"payment": {"entity": payment}}}
    if event == "payment_link.paid":
        body["payload"]["payment_link"] = {"entity": {"id": order.razorpay_payment_link_id,
                                                      "reference_id": str(order.id)}}
    return body


async def send(client, body, event_id):
    raw, headers = signed(body, event_id)
    resp = await client.post("/webhook/razorpay", content=raw, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def accepted_order(factory, db, *, expires_in: float = 3, status=OrderStatus.awaiting_payment,
                         payment_id: str | None = None) -> Order:
    """An accept-first order at 12:30 today whose pay window ends `expires_in` minutes from now."""
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=status, checkout_amount="82.05")
    slot = PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=date.today(), starts_at=time(12, 30),
                      ends_at=time(12, 45))
    db.add(slot)
    now = datetime.now(timezone.utc)
    order.pickup_slot_id = slot.id
    order.scheduled_slot_start, order.scheduled_slot_end = "12:30", "12:45"
    order.accept_mode = "auto"
    order.accepted_at = now - timedelta(minutes=1)
    order.payment_expires_at = now + timedelta(minutes=expires_in)
    order.razorpay_payment_id = payment_id
    await db.commit()
    return order


async def reload(db, order_id) -> Order:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


async def actions(db, order_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all())


async def refunds(db) -> list[PaymentRefund]:
    stmt = select(PaymentRefund).execution_options(populate_existing=True).order_by(PaymentRefund.created_at)
    return list((await db.execute(stmt)).scalars().all())


# ── paid in time ──

async def test_paid_in_time_confirms_once_and_tells_the_student(client, factory, db_session, fake_razorpay,
                                                                sent_whatsapp):
    order = await accepted_order(factory, db_session)

    first = await send(client, paid(order, "pay_1"), "evt_1")
    other_event_same_payment = await send(client, paid(order, "pay_1", event="payment.captured"), "evt_2")
    same_event_again = await send(client, paid(order, "pay_1"), "evt_1")

    assert first["message"] == "Payment verified and order status updated"
    assert "ignored" in other_event_same_payment["detail"]
    assert same_event_again["detail"] == "Duplicate event ignored"
    saved = await reload(db_session, order.id)
    assert (saved.status, saved.razorpay_payment_id) == (OrderStatus.confirmed, "pay_1")
    assert saved.paid_at is not None
    assert (await actions(db_session, order.id)).count("payment_confirmed") == 1
    assert sent_whatsapp == [(order.phone_number,
                              "Payment received. Order #1 is confirmed for 12:30 PM. We'll message you when it's ready.")]
    assert fake_razorpay.refunds == [] and await refunds(db_session) == []
    stored = (await db_session.execute(select(PaymentEvent.event_id).order_by(PaymentEvent.event_id))).scalars().all()
    assert stored == ["evt_1", "evt_2"]


# ── paid late ──

async def test_paid_after_the_window_is_refunded_and_never_confirmed(client, factory, db_session, fake_razorpay,
                                                                     sent_whatsapp):
    order = await accepted_order(factory, db_session, expires_in=-1)   # expiry job hasn't run yet

    resp = await send(client, paid(order, "pay_late", amount_paise=8205), "evt_late")

    saved = await reload(db_session, order.id)
    assert saved.status == OrderStatus.payment_expired
    assert "payment_confirmed" not in await actions(db_session, order.id)
    [call] = fake_razorpay.refunds
    assert (call["payment_id"], call["amount"]) == ("pay_late", Decimal("82.05"))
    [row] = await refunds(db_session)
    assert (row.order_id, row.reason, row.status, row.razorpay_refund_id) == (
        order.id, "late_payment", "processed", call["id"])
    assert resp["detail"] == "Late payment refunded"
    [(phone, text)] = sent_whatsapp
    assert phone == order.phone_number
    assert text == (
        "Your payment for order #1 arrived after the payment time ran out, so the order was not placed. "
        f"A full refund of Rs. 82.05 has been started (refund ID {call['id']}). "
        "It usually reaches your account in 5-7 working days. Reply 'hi' to order again."
    )
    assert {"payment_expired", "refund_started_late_payment", "refund_processed"} <= set(
        await actions(db_session, order.id))


@pytest.mark.parametrize("status", [
    OrderStatus.payment_expired, OrderStatus.cancelled, OrderStatus.pending_vendor,
    OrderStatus.rejected, OrderStatus.vendor_expired,
])
async def test_payment_for_an_order_not_waiting_for_payment_is_refunded(client, factory, db_session, fake_razorpay,
                                                                         sent_whatsapp, status):
    order = await accepted_order(factory, db_session, status=status)

    await send(client, paid(order, "pay_x"), "evt_x")

    assert (await reload(db_session, order.id)).status == status
    assert [r.reason for r in await refunds(db_session)] == ["late_payment"]
    assert len(fake_razorpay.refunds) == 1 and len(sent_whatsapp) == 1


async def test_late_payment_reported_twice_is_refunded_once(client, factory, db_session, fake_razorpay,
                                                             sent_whatsapp):
    order = await accepted_order(factory, db_session, status=OrderStatus.payment_expired)

    await send(client, paid(order, "pay_late"), "evt_a")
    await send(client, paid(order, "pay_late", event="payment.captured"), "evt_b")

    assert len(await refunds(db_session)) == 1
    assert len(fake_razorpay.refunds) == 1
    assert len(sent_whatsapp) == 1


async def test_refund_razorpay_did_not_accept_is_never_reported_as_started(client, factory, db_session,
                                                                            fake_razorpay, sent_whatsapp):
    order = await accepted_order(factory, db_session, status=OrderStatus.payment_expired)
    fake_razorpay.fail_refunds = 1

    resp = await send(client, paid(order, "pay_late"), "evt_late")

    [row] = await refunds(db_session)
    assert (row.status, row.razorpay_refund_id, row.attempts) == ("pending", None, 1)
    [(_, text)] = sent_whatsapp
    assert "has been started" not in text and "refund ID" not in text
    assert "A full refund of Rs. 82.05 is being processed, and we'll message you as soon as it has started." in text
    assert resp["detail"] == "Late payment refund pending"


async def test_late_payment_without_amount_refunds_the_checkout_amount(client, factory, db_session, fake_razorpay,
                                                                       sent_whatsapp):
    order = await accepted_order(factory, db_session, status=OrderStatus.payment_expired)

    await send(client, paid(order, "pay_late", amount_paise=None), "evt_late")

    assert fake_razorpay.refunds[0]["amount"] == Decimal("82.05")


# ── paid twice ──

async def test_second_payment_for_a_paid_order_refunds_the_extra(client, factory, db_session, fake_razorpay,
                                                                  sent_whatsapp):
    order = await accepted_order(factory, db_session)
    await send(client, paid(order, "pay_1"), "evt_1")
    sent_whatsapp.clear()

    resp = await send(client, paid(order, "pay_2", amount_paise=8205), "evt_2")

    saved = await reload(db_session, order.id)
    assert (saved.status, saved.razorpay_payment_id) == (OrderStatus.confirmed, "pay_1")
    [row] = await refunds(db_session)
    assert (row.razorpay_payment_id, row.reason, row.status) == ("pay_2", "duplicate_payment", "processed")
    assert resp["detail"] == "Extra payment refunded"
    [(_, text)] = sent_whatsapp
    assert text.startswith("We received a second payment for order #1. A refund of that extra Rs. 82.05 has been started")


async def test_paid_order_from_before_payment_ids_were_stored_records_the_first_id(client, factory, db_session,
                                                                                    fake_razorpay, sent_whatsapp):
    order = await accepted_order(factory, db_session, status=OrderStatus.confirmed, payment_id=None)

    await send(client, paid(order, "pay_old"), "evt_old")

    assert (await reload(db_session, order.id)).razorpay_payment_id == "pay_old"
    assert await refunds(db_session) == [] and sent_whatsapp == []


# ── input handling ──

async def test_bad_signature_changes_nothing(client, factory, db_session, sent_whatsapp):
    order = await accepted_order(factory, db_session)
    raw, headers = signed(paid(order, "pay_1"), "evt_1")
    headers["X-Razorpay-Signature"] = "0" * 64

    resp = await client.post("/webhook/razorpay", content=raw, headers=headers)

    assert resp.status_code == 400
    assert (await reload(db_session, order.id)).status == OrderStatus.awaiting_payment
    assert (await db_session.execute(select(PaymentEvent))).scalars().all() == []


async def test_event_id_falls_back_to_type_and_payment_when_header_missing(client, factory, db_session, sent_whatsapp):
    order = await accepted_order(factory, db_session)

    await send(client, paid(order, "pay_1"), None)
    again = await send(client, paid(order, "pay_1"), None)

    assert again["detail"] == "Duplicate event ignored"
    assert (await db_session.execute(select(PaymentEvent.event_id))).scalars().all() == ["payment_link.paid:pay_1"]
