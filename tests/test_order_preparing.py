"""Kanban step New -> Preparing -> Ready: start-preparing, the preparing list, mark-ready from either step."""
from sqlalchemy import select

from app.models import AuditLog, Order, OrderStatus


async def _setup(factory, status=OrderStatus.confirmed):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    staff = await factory.staff(shop)
    order = await factory.order(shop, item, status=status)
    return shop, staff, order


async def _status(db_session, order) -> OrderStatus:
    return (await db_session.execute(
        select(Order.status).where(Order.id == order.id).execution_options(populate_existing=True)
    )).scalar_one()


async def test_start_preparing_moves_a_paid_order(client, factory, db_session):
    _, staff, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/start-preparing", headers=factory.staff_headers(staff))

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "preparing"
    assert await _status(db_session, order) == OrderStatus.preparing
    actions = (await db_session.execute(select(AuditLog.action).where(AuditLog.order_id == order.id))).scalars().all()
    assert "started_preparing" in actions


async def test_start_preparing_sends_no_whatsapp(client, factory, monkeypatch):
    from app.api import orders
    sent = []

    async def fake_send(*args, **kwargs):
        sent.append(args)

    monkeypatch.setattr(orders, "send_order_whatsapp", fake_send)
    _, staff, order = await _setup(factory)

    await client.post(f"/orders/{order.id}/start-preparing", headers=factory.staff_headers(staff))

    assert sent == []


async def test_start_preparing_twice_is_400(client, factory):
    _, staff, order = await _setup(factory)
    headers = factory.staff_headers(staff)

    await client.post(f"/orders/{order.id}/start-preparing", headers=headers)
    resp = await client.post(f"/orders/{order.id}/start-preparing", headers=headers)

    assert resp.status_code == 400
    assert "preparing" in resp.json()["detail"]


async def test_start_preparing_needs_a_paid_order(client, factory, db_session):
    _, staff, order = await _setup(factory, status=OrderStatus.pending_vendor)

    resp = await client.post(f"/orders/{order.id}/start-preparing", headers=factory.staff_headers(staff))

    assert resp.status_code == 400
    assert await _status(db_session, order) == OrderStatus.pending_vendor


async def test_start_preparing_other_shop_is_403(client, factory, db_session):
    _, _, order = await _setup(factory)
    other = await factory.staff(await factory.shop("Other shop"))

    resp = await client.post(f"/orders/{order.id}/start-preparing", headers=factory.staff_headers(other))

    assert resp.status_code == 403
    assert await _status(db_session, order) == OrderStatus.confirmed


async def test_start_preparing_needs_a_token(client, factory):
    _, _, order = await _setup(factory)

    assert (await client.post(f"/orders/{order.id}/start-preparing")).status_code == 401
    assert (await client.get("/orders/preparing")).status_code == 401


async def test_preparing_list_is_own_shop_only(client, factory):
    shop, staff, order = await _setup(factory, status=OrderStatus.preparing)
    await factory.order(shop, await factory.menu_item(shop, "Tea", "10.00"), status=OrderStatus.confirmed)
    other_shop = await factory.shop("Other shop")
    await factory.order(other_shop, await factory.menu_item(other_shop), status=OrderStatus.preparing)

    resp = await client.get("/orders/preparing", headers=factory.staff_headers(staff))

    assert resp.status_code == 200
    assert [o["id"] for o in resp.json()] == [str(order.id)]


async def test_mark_ready_from_preparing(client, factory, db_session):
    _, staff, order = await _setup(factory, status=OrderStatus.preparing)

    resp = await client.post(f"/orders/{order.id}/mark-ready", headers=factory.staff_headers(staff))

    assert resp.status_code == 200, resp.text
    assert await _status(db_session, order) == OrderStatus.ready


async def test_mark_ready_still_works_from_confirmed(client, factory, db_session):
    _, staff, order = await _setup(factory)

    resp = await client.post(f"/orders/{order.id}/mark-ready", headers=factory.staff_headers(staff))

    assert resp.status_code == 200, resp.text
    assert await _status(db_session, order) == OrderStatus.ready


async def test_order_response_carries_variant_and_times(client, factory):
    _, staff, _ = await _setup(factory)

    order = (await client.get("/orders/confirmed", headers=factory.staff_headers(staff))).json()[0]

    assert {"ready_by", "pickup_deadline", "paid_at"} <= order.keys()
    assert "variant_name" in order["order_items"][0]


async def test_preparing_and_ready_lists_say_since_when(client, factory):
    """Dashboards v6: the cooking bar and "waiting N min" read status_since from the audit log."""
    _, staff, order = await _setup(factory)
    headers = factory.staff_headers(staff)

    new = (await client.get("/orders/confirmed", headers=headers)).json()
    assert new[0]["status_since"] is None

    await client.post(f"/orders/{order.id}/start-preparing", headers=headers)
    preparing = (await client.get("/orders/preparing", headers=headers)).json()
    assert preparing[0]["id"] == str(order.id) and preparing[0]["status_since"] is not None

    await client.post(f"/orders/{order.id}/mark-ready", headers=headers)
    ready = (await client.get("/orders/ready", headers=headers)).json()
    assert ready[0]["status_since"] is not None
    assert ready[0]["status_since"] >= preparing[0]["status_since"]


async def test_since_lists_stay_inside_the_shop(client, factory):
    _, staff, order = await _setup(factory, status=OrderStatus.preparing)
    other = await factory.staff(await factory.shop("Other shop"))

    resp = await client.get("/orders/preparing", headers=factory.staff_headers(other))

    assert resp.status_code == 200 and resp.json() == []
