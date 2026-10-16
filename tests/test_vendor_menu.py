"""
Vendor menu API (/menu): categories, item create/edit with validation and duplicate warnings,
out of stock today (back at 06:00 IST), inactive toggle, delete vs deactivate, bulk price and
stock, menu check and change history. The bot reads the same rows, so changes show at once;
existing orders keep price_at_order_time.
"""
import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.bot.catalog import list_categories as bot_categories
from app.bot.catalog import list_item_variants, list_menu_items
from app.menu.stock import is_sellable, stock_day
from app.models import Category, MenuChange, MenuItem, OrderItem
from app.slots.booking import NotBookable, book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture
async def vendor(factory, make_client):
    shop = await factory.shop("Menu Cafe")
    staff = await factory.staff(shop, username="ravi")
    client = await make_client()
    client.headers.update(factory.staff_headers(staff))
    return shop, client


async def new_category(client, name="Meals") -> dict:
    resp = await client.post("/menu/categories", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def new_item(client, **fields) -> dict:
    body = {"name": "Veg Thali", "current_price": "80.00", **fields}
    resp = await client.post("/menu", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def row(db, model, id_):
    return (await db.execute(select(model).where(model.id == id_).execution_options(populate_existing=True))
            ).scalar_one_or_none()


async def changes(db) -> list[tuple]:
    rows = (await db.execute(select(MenuChange).order_by(MenuChange.created_at, MenuChange.field))).scalars()
    return [(c.subject, c.field, c.old_value, c.new_value) for c in rows]


# ── categories ──

async def test_category_create_rename_hide_and_list(vendor, db_session):
    shop, client = vendor
    meals = await new_category(client, "  Meals ")
    snacks = await new_category(client, "Snacks")

    assert (meals["name"], meals["display_order"], snacks["display_order"]) == ("Meals", 0, 1)
    renamed = (await client.patch(f"/menu/categories/{meals['id']}", json={"name": "Thalis"})).json()
    hidden = (await client.patch(f"/menu/categories/{snacks['id']}", json={"is_active": False})).json()
    assert (renamed["name"], hidden["is_active"]) == ("Thalis", False)
    assert [c.name for c in await bot_categories(db_session, shop.id)] == ["Thalis"]   # hidden one gone from the bot
    listed = (await client.get("/menu/categories")).json()
    assert [(c["name"], c["is_active"], c["item_count"]) for c in listed] == [("Thalis", True, 0),
                                                                             ("Snacks", False, 0)]


async def test_category_duplicate_name_is_409(vendor):
    _, client = vendor
    await new_category(client, "Meals")
    other = await new_category(client, "Snacks")

    assert (await client.post("/menu/categories", json={"name": "meals"})).status_code == 409
    assert (await client.patch(f"/menu/categories/{other['id']}", json={"name": "MEALS"})).status_code == 409


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {}, {"name": "x", "shop_id": "abc"}])
async def test_category_validation(vendor, body):
    _, client = vendor

    assert (await client.post("/menu/categories", json=body)).status_code == 422


async def test_category_reorder(vendor, db_session):
    shop, client = vendor
    a, b, c = [await new_category(client, n) for n in ("A", "B", "C")]

    resp = await client.put("/menu/categories/order", json={"ids": [c["id"], a["id"], b["id"]]})

    assert [x["name"] for x in resp.json()] == ["C", "A", "B"]
    assert [x.name for x in await bot_categories(db_session, shop.id)] == ["C", "A", "B"]
    missing = await client.put("/menu/categories/order", json={"ids": [c["id"], a["id"]]})
    twice = await client.put("/menu/categories/order", json={"ids": [c["id"], a["id"], a["id"], b["id"]]})
    assert (missing.status_code, twice.status_code) == (422, 422)


# ── items ──

async def test_item_create_with_all_fields(vendor):
    _, client = vendor
    meals = await new_category(client)

    item = await new_item(client, name=" Paneer Butter Masala Full Plate ", display_name="Paneer Masala",
                          variant="Full", category_id=meals["id"])

    assert {k: item[k] for k in ("name", "display_name", "variant", "current_price", "category_id",
                                 "is_active", "out_of_stock_today", "warnings")} == {
        "name": "Paneer Butter Masala Full Plate", "display_name": "Paneer Masala", "variant": "Full",
        "current_price": "80.00", "category_id": meals["id"], "is_active": True, "out_of_stock_today": False,
        "warnings": []}


