"""B1: cancel/reschedule require shop staff or the order's pickup token; reschedule validates slots."""
from app.models import OrderStatus


async def _setup(factory, **order_kwargs):
    shop = await factory.shop()
    item = await factory.menu_item(shop, slot_capacity=order_kwargs.pop("slot_capacity", None))
    order = await factory.order(shop, item, **order_kwargs)
    return shop, item, order


# ── cancel ────────────────────────────────────────────────

async def test_cancel_without_any_auth_is_forbidden(client, factory):
    _, _, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/cancel")

    assert resp.status_code == 403


async def test_cancel_with_wrong_pickup_token_is_forbidden(client, factory):
    _, _, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/cancel", json={"pickup_token": "not-the-token"})

    assert resp.status_code == 403


async def test_cancel_by_staff_of_another_shop_is_forbidden(client, factory):
    _, _, order = await _setup(factory)
    other_shop = await factory.shop("Other Canteen")
    outsider = await factory.staff(other_shop)

    resp = await client.post(f"/orders/{order.id}/cancel", headers=factory.staff_headers(outsider))

    assert resp.status_code == 403


async def test_cancel_with_invalid_staff_token_and_no_pickup_token_is_forbidden(client, factory):
    _, _, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/cancel", headers={"Authorization": "Bearer garbage"})

    assert resp.status_code == 403


async def test_cancel_with_pickup_token_succeeds_and_hides_raw_razorpay_response(client, factory):
    _, _, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/cancel", json={"pickup_token": order.pickup_token})

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "cancelled"
    assert "raw_razorpay_response" not in body


async def test_cancel_by_owning_staff_succeeds(client, factory):
    shop, _, order = await _setup(factory)
    staff = await factory.staff(shop)

    resp = await client.post(f"/orders/{order.id}/cancel", headers=factory.staff_headers(staff))

    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"


async def test_cancel_unknown_order_is_404(client, factory):
    resp = await client.post("/orders/00000000-0000-0000-0000-000000000000/cancel")

    assert resp.status_code == 404


# ── reschedule ────────────────────────────────────────────

async def test_reschedule_without_auth_is_forbidden(client, factory):
    _, _, order = await _setup(factory, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "14:00", "new_slot_end": "14:30"},
    )

    assert resp.status_code == 403


async def test_reschedule_rejects_slot_not_on_grid(client, factory):
    _, _, order = await _setup(factory, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "13:07", "new_slot_end": "99:99", "pickup_token": order.pickup_token},
    )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "Unknown pickup slot."


async def test_reschedule_rejects_mismatched_slot_end(client, factory):
    _, _, order = await _setup(factory, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "14:00", "new_slot_end": "17:00", "pickup_token": order.pickup_token},
    )

    assert resp.status_code == 400


async def test_reschedule_rejects_full_slot(client, factory):
    shop = await factory.shop()
    item = await factory.menu_item(shop, slot_capacity=1)
    # Someone else already holds the only unit of capacity at 14:00 tomorrow
    await factory.order(shop, item, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("14:00", "14:30"))
    order = await factory.order(shop, item, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "14:00", "new_slot_end": "14:30", "pickup_token": order.pickup_token},
    )

    assert resp.status_code == 400
    assert "full" in resp.json()["detail"]


async def test_reschedule_to_open_slot_succeeds_for_owning_staff(client, factory):
    shop, _, order = await _setup(factory, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))
    staff = await factory.staff(shop)

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "14:00", "new_slot_end": "14:30"},
        headers=factory.staff_headers(staff),
    )

    assert resp.status_code == 200
    assert resp.json()["scheduled_slot_start"] == "14:00"


async def test_reschedule_with_pickup_token_succeeds(client, factory):
    _, _, order = await _setup(factory, status=OrderStatus.scheduled, scheduled_days_ahead=1, slot=("13:00", "13:30"))

    resp = await client.post(
        f"/orders/{order.id}/reschedule",
        json={"new_slot_start": "15:00", "new_slot_end": "15:30", "pickup_token": order.pickup_token},
    )

    assert resp.status_code == 200
