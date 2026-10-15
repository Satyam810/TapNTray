"""POST /webhook/razorpay: signature check, paid orders move on exactly once, student is told."""
import hashlib
import hmac
import json

import pytest
from sqlalchemy import select

import app.services.whatsapp as whatsapp_module
from app.core.config import settings
from app.models import AuditLog, Order, OrderStatus
from tests.bot.harness import patch_everywhere


@pytest.fixture
def sent(monkeypatch):
    messages = []

    async def fake_order_msg(order, text):
        messages.append(text)

    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, fake_order_msg)
    return messages


def signed(body: dict) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Razorpay-Signature": sig, "Content-Type": "application/json"}


def paid_event(order: Order) -> dict:
    return {
        "event": "payment_link.paid",
        "payload": {"payment_link": {"entity": {"id": order.razorpay_payment_link_id, "reference_id": str(order.id)}}},
    }


async def _order(factory, status, **kwargs):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    return await factory.order(shop, item, status=status, **kwargs)


async def _reload(db_session, order_id):
    db_session.expire_all()
    return (await db_session.execute(select(Order).where(Order.id == order_id))).scalar_one()


async def test_missing_signature_is_rejected(client):
    resp = await client.post("/webhook/razorpay", json={"event": "payment_link.paid"})
    assert resp.status_code == 400


async def test_wrong_signature_is_rejected(client):
    resp = await client.post("/webhook/razorpay", json={"event": "payment_link.paid"},
                             headers={"X-Razorpay-Signature": "0" * 64})
    assert resp.status_code == 400


async def test_other_events_are_ignored(client):
    raw, headers = signed({"event": "payment.failed"})
    resp = await client.post("/webhook/razorpay", content=raw, headers=headers)
    assert resp.json()["status"] == "ignored"


async def test_scheduled_order_paid_becomes_scheduled_once(client, factory, db_session, sent):
    order = await _order(factory, OrderStatus.scheduled_awaiting_payment, scheduled_days_ahead=0,
                         slot=("13:00", "13:30"))
    raw, headers = signed(paid_event(order))

    first = await client.post("/webhook/razorpay", content=raw, headers=headers)
    again = await client.post("/webhook/razorpay", content=raw, headers=headers)

    assert first.json()["message"] == "Payment verified and order status updated"
    assert "ignored" in again.json()["detail"]
    assert (await _reload(db_session, order.id)).status == OrderStatus.scheduled
    actions = (await db_session.execute(select(AuditLog.action).where(AuditLog.order_id == order.id))).scalars().all()
    assert actions == ["payment_confirmed"]
    assert sent == [
        "Your payment has been successfully verified! Your scheduled order #1 for 1:00 PM - 1:30 PM is confirmed."
    ]


async def test_instant_order_paid_becomes_confirmed(client, factory, db_session, sent):
    order = await _order(factory, OrderStatus.awaiting_payment)
    raw, headers = signed(paid_event(order))

    await client.post("/webhook/razorpay", content=raw, headers=headers)

    assert (await _reload(db_session, order.id)).status == OrderStatus.confirmed
    assert sent == ["Your payment has been successfully verified! Your order #1 is now confirmed and being prepared."]


async def test_unknown_order_is_acknowledged(client, sent):
    raw, headers = signed({"event": "payment_link.paid",
                           "payload": {"payment_link": {"entity": {"id": "plink_unknown"}}}})
    resp = await client.post("/webhook/razorpay", content=raw, headers=headers)
    assert resp.json()["detail"] == "Order not found"
    assert sent == []
