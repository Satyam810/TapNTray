"""
Admin menus use the vendor menu handlers scoped by shop_id (app/api/menu.py add_menu_routes):
same validation and history, plus an audit row per change.
"""
import json
import uuid

from sqlalchemy import select

from app.models import AuditLog, MenuChange


async def test_admin_edits_any_shops_menu_with_history_and_audit(client, db_session, factory):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    shop = await factory.shop()
    item = await factory.menu_item(shop, "Masala Dosa", "60.00")
    base = f"/admin/shops/{shop.id}/menu"

    listed = await client.get(base, headers=headers)
    changed = await client.put(f"{base}/{item.id}", json={"current_price": "65.00"}, headers=headers)
    bad = await client.put(f"{base}/{item.id}", json={"current_price": "0"}, headers=headers)
    created = await client.post(base, json={"name": "Idli", "current_price": "30.00"}, headers=headers)

    assert [i["name"] for i in listed.json()] == ["Masala Dosa"]
    assert changed.json()["current_price"] == "65.00"
    assert bad.status_code == 422                       # same validation as the vendor route
    assert created.status_code == 201
    history = (await db_session.execute(
        select(MenuChange.field, MenuChange.staff_id).where(MenuChange.shop_id == shop.id))).all()
    assert sorted(history) == [("created", None), ("price", None)]
    audit = (await db_session.execute(select(AuditLog).where(AuditLog.action == "menu_price"))).scalar_one()
    assert audit.admin_id == admin.id and audit.shop_id == shop.id
    assert json.loads(audit.old_value)["price"] == "60.00"
    assert json.loads(audit.new_value) == {"price": "65.00"}


async def test_admin_menu_item_of_another_shop_is_404(client, factory):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    shop, other = await factory.shop("One"), await factory.shop("Two")
    item = await factory.menu_item(other)

    wrong_shop = await client.put(f"/admin/shops/{shop.id}/menu/{item.id}", json={"current_price": "1.00"},
                                  headers=headers)
    no_shop = await client.get(f"/admin/shops/{uuid.uuid4()}/menu", headers=headers)

    assert wrong_shop.status_code == 404
    assert no_shop.status_code == 404


async def test_vendor_menu_still_scoped_to_own_shop(client, factory):
    shop, other = await factory.shop("One"), await factory.shop("Two")
    staff = await factory.staff(shop)
    theirs = await factory.menu_item(other)

    resp = await client.put(f"/menu/{theirs.id}", json={"current_price": "1.00"}, headers=factory.staff_headers(staff))
    admin_route = await client.get(f"/admin/shops/{shop.id}/menu", headers=factory.staff_headers(staff))

    assert resp.status_code == 404
    assert admin_route.status_code == 403