@pytest.mark.parametrize("fields", [
    {"current_price": "0"},
    {"current_price": "-5"},
    {"current_price": "12.345"},
    {"name": ""},
    {"name": "   "},
    {"display_name": "x" * 25},
    {"display_name": ""},
    {"shop_id": "00000000-0000-0000-0000-000000000000"},
])
async def test_item_create_validation(vendor, fields):
    _, client = vendor

    resp = await client.post("/menu", json={"name": "Veg Thali", "current_price": "80.00", **fields})

    assert resp.status_code == 422


@pytest.mark.parametrize("fields", [{"name": None}, {"current_price": None}, {"current_price": "0.00"},
                                    {"display_name": "y" * 25}, {"is_active": None}])
async def test_item_edit_validation(vendor, fields):
    _, client = vendor
    item = await new_item(client)

    assert (await client.put(f"/menu/{item['id']}", json=fields)).status_code == 422


async def test_item_edit_and_move_category_logs_history(vendor, db_session):
    _, client = vendor
    meals = await new_category(client, "Meals")
    combos = await new_category(client, "Combos")
    item = await new_item(client, category_id=meals["id"])

    resp = await client.put(f"/menu/{item['id']}", json={
        "name": "Veg Thali", "display_name": "Thali", "variant": "Large", "current_price": "95.50",
        "category_id": combos["id"]})

    body = resp.json()
    assert (body["display_name"], body["variant"], body["current_price"], body["category_id"]) == (
        "Thali", "Large", "95.50", combos["id"])
    logged = {(f, o, n) for s, f, o, n in await changes(db_session) if s == "Veg Thali"}
    assert {("price", "80.00", "95.50"), ("category", "Meals", "Combos"), ("display_name", None, "Thali"),
            ("variant", None, "Large"), ("created", None, "80.00")} == logged   # unchanged name not logged


async def test_old_dashboard_payload_still_works(vendor):
    _, client = vendor
    item = await new_item(client, is_active=True, prep_time_minutes=None)

    resp = await client.put(f"/menu/{item['id']}", json={"name": "Veg Thali", "current_price": "85.00",
                                                         "is_active": True, "prep_time_minutes": None})
    assert resp.status_code == 200
    assert (await client.get("/menu")).json()[0]["current_price"] == "85.00"


async def test_duplicate_name_is_a_warning_not_an_error(vendor):
    _, client = vendor
    first = await new_item(client, name="Cold Coffee")
    other_variant = await new_item(client, name="Cold Coffee", variant="Large")

    second = await new_item(client, name="cold coffee ")

    assert other_variant["warnings"] == []
    [warning] = second["warnings"]
    assert (warning["code"], warning["item_ids"]) == ("duplicate_name", [first["id"]])
    renamed = (await client.put(f"/menu/{other_variant['id']}", json={"variant": None})).json()
    assert len(renamed["warnings"][0]["item_ids"]) == 2


async def test_item_in_another_shops_category_is_404(vendor, factory, db_session):
    _, client = vendor
    other = await factory.shop("Other")
    foreign = Category(shop_id=other.id, name="Theirs")
    db_session.add(foreign)
    await db_session.commit()
    item = await new_item(client)

    assert (await client.post("/menu", json={"name": "X", "current_price": "10", "category_id": str(foreign.id)})
            ).status_code == 404
    assert (await client.put(f"/menu/{item['id']}", json={"category_id": str(foreign.id)})).status_code == 404


# ── stock and active ──

async def test_out_of_stock_today_hides_item_from_bot_and_booking(vendor, db_session):
    shop, client = vendor
    meals = await new_category(client)
    item = await new_item(client, category_id=meals["id"])

    out = (await client.post(f"/menu/{item['id']}/stock", json={"in_stock": False})).json()

    assert out["out_of_stock_today"] is True
    assert await list_menu_items(db_session, uuid.UUID(meals["id"])) == []
    assert await list_item_variants(db_session, uuid.UUID(meals["id"]), "Veg Thali") == []
    with pytest.raises(NotBookable) as err:
        await book_order(db_session, shop_id=shop.id, slot=SlotTime(time(12, 30), time(12, 45)),
                         phone="919800000001", cart={uuid.UUID(item["id"]): 1}, now_utc=datetime.now(timezone.utc))
    assert err.value.reason == "bad_cart"

    back = (await client.post(f"/menu/{item['id']}/stock", json={"in_stock": True})).json()
    assert back["out_of_stock_today"] is False
    assert [i.name for i in await list_menu_items(db_session, uuid.UUID(meals["id"]))] == ["Veg Thali"]


