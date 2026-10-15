"""next_order_number: per-shop numbers that restart every IST day and never repeat."""
from datetime import date, datetime, timedelta, timezone

from app.orders.numbers import next_order_number

IST = timezone(timedelta(hours=5, minutes=30))


async def test_numbers_count_up_per_shop_and_restart_each_day(factory, db_session):
    shop_a = await factory.shop("A")
    shop_b = await factory.shop("B")
    day = date(2026, 1, 15)

    got = [
        await next_order_number(db_session, shop_a.id, day),
        await next_order_number(db_session, shop_a.id, day),
        await next_order_number(db_session, shop_b.id, day),
        await next_order_number(db_session, shop_a.id, day + timedelta(days=1)),
        await next_order_number(db_session, shop_a.id, day),
    ]

    assert got == [1, 2, 1, 1, 3]


async def test_numbers_continue_after_orders_placed_before_the_counter_existed(factory, db_session):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    existing = await factory.order(shop, item)
    existing.order_number = 7
    await db_session.commit()

    today = datetime.now(IST).date()

    assert await next_order_number(db_session, shop.id, today) == 8
    assert await next_order_number(db_session, shop.id, today) == 9


async def test_default_day_is_today_in_ist(factory, db_session):
    shop = await factory.shop()
    today = datetime.now(IST).date()

    first = await next_order_number(db_session, shop.id)

    assert first == 1
    assert await next_order_number(db_session, shop.id, today) == 2
