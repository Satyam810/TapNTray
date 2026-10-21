"""Dashboards v6 read-only additions: /admin/me, the Shops row fields and /admin/overview/stats."""
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

from app.models import AuditLog, OrderStatus
from app.slots.engine import IST


@pytest.fixture
async def admin_h(factory):
    admin, _ = await factory.admin()
    return factory.admin_headers(admin)


async def test_me_names_the_signed_in_admin(client, admin_h):
    resp = await client.get("/admin/me", headers=admin_h)

    assert resp.status_code == 200
    assert resp.json() == {"username": "root"}


@pytest.mark.parametrize("path", ["/admin/me", "/admin/overview/stats"])
async def test_new_admin_reads_need_an_admin(client, factory, path):
    shop = await factory.shop()
    staff = await factory.staff(shop)

    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=factory.staff_headers(staff))).status_code in (401, 403)


async def test_shop_rows_show_open_now_hours_today_and_logins(client, factory, admin_h, monkeypatch):
    from app.api import admin_shops

    open_shop = await factory.shop("Open Cafe")
    closed = await factory.shop("No Hours Cafe", hours=False)
    await factory.staff(open_shop, username="opencafe")

    async def fake_open(db, shops, now):
        return {s.id for s in shops if s.id == open_shop.id}
    monkeypatch.setattr(admin_shops, "open_shop_ids", fake_open)

    rows = {r["name"]: r for r in (await client.get("/admin/shops", headers=admin_h)).json()}

    assert rows["Open Cafe"]["open_now"] is True
    assert rows["Open Cafe"]["hours_today"] == "9:00 AM – 5:00 PM"
    assert rows["Open Cafe"]["logins"] == ["opencafe"] and rows["Open Cafe"]["staff_count"] == 1
    assert rows["No Hours Cafe"]["open_now"] is False
    assert rows["No Hours Cafe"]["hours_today"] is None and rows["No Hours Cafe"]["hours_configured"] is False
    assert rows["No Hours Cafe"]["logins"] == [] and rows["No Hours Cafe"]["staff_count"] == 0
    assert str(closed.id) == rows["No Hours Cafe"]["id"]


async def test_shop_rows_open_now_uses_the_bot_test(client, factory, admin_h, monkeypatch):
    """open_now is the same open_shop_ids the bot and /shops use, never a guess from the hours alone."""
    from app.api import admin_shops
    from app.slots import availability

    assert admin_shops.open_shop_ids is availability.open_shop_ids
    shop = await factory.shop("Switched Off")
    shop.is_accepting_orders = False
    factory.session.add(shop)
    await factory.session.commit()

    row = next(r for r in (await client.get("/admin/shops", headers=admin_h)).json() if r["name"] == "Switched Off")

    assert row["open_now"] is False


async def test_stats_count_paid_orders_today_and_the_last_7_days(client, factory, admin_h):
    shop = await factory.shop("Cafe One")
    item = await factory.menu_item(shop, price="80.00")
    await factory.order(shop, item, status=OrderStatus.confirmed, qty=2)
    await factory.order(shop, item, status=OrderStatus.picked_up)
    await factory.order(shop, item, status=OrderStatus.payment_expired)        # never paid

    stats = (await client.get("/admin/overview/stats", headers=admin_h)).json()

    today = datetime.now(IST).date().isoformat()
    assert len(stats["days"]) == 7 and stats["days"][-1]["date"] == today
    assert stats["days"][-1]["orders"] == 2 and stats["days"][-1]["revenue"] == "240.00"
    assert sum(d["orders"] for d in stats["days"]) == 2
    assert (stats["orders_today"], stats["revenue_today"]) == (2, "240.00")
    # nothing a week ago: no comparison rather than a made-up one
    assert stats["orders_vs_last_week_pct"] is None and stats["revenue_vs_last_week_pct"] is None
    assert stats["ready_on_time_pct"] is None and stats["ready_on_time_vs_last_week"] is None
    assert stats["shops_onboarded"] == 1
    assert {o["status"] for o in stats["live_orders"]} == {"confirmed", "picked_up"}
    assert all(o["shop_name"] == "Cafe One" for o in stats["live_orders"])


async def test_stats_compare_with_the_same_time_last_week(client, factory, admin_h):
    shop = await factory.shop()
    item = await factory.menu_item(shop, price="100.00")
    await factory.order(shop, item, status=OrderStatus.picked_up)
    await factory.order(shop, item, status=OrderStatus.picked_up)
    earlier = await factory.order(shop, item, status=OrderStatus.picked_up)
    later = await factory.order(shop, item, status=OrderStatus.picked_up)
    now = datetime.now(timezone.utc)
    earlier.created_at = now - timedelta(days=7, minutes=5)      # same weekday, before this clock time: counted
    later.created_at = now - timedelta(days=7) + timedelta(minutes=5)   # after this clock time: not yet
    factory.session.add_all([earlier, later])
    await factory.session.commit()

    stats = (await client.get("/admin/overview/stats", headers=admin_h)).json()

    assert stats["orders_today"] == 2
    assert stats["orders_vs_last_week_pct"] == 100       # 2 now against 1 by this time last week


async def _marked_ready(factory, shop, item, on_time: int, late: int):
    now = datetime.now(timezone.utc)
    rows = []
    for k in range(on_time + late):
        order = await factory.order(shop, item, status=OrderStatus.ready)
        order.ready_by = now + timedelta(minutes=10) if k < on_time else now - timedelta(minutes=10)
        rows += [order, AuditLog(order_id=order.id, action="marked_ready", created_at=now)]
    factory.session.add_all(rows)
    await factory.session.commit()


async def test_stats_ready_on_time_and_late_now(client, factory, admin_h):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    await _marked_ready(factory, shop, item, on_time=4, late=1)
    cooking_late = await factory.order(shop, item, status=OrderStatus.preparing)
    cooking_late.ready_by = datetime.now(timezone.utc) - timedelta(minutes=1)
    factory.session.add(cooking_late)
    await factory.session.commit()

    stats = (await client.get("/admin/overview/stats", headers=admin_h)).json()

    assert stats["ready_on_time_pct"] == 80
    assert stats["days"][-1]["ready_on_time_pct"] == 80
    assert stats["ready_today"] == 5
    assert stats["late_now"] == 1


async def test_stats_ready_on_time_needs_five_orders(client, factory, admin_h):
    """Under 5 orders marked ready today: no percentage (the card shows "—, Not enough orders yet")."""
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    await _marked_ready(factory, shop, item, on_time=3, late=1)

    stats = (await client.get("/admin/overview/stats", headers=admin_h)).json()

    assert stats["ready_today"] == 4
    assert stats["ready_on_time_pct"] is None
    assert stats["days"][-1]["ready_on_time_pct"] is None
    assert stats["ready_on_time_vs_last_week"] is None


def test_overview_card_says_not_enough_orders_yet():
    overview = (pathlib.Path(__file__).resolve().parent.parent / "static" / "admin" / "overview.js").read_text(encoding="utf-8")
    assert "st.ready_on_time_pct === null ? '—'" in overview
    assert "Not enough orders yet" in overview
