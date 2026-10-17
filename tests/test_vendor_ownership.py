"""
Every vendor dashboard route needs a staff token (401 without one) and only ever touches the
staff member's own shop: vendor A naming shop B's item, category or order gets 404 (403 for the
older /orders routes), and shop B's rows stay as they were. Routes without ids are scoped by the
token alone, so A's calls never show or change B's data.

test_every_dashboard_route_is_covered fails when a route is added under these prefixes without
being listed here.
"""
import re
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.main import app
from app.models import Category, MenuItem, Order, OrderStatus, Shop

PREFIXES = ("/menu", "/shop/slots", "/shop/settings", "/shop/reports")
PUBLIC = {("GET", "/menu/public/search")}

# (method, path, body); {item}, {category}, {order} are shop B's ids
ROUTES = [
    ("GET", "/menu", None),
    ("POST", "/menu", {"name": "X", "current_price": "10.00", "category_id": "{category}"}),
    ("GET", "/menu/check", None),
    ("GET", "/menu/history", None),
    ("GET", "/menu/categories", None),
    ("POST", "/menu/categories", {"name": "New"}),
    ("PUT", "/menu/categories/order", {"ids": ["{category}"]}),
    ("PATCH", "/menu/categories/{category}", {"name": "Mine now"}),
    ("PUT", "/menu/{item}", {"current_price": "1.00"}),
    ("PUT", "/menu/{item}/stock", {"mode": "manual"}),
    ("POST", "/menu/{item}/active", {"active": False}),
    ("DELETE", "/menu/{item}", None),
    ("POST", "/menu/bulk/price", {"item_ids": ["{item}"], "amount": "5"}),
    ("POST", "/menu/bulk/stock", {"item_ids": ["{item}"], "mode": "manual"}),
    ("GET", "/shop/slots", None),
    ("PUT", "/shop/slots/{hhmm}/limit", {"max_orders": 0}),
    ("GET", "/shop/slots/prep-list", None),
    ("GET", "/shop/slots/requests", None),
    ("GET", "/shop/settings", None),
    ("PUT", "/shop/settings", {"slot_length_minutes": 30, "prep_lead_minutes": 0, "opening_hours": []}),
    ("GET", "/shop/reports", None),
]
WITH_IDS = {
    ("POST", "/menu"): 404,
    ("PUT", "/menu/categories/order"): 404,
    ("PATCH", "/menu/categories/{category}"): 404,
    ("PUT", "/menu/{item}"): 404,
    ("PUT", "/menu/{item}/stock"): 404,
    ("POST", "/menu/{item}/active"): 404,
    ("DELETE", "/menu/{item}"): 404,
    ("POST", "/menu/bulk/price"): 404,
    ("POST", "/menu/bulk/stock"): 404,
}
# Order actions on shop B's order (transition_order inside)
ORDER_ACTIONS = ["/orders/{order}/accept", "/orders/{order}/reject", "/orders/{order}/start-preparing"]


def shape(path: str) -> str:
    """The path with every {parameter} name blanked, so /menu/{item_id} matches /menu/{item}."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def fill(value, ids: dict):
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, list):
        return [fill(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, ids) for k, v in value.items()}
    return value


@pytest.fixture
async def two_shops(factory, make_client, db_session):
    shop_a, shop_b = await factory.shop("Shop A"), await factory.shop("Shop B")
    staff_a = await factory.staff(shop_a)
    category_b = Category(id=uuid.uuid4(), shop_id=shop_b.id, name="B Meals")
    db_session.add(category_b)
    await db_session.commit()
    item_b = await factory.menu_item(shop_b, "B Thali", "80.00")
    item_b.category_id = category_b.id
    await db_session.commit()
    order_b = await factory.order(shop_b, item_b, status=OrderStatus.pending_vendor)
    client_a = await make_client()
    client_a.headers.update(factory.staff_headers(staff_a))
    ids = {"item": str(item_b.id), "category": str(category_b.id), "order": str(order_b.id), "hhmm": "1230"}
    return shop_b, client_a, ids


async def call(client, method, path, body, ids):
    return await client.request(method, fill(path, ids), json=fill(body, ids) if body is not None else None)


async def shop_b_snapshot(db, shop_b: Shop) -> tuple:
    items = (await db.execute(select(MenuItem.name, MenuItem.current_price, MenuItem.is_active,
                                     MenuItem.out_of_stock_until, MenuItem.out_of_stock_manual).where(MenuItem.shop_id == shop_b.id)
                              .execution_options(populate_existing=True))).all()
    cats = (await db.execute(select(Category.name, Category.is_active, Category.display_order)
                             .where(Category.shop_id == shop_b.id))).all()
    shop = (await db.execute(select(Shop.slot_length_minutes, Shop.prep_lead_minutes).where(Shop.id == shop_b.id)
                             )).one()
    orders = (await db.execute(select(Order.status).where(Order.shop_id == shop_b.id))).scalars().all()
    return items, cats, tuple(shop), orders


def test_every_dashboard_route_is_covered():
    served = {
        (method.upper(), shape(path))
        for path, operations in app.openapi()["paths"].items() if path.startswith(PREFIXES)
        for method in operations
    }
    listed = {(m, shape(p)) for m, p, _ in ROUTES}

    assert served - {(m, shape(p)) for m, p in PUBLIC} == listed


@pytest.mark.parametrize("method, path, body", ROUTES + [("POST", p, None) for p in ORDER_ACTIONS],
                         ids=lambda v: v if isinstance(v, str) else "")
async def test_route_needs_a_staff_token(client, method, path, body):
    ids = {"item": str(uuid.uuid4()), "category": str(uuid.uuid4()), "order": str(uuid.uuid4()), "hhmm": "1230"}

    assert (await call(client, method, path, body, ids)).status_code == 401


@pytest.mark.parametrize("method, path, body", ROUTES, ids=lambda v: v if isinstance(v, str) else "")
async def test_vendor_a_cannot_touch_shop_b(two_shops, db_session, method, path, body):
    shop_b, client_a, ids = two_shops
    before = await shop_b_snapshot(db_session, shop_b)

    resp = await call(client_a, method, path, body, ids)

    expected = WITH_IDS.get((method, path))
    if expected is not None:
        assert resp.status_code == expected, resp.text
    else:
        assert resp.status_code in (200, 201), resp.text
        assert "B Thali" not in resp.text and "B Meals" not in resp.text
    assert await shop_b_snapshot(db_session, shop_b) == before


@pytest.mark.parametrize("path", ORDER_ACTIONS)
async def test_vendor_a_cannot_answer_shop_b_requests(two_shops, db_session, path):
    shop_b, client_a, ids = two_shops

    resp = await call(client_a, "POST", path, None, ids)

    assert resp.status_code == 403
    assert (await shop_b_snapshot(db_session, shop_b))[3] == [OrderStatus.pending_vendor]


async def test_bulk_with_one_foreign_id_changes_nothing(two_shops, factory, db_session):
    shop_b, client_a, ids = two_shops
    shop_a_id = (await db_session.execute(select(Shop.id).where(Shop.name == "Shop A"))).scalar_one()
    own = await factory.menu_item(await db_session.get(Shop, shop_a_id), "A Tea", "10.00")

    resp = await client_a.post("/menu/bulk/price", json={"item_ids": [str(own.id), ids["item"]], "amount": "5"})

    assert resp.status_code == 404
    await db_session.refresh(own)
    assert own.current_price == Decimal("10.00")