async def test_out_of_stock_resets_at_next_6am(vendor, db_session):
    shop, client = vendor
    meals = await new_category(client)
    item = await new_item(client, category_id=meals["id"])
    await client.post(f"/menu/{item['id']}/stock", json={"in_stock": False})

    saved = await row(db_session, MenuItem, uuid.UUID(item["id"]))
    assert saved.out_of_stock_on == stock_day()
    saved.out_of_stock_on = stock_day() - timedelta(days=1)       # marked during the previous stock day
    await db_session.commit()

    assert [i.name for i in await list_menu_items(db_session, uuid.UUID(meals["id"]))] == ["Veg Thali"]
    assert (await client.get("/menu")).json()[0]["out_of_stock_today"] is False


@pytest.mark.parametrize("ist, day", [
    ((2026, 10, 17, 5, 59), (2026, 10, 16)),
    ((2026, 10, 17, 6, 0), (2026, 10, 17)),
    ((2026, 10, 17, 23, 59), (2026, 10, 17)),
    ((2026, 10, 18, 2, 0), (2026, 10, 17)),
])
def test_stock_day_turns_at_6am_ist(ist, day):
    now = datetime(*ist, tzinfo=IST).astimezone(timezone.utc)

    assert stock_day(now) == datetime(*day).date()


def test_marked_at_2am_is_back_at_6am_same_morning():
    marked = datetime(2026, 10, 17, 2, 0, tzinfo=IST).astimezone(timezone.utc)
    item = MenuItem(name="Tea", current_price=Decimal("10"), is_active=True, out_of_stock_on=stock_day(marked))

    assert not is_sellable(item, marked + timedelta(hours=3, minutes=59))
    assert is_sellable(item, marked + timedelta(hours=4))


async def test_inactive_toggle(vendor, db_session):
    _, client = vendor
    meals = await new_category(client)
    item = await new_item(client, category_id=meals["id"])

    off = (await client.post(f"/menu/{item['id']}/active", json={"active": False})).json()
    assert off["is_active"] is False
    assert await list_menu_items(db_session, uuid.UUID(meals["id"])) == []
    assert (await client.post(f"/menu/{item['id']}/active", json={"active": "no"})).status_code == 422
    assert (await client.post(f"/menu/{item['id']}/active", json={"active": True})).json()["is_active"] is True


async def test_delete_never_ordered_item(vendor, db_session):
    _, client = vendor
    item = await new_item(client)

    body = (await client.delete(f"/menu/{item['id']}")).json()

    assert body["action"] == "deleted"
    assert await row(db_session, MenuItem, uuid.UUID(item["id"])) is None
    assert ("Veg Thali", "deleted", "Veg Thali", None) in await changes(db_session)


async def test_delete_ordered_item_makes_it_inactive(vendor, factory, db_session):
    shop, client = vendor
    item = await new_item(client)
    await factory.order(shop, await row(db_session, MenuItem, uuid.UUID(item["id"])))

    body = (await client.delete(f"/menu/{item['id']}")).json()

    assert body["action"] == "deactivated"
    assert (await row(db_session, MenuItem, uuid.UUID(item["id"]))).is_active is False


# ── bulk ──

async def test_bulk_price_by_amount_and_percent(vendor):
    _, client = vendor
    tea = await new_item(client, name="Tea", current_price="10.00")
    dosa = await new_item(client, name="Dosa", current_price="55.00")
    ids = [tea["id"], dosa["id"]]

    up = (await client.post("/menu/bulk/price", json={"item_ids": ids, "amount": "5"})).json()
    assert {i["name"]: i["current_price"] for i in up} == {"Tea": "15.00", "Dosa": "60.00"}

    pct = (await client.post("/menu/bulk/price", json={"item_ids": ids, "percent": "-12.5"})).json()
    assert {i["name"]: i["current_price"] for i in pct} == {"Tea": "13.13", "Dosa": "52.50"}


async def test_bulk_price_never_reaches_zero(vendor, db_session):
    _, client = vendor
    tea = await new_item(client, name="Tea", current_price="10.00")
    dosa = await new_item(client, name="Dosa", current_price="55.00")

    resp = await client.post("/menu/bulk/price", json={"item_ids": [tea["id"], dosa["id"]], "amount": "-10"})

    assert resp.status_code == 422
    assert "Tea" in resp.json()["detail"]
    assert (await row(db_session, MenuItem, uuid.UUID(dosa["id"]))).current_price == Decimal("55.00")   # all or nothing


