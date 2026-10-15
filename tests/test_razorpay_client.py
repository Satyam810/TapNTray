"""
app/services/razorpay_client.py: which client runs where, and exactly what goes to Razorpay.
The HTTP client is exercised against httpx.MockTransport; nothing leaves the machine.
"""
import base64
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest

from app.core.config import settings
from app.services.razorpay_client import (
    DevMockRazorpayClient, HttpRazorpayClient, PaymentConfigError, RazorpayError, get_razorpay_client,
)

ORDER_ID = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
EXPIRES = datetime(2026, 1, 15, 7, 0, tzinfo=timezone.utc)


def http_client(handler) -> HttpRazorpayClient:
    return HttpRazorpayClient("rzp_test_key", "secret", transport=httpx.MockTransport(handler))


@pytest.fixture
def real_keys(monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_key")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "secret")


# ── which client ──

def test_placeholder_keys_give_the_mock_only_in_development(monkeypatch):
    monkeypatch.setattr(settings, "ENV", "development")
    assert isinstance(get_razorpay_client(), DevMockRazorpayClient)

    for env in ("production", "staging"):
        monkeypatch.setattr(settings, "ENV", env)
        with pytest.raises(PaymentConfigError):
            get_razorpay_client()


def test_real_keys_give_the_http_client_even_in_development(real_keys):
    assert isinstance(get_razorpay_client(), HttpRazorpayClient)


# ── payment links ──

async def test_create_payment_link_request():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "plink_123", "short_url": "https://rzp.io/i/abc"})

    link = await http_client(handler).create_payment_link(
        order_id=ORDER_ID, amount=Decimal("82.05"), phone="919876500001", expire_by=EXPIRES)

    assert link == ("plink_123", "https://rzp.io/i/abc")
    assert seen["url"] == "https://api.razorpay.com/v1/payment_links"
    assert seen["auth"] == "Basic " + base64.b64encode(b"rzp_test_key:secret").decode()
    body = seen["body"]
    assert (body["amount"], body["currency"], body["accept_partial"]) == (8205, "INR", False)
    assert body["expire_by"] == int(EXPIRES.timestamp())
    assert body["reference_id"] == str(ORDER_ID)
    assert body["notes"] == {"order_id": str(ORDER_ID)}
    assert body["customer"] == {"contact": "919876500001"}
    assert body["notify"] == {"sms": False, "email": False}


async def test_create_payment_link_without_expiry_sends_none():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "plink_1", "short_url": "u"})

    await http_client(handler).create_payment_link(order_id=ORDER_ID, amount=Decimal("10"), phone=None, expire_by=None)

    assert "expire_by" not in seen["body"] and "customer" not in seen["body"]


async def test_link_error_raises():
    client = http_client(lambda r: httpx.Response(400, json={"error": {"description": "bad"}}))

    with pytest.raises(RazorpayError):
        await client.create_payment_link(order_id=ORDER_ID, amount=Decimal("10"), phone=None, expire_by=EXPIRES)


async def test_test_mode_link_limit_falls_back_to_a_mock_link_only_in_development(monkeypatch):
    limit = {"error": {"description": "payment_link limit exceeded"}}
    client = http_client(lambda r: httpx.Response(429, json=limit))

    monkeypatch.setattr(settings, "ENV", "development")
    link_id, _url = await client.create_payment_link(order_id=ORDER_ID, amount=Decimal("10"), phone=None,
                                                     expire_by=EXPIRES)
    assert link_id.startswith("plink_mock_")

    monkeypatch.setattr(settings, "ENV", "production")
    with pytest.raises(RazorpayError):
        await client.create_payment_link(order_id=ORDER_ID, amount=Decimal("10"), phone=None, expire_by=EXPIRES)


async def test_cancel_payment_link_posts_cancel():
    seen = []
    await http_client(lambda r: seen.append(str(r.url)) or httpx.Response(200, json={})).cancel_payment_link("plink_9")

    assert seen == ["https://api.razorpay.com/v1/payment_links/plink_9/cancel"]


# ── refunds ──

async def test_create_refund_request():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "rfnd_1", "status": "pending"})

    refund_id = await http_client(handler).create_refund("pay_7", Decimal("82.05"), {"refund_ref": "r1"})

    assert refund_id == "rfnd_1"
    assert seen["url"] == "https://api.razorpay.com/v1/payments/pay_7/refund"
    assert seen["body"] == {"amount": 8205, "speed": "normal", "notes": {"refund_ref": "r1"}}


async def test_refund_rejected_by_razorpay_raises():
    client = http_client(lambda r: httpx.Response(400, json={"error": {"description": "fully refunded"}}))

    with pytest.raises(RazorpayError):
        await client.create_refund("pay_7", Decimal("10"), {})


async def test_network_error_raises_razorpay_error():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(RazorpayError):
        await http_client(handler).create_refund("pay_7", Decimal("10"), {})


async def test_find_refund_matches_our_reference():
    items = [{"id": "rfnd_a", "notes": {"refund_ref": "other"}}, {"id": "rfnd_b", "notes": {"refund_ref": "r1"}},
             {"id": "rfnd_c", "notes": []}]
    client = http_client(lambda r: httpx.Response(200, json={"items": items}))

    assert await client.find_refund("pay_7", "r1") == "rfnd_b"
    assert await client.find_refund("pay_7", "nope") is None


async def test_dev_mock_client_works_offline():
    mock = DevMockRazorpayClient()

    link_id, url = await mock.create_payment_link(order_id=ORDER_ID, amount=Decimal("10"), phone=None, expire_by=None)
    refund_id = await mock.create_refund("pay_mock_1", Decimal("10"), {})

    assert link_id.startswith("plink_mock_") and url.startswith("https://rzp.io/i/mock_")
    assert refund_id.startswith("rfnd_mock_")
    assert await mock.find_refund("pay_mock_1", "r1") is None
