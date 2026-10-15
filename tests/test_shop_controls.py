"""
One-tap vendor controls (/shop/controls): each tap is a single atomic UPDATE on the staff's
own shop, values stay in range, and the change is visible to the next booking.
Concurrent taps on Postgres: tests/test_shop_controls_postgres.py.
"""
import pytest
from sqlalchemy import select

from app.models import Shop


@pytest.fixture
async def vendor(factory, make_client):
    shop = await factory.shop("Tap Cafe")
    staff = await factory.staff(shop)
    client = await make_client()
    client.headers.update(factory.staff_headers(staff))
    return shop, client


async def shop_row(db, shop_id) -> Shop:
    return (await db.execute(select(Shop).where(Shop.id == shop_id).execution_options(populate_existing=True))
            ).scalar_one()


async def test_get_controls(vendor):
    _, client = vendor

    body = (await client.get("/shop/controls")).json()

    assert {k: body[k] for k in ("online_open", "auto_accept", "max_orders_per_slot", "prep_lead_minutes",
                                 "busy_extra_minutes", "effective_lead_minutes")} == {
        "online_open": True, "auto_accept": True, "max_orders_per_slot": 10, "prep_lead_minutes": 10,
        "busy_extra_minutes": 0, "effective_lead_minutes": 10}
    assert "next_asap" in body


async def test_limit_plus_and_minus(vendor, db_session):
    shop, client = vendor

    assert (await client.post("/shop/controls/limit", json={"delta": 1})).json()["max_orders_per_slot"] == 11
    assert (await client.post("/shop/controls/limit", json={"delta": -1})).json()["max_orders_per_slot"] == 10
    assert (await shop_row(db_session, shop.id)).max_orders_per_slot == 10


async def test_limit_stays_between_1_and_200(vendor, db_session):
    shop, client = vendor
    shop.max_orders_per_slot = 1
    await db_session.commit()

    assert (await client.post("/shop/controls/limit", json={"delta": -1})).json()["max_orders_per_slot"] == 1
    shop.max_orders_per_slot = 200
    await db_session.commit()
    assert (await client.post("/shop/controls/limit", json={"delta": 1})).json()["max_orders_per_slot"] == 200


@pytest.mark.parametrize("body", [{"delta": 2}, {"delta": 0}, {}, {"delta": "1"}])
async def test_limit_takes_only_one_step(vendor, body):
    _, client = vendor

    assert (await client.post("/shop/controls/limit", json=body)).status_code == 422


async def test_auto_accept_pause_and_resume(vendor, db_session):
    shop, client = vendor

    assert (await client.post("/shop/controls/auto-accept", json={"enabled": False})).json()["auto_accept"] is False
    assert (await shop_row(db_session, shop.id)).auto_accept_enabled is False
    # an explicit value, not a toggle: a double tap leaves it paused
    assert (await client.post("/shop/controls/auto-accept", json={"enabled": False})).json()["auto_accept"] is False
    assert (await client.post("/shop/controls/auto-accept", json={"enabled": True})).json()["auto_accept"] is True


async def test_online_orders_open_and_closed(vendor, db_session):
    shop, client = vendor

    assert (await client.post("/shop/controls/online", json={"open": False})).json()["online_open"] is False
    assert (await shop_row(db_session, shop.id)).is_accepting_orders is False
    assert (await client.post("/shop/controls/online", json={"open": True})).json()["online_open"] is True


async def test_busy_adds_minutes_up_to_60_and_resets(vendor):
    _, client = vendor

    first = (await client.post("/shop/controls/busy", json={"add": 5})).json()
    assert (first["busy_extra_minutes"], first["effective_lead_minutes"]) == (5, 15)
    assert (await client.post("/shop/controls/busy", json={"add": 10})).json()["busy_extra_minutes"] == 15
    for _ in range(5):
        last = (await client.post("/shop/controls/busy", json={"add": 10})).json()
    assert last["busy_extra_minutes"] == 60
    assert (await client.post("/shop/controls/busy", json={"reset": True})).json()["busy_extra_minutes"] == 0


@pytest.mark.parametrize("body", [{"add": 7}, {}, {"add": 5, "reset": True}, {"reset": False}])
async def test_busy_takes_plus_5_plus_10_or_reset(vendor, body):
    _, client = vendor

    assert (await client.post("/shop/controls/busy", json=body)).status_code == 422


async def test_controls_need_staff_and_touch_only_their_shop(factory, make_client, vendor, db_session):
    shop, _ = vendor
    other = await factory.shop("Other")
    other_staff = await factory.staff(other)
    anonymous = await make_client()
    outsider = await make_client()
    outsider.headers.update(factory.staff_headers(other_staff))

    assert (await anonymous.post("/shop/controls/limit", json={"delta": 1})).status_code in (401, 403)
    await outsider.post("/shop/controls/limit", json={"delta": 1})

    assert (await shop_row(db_session, shop.id)).max_orders_per_slot == 10
    assert (await shop_row(db_session, other.id)).max_orders_per_slot == 11
