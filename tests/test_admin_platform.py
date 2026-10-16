"""Admin platform screens: pause, overview, analytics, heatmap, no-shows, audit viewer, CSV exports, data quality."""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest

from app.api.admin_platform import csv_cell
from app.models import OrderStatus
from app.slots.engine import IST


@pytest.fixture
async def admin_h(factory):
    admin, _ = await factory.admin()
    return factory.admin_headers(admin)


def today() -> str:
    return datetime.now(IST).date().isoformat()


async def test_pause_and_resume_are_audited_and_shown(client, factory, admin_h):
    paused = await client.put("/admin/platform/ordering", json={"paused": True}, headers=admin_h)
    state = await client.get("/admin/platform/ordering", headers=admin_h)
    overview = (await client.get("/admin/overview", headers=admin_h)).json()
    await client.put("/admin/platform/ordering", json={"paused": False}, headers=admin_h)
    audit = (await client.get("/admin/audit?entity_type=platform", headers=admin_h)).json()

    assert paused.json() == state.json() == {"paused": True}
    assert overview["ordering_paused"] is True
    assert [a["action"] for a in audit] == ["ordering_resumed", "ordering_paused"]
    assert audit[0]["admin_username"] == "root"


async def test_overview_and_analytics_count_paid_orders_by_shop_and_day(client, factory, admin_h):
    shop = await factory.shop("Cafe One")
    item = await factory.menu_item(shop, price="80.00")
    await factory.order(shop, item, status=OrderStatus.confirmed, qty=2)
    await factory.order(shop, item, status=OrderStatus.picked_up)
    await factory.order(shop, item, status=OrderStatus.payment_expired)        # never paid
    await factory.shop("No Hours", hours=False)

    overview = (await client.get("/admin/overview", headers=admin_h)).json()
    data = (await client.get(f"/admin/analytics?from={today()}&to={today()}", headers=admin_h)).json()

    assert (overview["orders_today"], overview["revenue_today"]) == (2, "240.00")
    assert [s["name"] for s in overview["hours_not_set"]] == ["No Hours"]
    assert overview["shops_by_status"]["onboarded"] == 2
    assert data["days"] == [{"date": today(), "shop_id": str(shop.id), "shop_name": "Cafe One",
                             "orders": 2, "revenue": "240.00"}]
    assert data["totals"] == {"orders": 2, "revenue": "240.00"}


@pytest.mark.parametrize("path, days", [("/admin/analytics", 93), ("/admin/slots/heatmap", 32)])
async def test_ranges_are_capped(client, admin_h, path, days):
    end = datetime.now(IST).date()
    start = end - timedelta(days=days - 1)

    resp = await client.get(f"{path}?from={start}&to={end}", headers=admin_h)

    assert resp.status_code == 422


async def test_heatmap_counts_by_pickup_hour_and_weekday(client, factory, admin_h):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item)
    ready = datetime.now(IST).replace(hour=13, minute=15, second=0, microsecond=0)
    order.ready_by = ready.astimezone(timezone.utc)
    await factory.session.commit()

    cells = (await client.get("/admin/slots/heatmap", headers=admin_h)).json()["cells"]

    assert cells == [{"weekday": ready.weekday(), "hour": 13, "orders": 1}]


async def test_no_shows_are_counted_per_phone_and_masked(client, factory, admin_h):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    for _ in range(2):
        await factory.order(shop, item, status=OrderStatus.abandoned, phone="919876511111")
    await factory.order(shop, item, status=OrderStatus.abandoned, phone="919876522222")
    await factory.order(shop, item, status=OrderStatus.picked_up, phone="919876533333")

    rows = (await client.get("/admin/no-shows?days=30&min=1", headers=admin_h)).json()
    twice = (await client.get("/admin/no-shows?min=2", headers=admin_h)).json()

    assert [(r["phone_masked"], r["no_shows"]) for r in rows] == [("+91******1111", 2), ("+91******2222", 1)]
    assert len(twice) == 1
    assert "9876511111" not in str(rows)


@pytest.mark.parametrize("value, expected", [
    ("=HYPERLINK(\"x\")", "'=HYPERLINK(\"x\")"), ("+1", "'+1"), ("-2", "'-2"), ("@SUM(A1)", "'@SUM(A1)"),
    ("\tx", "'\tx"), ("Dosa Point", "Dosa Point"), (None, ""), (12, "12"),
])
def test_csv_cells_cannot_start_a_formula(value, expected):
    assert csv_cell(value) == expected


async def test_csv_exports_are_injection_safe(client, factory, admin_h):
    shop = await factory.shop("=cmd|' /C calc'!A0")
    item = await factory.menu_item(shop)
    await factory.order(shop, item)

    orders = await client.get(f"/admin/exports/orders.csv?from={today()}&to={today()}", headers=admin_h)
    revenue = await client.get(f"/admin/exports/revenue.csv?from={today()}&to={today()}", headers=admin_h)

    for resp in (orders, revenue):
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(resp.text)))
        assert rows[1][1].startswith("'=")
    assert "9876500001" not in orders.text


async def test_menu_check_flags_problems_across_shops(client, factory, admin_h):
    shop = await factory.shop("Dupes")
    await factory.menu_item(shop, "Tea", "10.00")
    await factory.menu_item(shop, "tea", "12.00")
    await factory.shop("Clean")

    flagged = (await client.get("/admin/menu-check", headers=admin_h)).json()

    assert [f["shop_name"] for f in flagged] == ["Dupes"]
    assert {p["code"] for p in flagged[0]["problems"]} == {"duplicate", "price_mismatch"}


async def test_bot_tells_students_ordering_is_paused(db_session, factory):
    from app.admin.platform import set_ordering_paused
    from app.bot import messages
    from app.bot.handlers.shop import shop_unavailable
    shop = await factory.shop()
    await set_ordering_paused(db_session, True)
    await db_session.commit()

    assert await shop_unavailable(db_session, shop) == messages.ORDERING_PAUSED


async def test_shop_list_shows_default_commission_and_overview_lists_shops_without_login(
        client, factory, admin_h, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "PLATFORM_COMMISSION_PERCENT", 5.0)
    staffed = await factory.shop("Staffed")
    await factory.staff(staffed)
    await factory.shop("Nobody")

    shops = {s["name"]: s for s in (await client.get("/admin/shops", headers=admin_h)).json()}
    overview = (await client.get("/admin/overview", headers=admin_h)).json()

    assert (shops["Nobody"]["commission_effective"], shops["Nobody"]["commission_is_default"]) == ("5.00", True)
    assert [s["name"] for s in overview["shops_without_login"]] == ["Nobody"]
