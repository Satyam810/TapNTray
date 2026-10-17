"""Defaults and constraints of the pickup-slot columns and tables (SQLite, models via create_all)."""
import uuid
from datetime import date, time

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Order, PickupSlot, Shop, ShopCapacityRule, ShopOpeningHours


async def test_new_shop_gets_slot_defaults(factory, db_session):
    shop_id = (await factory.shop()).id
    db_session.expire_all()

    fresh = await db_session.get(Shop, shop_id)

    assert (fresh.slot_length_minutes, fresh.max_orders_per_slot, fresh.prep_lead_minutes,
            fresh.busy_extra_minutes, fresh.auto_accept_enabled) == (15, 10, 10, 0, True)


async def test_new_order_has_no_slot_and_no_payment(factory, db_session):
    shop = await factory.shop()
    order_id = (await factory.order(shop, await factory.menu_item(shop))).id
    db_session.expire_all()

    fresh = await db_session.get(Order, order_id)

    assert (fresh.pickup_slot_id, fresh.accept_mode, fresh.razorpay_payment_id) == (None, None, None)


async def test_pickup_slot_is_unique_per_shop_day_and_start(factory, db_session):
    shop = await factory.shop()
    day = date(2026, 1, 15)
    db_session.add(PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=day, starts_at=time(12), ends_at=time(12, 15)))
    await db_session.commit()

    db_session.add(PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=day, starts_at=time(12), ends_at=time(12, 15)))
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.parametrize("bad", [
    {"weekday": 7},
    {"opens_at": time(17), "closes_at": time(9)},
])
async def test_opening_hours_checks(factory, db_session, bad):
    shop = await factory.shop(hours=False)
    values = {"weekday": 0, "opens_at": time(9), "closes_at": time(17), **bad}
    db_session.add(ShopOpeningHours(id=uuid.uuid4(), shop_id=shop.id, **values))

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_capacity_rule_rejects_negative_limit(factory, db_session):
    shop = await factory.shop()
    db_session.add(ShopCapacityRule(id=uuid.uuid4(), shop_id=shop.id, weekday=None,
                                    starts_at=time(12), ends_at=time(14), max_orders=-1))

    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.parametrize("column, value", [
    ("slot_length_minutes", 25),
    ("max_orders_per_slot", 0),
    ("prep_lead_minutes", 121),
    ("busy_extra_minutes", 61),
])
async def test_shop_slot_settings_are_range_checked(factory, db_session, column, value):
    shop = await factory.shop()
    setattr(shop, column, value)

    with pytest.raises(IntegrityError):
        await db_session.commit()
