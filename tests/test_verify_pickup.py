"""verify-pickup compares the QR token in constant time and handles missing tokens safely."""
import types

import pytest

from app.api import orders
from app.models import OrderStatus


async def _ready_order(factory):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    staff = await factory.staff(shop)
    order = await factory.order(shop, item, status=OrderStatus.ready)
    return staff, order


async def test_correct_token_marks_order_picked_up(client, factory):
    staff, order = await _ready_order(factory)

    resp = await client.post(
        "/orders/verify-pickup",
        json={"order_id": str(order.id), "token": order.pickup_token},
        headers=factory.staff_headers(staff),
    )

    assert resp.status_code == 200
    assert resp.json()["order"]["status"] == "picked_up"


async def test_wrong_token_is_rejected(client, factory):
    staff, order = await _ready_order(factory)

    resp = await client.post(
        "/orders/verify-pickup",
        json={"order_id": str(order.id), "token": "wrong-token"},
        headers=factory.staff_headers(staff),
    )

    assert resp.status_code == 400


async def test_order_without_stored_token_is_rejected(client, factory, db_session):
    staff, order = await _ready_order(factory)
    order.pickup_token = None
    db_session.add(order)
    await db_session.commit()

    resp = await client.post(
        "/orders/verify-pickup",
        json={"order_id": str(order.id), "token": ""},
        headers=factory.staff_headers(staff),
    )

    assert resp.status_code == 400


@pytest.mark.parametrize("stored, candidate, expected", [
    ("abc123", "abc123", True),
    ("abc123", "abc124", False),
    ("abc123", "", False),
    ("abc123", None, False),
    ("abc123", 123, False),
    (None, "abc123", False),
    (None, None, False),
])
def test_pickup_token_matches(stored, candidate, expected):
    order = types.SimpleNamespace(pickup_token=stored)

    assert orders.pickup_token_matches(order, candidate) is expected


def test_pickup_token_matches_uses_compare_digest(monkeypatch):
    calls = []
    real = orders.secrets.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(orders.secrets, "compare_digest", spy)

    assert orders.pickup_token_matches(types.SimpleNamespace(pickup_token="tok"), "tok") is True
    assert calls == [(b"tok", b"tok")]
