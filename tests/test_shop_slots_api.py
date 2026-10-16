"""
Vendor slot API (/shop/slots): today's timeline, per-slot limit override, prep list and open
requests. Frozen moment: Thursday 15 Jan 2026, 12:07 IST; default hours 09:00-17:00, 15-minute slots.
Accept vs auto-expire racing on Postgres: tests/test_vendor_requests_postgres.py.
"""
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

import app.api.shop_slots as shop_slots
from app.models import Order, OrderStatus
from app.slots.booking import NotBookable, book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
S1230 = SlotTime(time(12, 30), time(12, 45))
S1245 = SlotTime(time(12, 45), time(13, 0))


@pytest.fixture
def clock(monkeypatch):
    now = {"t": NOW}
    monkeypatch.setattr(shop_slots, "now_utc", lambda: now["t"])
    return now


@pytest.fixture
async def vendor(factory, make_client, clock):
    shop = await factory.shop("Slot Cafe")
    staff = await factory.staff(shop)
    client = await make_client()
    client.headers.update(factory.staff_headers(staff))
    return shop, client


@pytest.fixture
async def thali(factory, vendor):
    return await factory.menu_item(vendor[0], "Veg Thali", "80.00")


async def book(db, shop, item, slot=S1230, qty=1, phone="919876500001") -> Order:
    result = await book_order(db, shop_id=shop.id, slot=slot, phone=phone, cart={item.id: qty}, now_utc=NOW)
    await db.commit()
    return result.order


async def set_status(db, order: Order, to: OrderStatus) -> None:
    order.status = to
    await db.commit()


def at(timeline: list[dict], start: str) -> dict:
    return next(s for s in timeline if s["starts_at"] == start)


async def test_slots_timeline_counts(vendor, thali, db_session):
    shop, client = vendor
    shop.max_orders_per_slot = 2
    await db_session.commit()
    first = await book(db_session, shop, thali, phone="919800000001")
    await book(db_session, shop, thali, phone="919800000002")
    request = await book(db_session, shop, thali, phone="919800000003")
    await set_status(db_session, first, OrderStatus.confirmed)
    assert request.status == OrderStatus.pending_vendor

    timeline = (await client.get("/shop/slots")).json()

    assert len(timeline) == 32                  # 09:00-17:00, past slots included
    assert timeline[0]["starts_at"] == "09:00"
    slot = at(timeline, "12:30")
    assert {k: slot[k] for k in ("ends_at", "limit", "booked", "accepted_paid", "accepted_unpaid", "requests",
                                 "fill", "over_limit_by", "stopped")} == {
        "ends_at": "12:45", "limit": 2, "booked": 2, "accepted_paid": 1, "accepted_unpaid": 1, "requests": 1,
        "fill": "full", "over_limit_by": 0, "stopped": False}
    assert at(timeline, "12:45")["booked"] == 0


async def test_timeline_shows_over_limit_after_manual_accept(vendor, thali, db_session):
    shop, client = vendor
    shop.max_orders_per_slot = 1
    await db_session.commit()
    await book(db_session, shop, thali, phone="919800000001")
    request = await book(db_session, shop, thali, phone="919800000002")
    await set_status(db_session, request, OrderStatus.awaiting_payment)   # vendor accepted over the limit

    slot = at((await client.get("/shop/slots")).json(), "12:30")

    assert (slot["booked"], slot["over_limit_by"]) == (2, 1)


async def test_slot_limit_override_and_stop(vendor, thali, db_session):
    shop, client = vendor

    stopped = (await client.put("/shop/slots/1230/limit", json={"max_orders": 0})).json()
    assert (stopped["stopped"], stopped["fill"], stopped["limit_override"]) == (True, "stopped", 0)
    with pytest.raises(NotBookable) as err:
        await book(db_session, shop, thali)
    assert err.value.reason == "slot_stopped"

    three = (await client.put("/shop/slots/1230/limit", json={"max_orders": 3})).json()
    assert (three["limit"], three["stopped"]) == (3, False)

    normal = (await client.put("/shop/slots/1230/limit", json={"max_orders": None})).json()
    assert (normal["limit"], normal["limit_override"]) == (10, None)
    assert (await book(db_session, shop, thali)).status == OrderStatus.awaiting_payment