@pytest.mark.parametrize("body", [{"amount": "5", "percent": "5"}, {}, {"amount": "0"}, {"percent": "-100"},
                                  {"percent": "501"}])
async def test_bulk_price_validation(vendor, body):
    _, client = vendor
    tea = await new_item(client, name="Tea", current_price="10.00")

    assert (await client.post("/menu/bulk/price", json={"item_ids": [tea["id"]], **body})).status_code == 422
    assert (await client.post("/menu/bulk/price", json={"item_ids": [], "amount": "1"})).status_code == 422


async def test_bulk_stock(vendor, db_session):
    _, client = vendor
    meals = await new_category(client)
    tea = await new_item(client, name="Tea", current_price="10.00", category_id=meals["id"])
    dosa = await new_item(client, name="Dosa", current_price="55.00", category_id=meals["id"])

    out = (await client.post("/menu/bulk/stock", json={"item_ids": [tea["id"], dosa["id"]], "in_stock": False}))
    assert all(i["out_of_stock_today"] for i in out.json())
    assert await list_menu_items(db_session, uuid.UUID(meals["id"])) == []
    await client.post("/menu/bulk/stock", json={"item_ids": [tea["id"]], "in_stock": True})
    assert [i.name for i in await list_menu_items(db_session, uuid.UUID(meals["id"]))] == ["Tea"]


# ── prices: bot sees the new one, old orders keep theirs ──

async def test_price_change_shows_in_bot_but_old_orders_keep_their_price(vendor, factory, db_session):
    shop, client = vendor
    meals = await new_category(client)
    item = await new_item(client, category_id=meals["id"])
    order = await factory.order(shop, await row(db_session, MenuItem, uuid.UUID(item["id"])))

    await client.put(f"/menu/{item['id']}", json={"current_price": "90.00"})

    [listed] = await list_item_variants(db_session, uuid.UUID(meals["id"]), "Veg Thali")
    await db_session.refresh(listed)
    assert listed.current_price == Decimal("90.00")
    line = (await db_session.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalar_one()
    assert line.price_at_order_time == Decimal("80.00")


# ── check and history ──

async def test_menu_check_finds_problems(vendor, db_session):
    shop, client = vendor
    await new_item(client, name="Cold Coffee", current_price="40.00")
    await new_item(client, name="cold coffee", current_price="45.00")
    await new_item(client, name="Masala Chai", current_price="15.00")
    await new_item(client, name="Masala Chai", current_price="15.00")
    await new_item(client, name="Paneer Butter Masala Full Plate")
    await new_item(client, name="Paneer Butter Masala With Rice", display_name="Paneer Rice")
    zero = MenuItem(shop_id=shop.id, name="Free Water", current_price=Decimal("0"))
    db_session.add(zero)
    await db_session.commit()

    body = (await client.get("/menu/check")).json()

    codes = sorted(p["code"] for p in body["problems"])
    assert body["ok"] is False
    assert codes == ["duplicate", "duplicate", "long_name", "price_mismatch", "zero_price"]
    long = next(p for p in body["problems"] if p["code"] == "long_name")
    assert len(long["item_ids"]) == 1
    mismatch = next(p for p in body["problems"] if p["code"] == "price_mismatch")
    assert "₹40.00, ₹45.00" in mismatch["message"]


async def test_menu_check_ok(vendor):
    _, client = vendor
    await new_item(client)

    assert (await client.get("/menu/check")).json() == {"ok": True, "problems": []}


async def test_history_lists_who_when_what(vendor, db_session):
    _, client = vendor
    item = await new_item(client)
    await client.post(f"/menu/{item['id']}/stock", json={"in_stock": False})
    await client.put(f"/menu/{item['id']}", json={"current_price": "85.00"})

    rows = (await client.get("/menu/history")).json()

    assert {(r["staff"], r["subject"], r["field"], r["old"], r["new"]) for r in rows} == {
        ("ravi", "Veg Thali", "created", None, "80.00"),
        ("ravi", "Veg Thali", "out_of_stock_today", "no", "yes"),
        ("ravi", "Veg Thali", "price", "80.00", "85.00"),
    }
    assert all(r["at"] for r in rows)
    assert len((await client.get("/menu/history?limit=1")).json()) == 1
