"""Shop status in the bot: onboarded for everyone, demo only for DEMO_TEST_PHONES, hidden for nobody."""
import uuid
from decimal import Decimal

import pytest

from app.bot.catalog import list_area_shops
from app.bot.search import search
from app.models import Category, MenuItem, SubArea
from app.shops.visibility import is_demo_phone, viewing_as

TEST_PHONE = "919999900001"      # tests/conftest.py DEMO_TEST_PHONES
STUDENT = "919876500001"


async def shop_with_item(factory, db, name, status):
    shop = await factory.shop(name)
    shop.status, shop.is_active = status, status != "hidden"
    category = Category(id=uuid.uuid4(), shop_id=shop.id, name="Meals")
    db.add(category)
    await db.flush()
    db.add(MenuItem(id=uuid.uuid4(), shop_id=shop.id, category_id=category.id, name=f"{name} Thali",
                    current_price=Decimal("80.00")))
    await db.commit()
    return shop


@pytest.mark.parametrize("phone, expected", [
    (TEST_PHONE, True), ("+91 99999 00001", True), ("9999900001", True), (STUDENT, False), (None, False), ("", False),
])
def test_demo_phone_matches_last_ten_digits(phone, expected):
    assert is_demo_phone(phone) is expected


async def test_demo_shop_only_for_test_phones_and_hidden_for_nobody(db_session, factory):
    live = await shop_with_item(factory, db_session, "Live", "onboarded")
    demo = await shop_with_item(factory, db_session, "Demo", "demo")
    hidden = await shop_with_item(factory, db_session, "Gone", "hidden")
    # Put all three in one area
    area_id = (await db_session.get(SubArea, live.sub_area_id)).area_id
    for shop in (demo, hidden):
        (await db_session.get(SubArea, shop.sub_area_id)).area_id = area_id
    await db_session.commit()

    async def seen(phone):
        with viewing_as(phone):
            listed = {s.name for s in await list_area_shops(db_session, area_id)}
            found = {hit.shop.name for hit in (await search(db_session, "thali")).items}
        return listed, found

    assert await seen(STUDENT) == ({"Live"}, {"Live"})
    assert await seen(TEST_PHONE) == ({"Live", "Demo"}, {"Live", "Demo"})
    assert await seen(None) == ({"Live"}, {"Live"})
