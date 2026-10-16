"""
Vendor shop settings (/shop/settings): slot length, prep time, pickup instructions, opening
hours with breaks and peak limits. A break (two ranges on one day) has no slots: the timeline
skips it and a booking inside it is refused. Frozen moment: Thursday 15 Jan 2026, 12:07 IST.
"""
from datetime import datetime, time, timedelta, timezone

import pytest

import app.api.shop_slots as shop_slots
from app.models import OrderStatus
from app.slots.availability import shop_has_slots_today, slots_for_today
from app.slots.booking import NotBookable, book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
THURSDAY = 3


def every_day(*ranges):
    return [{"weekday": d, "opens_at": o, "closes_at": c} for d in range(7) for o, c in ranges]


SETTINGS = {
    "slot_length_minutes": 15,
    "prep_lead_minutes": 10,
    "pickup_instructions": "Counter 2, show the QR code",
    "opening_hours": every_day(("09:00", "12:00"), ("13:00", "17:00")),   # lunch break 12:00-13:00
    "capacity_rules": [{"weekday": None, "starts_at": "13:00", "ends_at": "14:00", "max_orders": 20}],
}


@pytest.fixture
async def vendor(factory, make_client, monkeypatch):
    monkeypatch.setattr(shop_slots, "now_utc", lambda: NOW)
    shop = await factory.shop("Break Cafe")
    staff = await factory.staff(shop)
    client = await make_client()
    client.headers.update(factory.staff_headers(staff))
    return shop, client


async def test_settings_roundtrip(vendor):
    _, client = vendor

    saved = await client.put("/shop/settings", json=SETTINGS)

    assert saved.status_code == 200, saved.text
    body = (await client.get("/shop/settings")).json()
    assert body == saved.json()
    assert body["hours_configured"] is True
    assert (body["slot_length_minutes"], body["prep_lead_minutes"], body["pickup_instructions"]) == (
        15, 10, "Counter 2, show the QR code")
    assert [h for h in body["opening_hours"] if h["weekday"] == THURSDAY] == [
        {"weekday": THURSDAY, "opens_at": "09:00", "closes_at": "12:00"},
        {"weekday": THURSDAY, "opens_at": "13:00", "closes_at": "17:00"}]
    [rule] = body["capacity_rules"]
    assert {k: rule[k] for k in ("weekday", "starts_at", "ends_at", "max_orders")} == {
        "weekday": None, "starts_at": "13:00", "ends_at": "14:00", "max_orders": 20}


async def test_settings_replace_hours_as_a_whole(vendor):
    _, client = vendor
    await client.put("/shop/settings", json=SETTINGS)

    body = (await client.put("/shop/settings", json={**SETTINGS, "pickup_instructions": "  ",
                                                     "opening_hours": every_day(("10:00", "14:00")),
                                                     "capacity_rules": []})).json()

    assert len(body["opening_hours"]) == 7
    assert (body["capacity_rules"], body["pickup_instructions"]) == ([], None)


@pytest.mark.parametrize("change", [
    {"slot_length_minutes": 25},
    {"prep_lead_minutes": -1},
    {"prep_lead_minutes": 121},
    {"pickup_instructions": "x" * 201},
    {"opening_hours": [{"weekday": 7, "opens_at": "09:00", "closes_at": "17:00"}]},
    {"opening_hours": [{"weekday": 0, "opens_at": "17:00", "closes_at": "09:00"}]},
    {"opening_hours": [{"weekday": 0, "opens_at": "09:00", "closes_at": "09:00"}]},
    {"opening_hours": [{"weekday": 0, "opens_at": "09:00:30", "closes_at": "17:00"}]},
    {"opening_hours": every_day(("09:00", "13:00"), ("12:30", "17:00"))},   # overlap
    {"opening_hours": every_day(("09:00", "13:00"), ("09:00", "13:00"))},   # same range twice
    {"capacity_rules": [{"starts_at": "14:00", "ends_at": "13:00", "max_orders": 5}]},
    {"capacity_rules": [{"starts_at": "13:00", "ends_at": "14:00", "max_orders": 201}]},
    {"shop_id": "00000000-0000-0000-0000-000000000000"},
])
async def test_settings_validation(vendor, change):
    _, client = vendor

    assert (await client.put("/shop/settings", json={**SETTINGS, **change})).status_code == 422