@pytest.mark.parametrize("hhmm", ["0905", "1700", "abcd", "2560", "123"])
async def test_slot_limit_unknown_slot_is_404(vendor, hhmm):
    _, client = vendor

    assert (await client.put(f"/shop/slots/{hhmm}/limit", json={"max_orders": 1})).status_code == 404


async def test_slot_limit_validation(vendor):
    _, client = vendor

    assert (await client.put("/shop/slots/1230/limit", json={"max_orders": -1})).status_code == 422
    assert (await client.put("/shop/slots/1230/limit", json={"max_orders": 201})).status_code == 422
    assert (await client.put("/shop/slots/1230/limit", json={})).status_code == 422


async def test_prep_list_paid_only(vendor, thali, factory, db_session):
    shop, client = vendor
    dosa = await factory.menu_item(shop, "Masala Dosa", "60.00")
    paid = await book(db_session, shop, thali, qty=2, phone="919800000001")
    unpaid = await book(db_session, shop, thali, phone="919800000002")
    later = await book(db_session, shop, dosa, slot=S1245, phone="919800000003")
    await set_status(db_session, paid, OrderStatus.confirmed)
    await set_status(db_session, later, OrderStatus.preparing)
    assert unpaid.status == OrderStatus.awaiting_payment

    prep = (await client.get("/shop/slots/prep-list")).json()

    assert [p["starts_at"] for p in prep] == ["12:30", "12:45"]
    assert [o["id"] for o in prep[0]["orders"]] == [str(paid.id)]
    assert prep[0]["items"] == [{"name": "Veg Thali", "variant": None, "qty": 2}]
    assert prep[1]["items"] == [{"name": "Masala Dosa", "variant": None, "qty": 1}]
    assert prep[1]["orders"][0]["status"] == "preparing"


async def test_requests_with_seconds_left(vendor, thali, clock, db_session):
    shop, client = vendor
    shop.max_orders_per_slot = 1
    await db_session.commit()
    await book(db_session, shop, thali, phone="919800000001")
    request = await book(db_session, shop, thali, qty=2, phone="919800000002")

    clock["t"] = NOW + timedelta(seconds=30)
    [row] = (await client.get("/shop/slots/requests")).json()

    assert row["id"] == str(request.id)
    assert row["expires_in_seconds"] == 90       # 2 minutes to answer, 30 s gone
    assert (row["slot_start"], row["slot_end"]) == ("12:30", "12:45")
    assert (row["slot_booked"], row["slot_limit"], row["over_limit_if_accepted"]) == (1, 1, True)
    assert row["items"] == [{"name": "Veg Thali", "variant": None, "qty": 2}]
    assert row["item_total"] == "160.00"

    clock["t"] = NOW + timedelta(minutes=5)
    assert (await client.get("/shop/slots/requests")).json()[0]["expires_in_seconds"] == 0


async def test_requests_skip_answered_orders(vendor, thali, db_session):
    shop, client = vendor
    shop.auto_accept_enabled = False
    await db_session.commit()
    request = await book(db_session, shop, thali)
    await set_status(db_session, request, OrderStatus.rejected)

    assert (await client.get("/shop/slots/requests")).json() == []


async def test_slot_routes_only_show_own_shop(vendor, factory, db_session, make_client):
    shop, client = vendor
    other = await factory.shop("Other Cafe")
    other_item = await factory.menu_item(other, "Burger", "90.00")
    order = await book(db_session, other, other_item)
    await set_status(db_session, order, OrderStatus.confirmed)

    assert (await client.get("/shop/slots/prep-list")).json() == []
    assert all(s["booked"] == 0 for s in (await client.get("/shop/slots")).json())
    rows = (await db_session.execute(select(Order.shop_id))).scalars().all()
    assert rows == [other.id]