async def test_touching_ranges_are_allowed(vendor):
    _, client = vendor

    resp = await client.put("/shop/settings", json={**SETTINGS, "opening_hours": every_day(("09:00", "12:00"),
                                                                                          ("12:00", "17:00"))})
    assert resp.status_code == 200


async def test_break_has_no_slots_in_timeline_or_booking(vendor, factory, db_session):
    shop, client = vendor
    item = await factory.menu_item(shop, "Veg Thali", "80.00")
    await client.put("/shop/settings", json=SETTINGS)

    starts = [s["starts_at"] for s in (await client.get("/shop/slots")).json()]
    assert "11:45" in starts and "13:00" in starts
    assert not any("12:00" <= s < "13:00" for s in starts)

    await db_session.refresh(shop)
    bookable = [v.slot.start for v in await slots_for_today(db_session, shop, None, NOW)]
    assert bookable[0] == time(13, 0)      # 12:07 + 10 min lead falls in the break
    with pytest.raises(NotBookable) as err:
        await book_order(db_session, shop_id=shop.id, slot=SlotTime(time(12, 30), time(12, 45)),
                         phone="919800000001", cart={item.id: 1}, now_utc=NOW)
    assert err.value.reason == "not_bookable"
    result = await book_order(db_session, shop_id=shop.id, slot=SlotTime(time(13, 0), time(13, 15)),
                              phone="919800000001", cart={item.id: 1}, now_utc=NOW)
    assert result.order.status == OrderStatus.awaiting_payment


async def test_closed_weekday_and_empty_hours(vendor):
    _, client = vendor
    not_thursday = [r for r in every_day(("09:00", "17:00")) if r["weekday"] != THURSDAY]

    await client.put("/shop/settings", json={**SETTINGS, "opening_hours": not_thursday})
    assert (await client.get("/shop/slots")).json() == []

    body = (await client.put("/shop/settings", json={**SETTINGS, "opening_hours": []})).json()
    assert body["hours_configured"] is False
    assert (await client.get("/shop/slots")).json() == []        # no hours at all: closed for online orders


async def test_shop_without_hours_is_closed_for_online_orders(factory, make_client, db_session):
    shop = await factory.shop("New Cafe", hours=False)
    item = await factory.menu_item(shop, "Tea", "10.00")
    client = await make_client()
    client.headers.update(factory.staff_headers(await factory.staff(shop)))

    assert (await client.get("/shop/settings")).json()["hours_configured"] is False
    assert (await client.get("/shop/slots")).json() == []
    assert await slots_for_today(db_session, shop, None, NOW) == []
    assert not await shop_has_slots_today(db_session, shop, NOW)
    with pytest.raises(NotBookable):
        await book_order(db_session, shop_id=shop.id, slot=SlotTime(time(13, 0), time(13, 15)),
                         phone="919800000001", cart={item.id: 1}, now_utc=NOW)

    await client.put("/shop/settings", json=SETTINGS)
    assert (await client.get("/shop/settings")).json()["hours_configured"] is True
    await db_session.refresh(shop)
    assert await shop_has_slots_today(db_session, shop, NOW)


async def test_prep_time_moves_first_bookable_slot(vendor, db_session):
    shop, client = vendor

    await client.put("/shop/settings", json={**SETTINGS, "opening_hours": every_day(("09:00", "17:00")),
                                             "prep_lead_minutes": 40})

    await db_session.refresh(shop)
    first = (await slots_for_today(db_session, shop, None, NOW))[0]
    assert first.slot.start == time(13, 0)   # 12:07 + 40 = 12:47, next slot 13:00
