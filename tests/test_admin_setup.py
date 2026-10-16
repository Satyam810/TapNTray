"""
Admin panel set-up routes (docs/plans/admin-panel.md): areas, shops, hours, vendor logins.
Every route needs the admin token, and every write leaves an audit row (who, what, old -> new).
"""
import json
import uuid

import pytest
from sqlalchemy import select

from app.main import app
from app.models import AuditLog, ShopOpeningHours, Staff


async def audit_rows(db, action: str | None = None) -> list[AuditLog]:
    stmt = select(AuditLog).where(AuditLog.admin_id.isnot(None)).order_by(AuditLog.created_at)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return list((await db.execute(stmt.execution_options(populate_existing=True))).scalars())


@pytest.fixture
async def admin_h(factory):
    admin, _ = await factory.admin()
    return factory.admin_headers(admin)


# ── auth on every admin route ──

ADMIN_ROUTES = sorted(
    {(method.upper(), path) for path, ops in app.openapi()["paths"].items() if path.startswith("/admin")
     for method in ops}
    - {("POST", "/admin/login")}
)


@pytest.mark.parametrize("method, path", ADMIN_ROUTES, ids=lambda v: str(v))
async def test_every_admin_route_needs_the_admin_token(client, factory, method, path):
    shop = await factory.shop()
    staff = await factory.staff(shop)
    url = path
    for name in ("shop_id", "area_id", "sub_area_id", "staff_id", "order_id", "item_id", "category_id"):
        url = url.replace("{" + name + "}", str(uuid.uuid4()))

    anonymous = await client.request(method, url)
    as_vendor = await client.request(method, url, headers=factory.staff_headers(staff))

    assert anonymous.status_code == 401, url
    assert as_vendor.status_code == 403, url


def test_admin_routes_were_collected():
    assert len(ADMIN_ROUTES) >= 48


# ── areas ──

async def test_areas_create_rename_reorder_hide_with_audit(client, db_session, admin_h):
    north = (await client.post("/admin/areas", json={"name": "North"}, headers=admin_h)).json()
    south = (await client.post("/admin/areas", json={"name": "South"}, headers=admin_h)).json()
    block = await client.post(f"/admin/areas/{north['id']}/sub-areas", json={"name": "Block A"}, headers=admin_h)

    dup = await client.post("/admin/areas", json={"name": "north"}, headers=admin_h)
    renamed = await client.patch(f"/admin/areas/{south['id']}", json={"name": "South Gate"}, headers=admin_h)
    order = await client.put("/admin/areas/order", json={"ids": [south["id"], north["id"]]}, headers=admin_h)
    hidden = await client.patch(f"/admin/sub-areas/{block.json()['id']}", json={"is_active": False}, headers=admin_h)
    partial = await client.put("/admin/areas/order", json={"ids": [south["id"]]}, headers=admin_h)

    assert block.status_code == 201
    assert dup.status_code == 409
    assert renamed.json()["name"] == "South Gate"
    assert [a["name"] for a in order.json()] == ["South Gate", "North"]
    assert hidden.json()["is_active"] is False
    assert partial.status_code == 422
    rename = (await audit_rows(db_session, "area_renamed"))[0]
    assert json.loads(rename.old_value) == {"name": "South"}
    assert json.loads(rename.new_value) == {"name": "South Gate"}
    assert {r.action for r in await audit_rows(db_session)} >= {
        "area_created", "sub_area_created", "area_renamed", "area_reordered", "sub_area_hidden"}


# ── shops ──

async def test_shop_create_and_edit_status_commission_and_account(client, db_session, factory, admin_h):
    existing = await factory.shop("Old Cafe")
    shop = (await client.post("/admin/shops", json={"name": "New Cafe", "sub_area_id": str(existing.sub_area_id)},
                              headers=admin_h)).json()

    edited = await client.patch(f"/admin/shops/{shop['id']}", headers=admin_h, json={
        "status": "onboarded", "commission_percent": "7.25", "razorpay_account_id": "acc_ABCDEFGHIJ1234"})
    hidden = await client.patch(f"/admin/shops/{shop['id']}", json={"status": "hidden"}, headers=admin_h)

    assert shop["status"] == "demo" and shop["hours_configured"] is False
    assert edited.json()["commission_percent"] == "7.25"
    assert edited.json()["razorpay_account_id"] == "acc_ABCDEFGHIJ1234"
    assert hidden.json()["status"] == "hidden"
    row = (await audit_rows(db_session, "shop_updated"))[0]
    assert json.loads(row.old_value) == {"status": "demo", "commission_percent": None, "razorpay_account_id": None}
    assert json.loads(row.new_value)["commission_percent"] == "7.25"
    assert row.shop_id == uuid.UUID(shop["id"])


@pytest.mark.parametrize("body", [
    {"commission_percent": "30.01"}, {"commission_percent": "-1"}, {"commission_percent": "5.123"},
    {"razorpay_account_id": "acct_123"}, {"status": "live"}, {"name": None},
])
async def test_shop_edit_rejects_bad_values(client, factory, admin_h, body):
    shop = await factory.shop()

    resp = await client.patch(f"/admin/shops/{shop.id}", json=body, headers=admin_h)

    assert resp.status_code == 422


async def test_shop_list_has_hours_badge_and_area(client, factory, admin_h):
    await factory.shop("Open Cafe")
    await factory.shop("New Cafe", hours=False)

    shops = (await client.get("/admin/shops", headers=admin_h)).json()

    assert {s["name"]: s["hours_configured"] for s in shops} == {"Open Cafe": True, "New Cafe": False}
    assert all(s["sub_area_name"] == "Block A" and s["area_name"].startswith("Area ") for s in shops)


# ── hours ──

async def test_bulk_hours_apply_cuts_breaks_and_leaves_other_days(client, db_session, factory, admin_h):
    a = await factory.shop("A")
    b = await factory.shop("B", hours=False)

    resp = await client.post("/admin/hours/apply", headers=admin_h, json={
        "shop_ids": [str(a.id), str(b.id)], "days": [0, 1],
        "ranges": [{"opens_at": "08:00", "closes_at": "20:00"}],
        "breaks": [{"starts_at": "14:00", "ends_at": "15:00"}]})

    assert resp.status_code == 200
    assert resp.json()["windows"] == [{"opens_at": "08:00", "closes_at": "14:00"},
                                      {"opens_at": "15:00", "closes_at": "20:00"}]
    hours = (await client.get(f"/admin/shops/{a.id}/hours", headers=admin_h)).json()["opening_hours"]
    monday = [(h["opens_at"], h["closes_at"]) for h in hours if h["weekday"] == 0]
    sunday = [(h["opens_at"], h["closes_at"]) for h in hours if h["weekday"] == 6]
    assert monday == [("08:00", "14:00"), ("15:00", "20:00")]
    assert sunday == [("09:00", "17:00")]           # not in the template: untouched
    rows = await audit_rows(db_session, "hours_applied")
    assert len(rows) == 2
    shop_a = next(r for r in rows if r.shop_id == a.id)
    assert json.loads(shop_a.old_value) == {"Mon": "09:00-17:00", "Tue": "09:00-17:00"}
    assert json.loads(shop_a.new_value) == {"Mon": "08:00-14:00, 15:00-20:00", "Tue": "08:00-14:00, 15:00-20:00"}


async def test_bulk_hours_with_an_unknown_shop_changes_nothing(client, db_session, factory, admin_h):
    a = await factory.shop("A")

    resp = await client.post("/admin/hours/apply", headers=admin_h, json={
        "shop_ids": [str(a.id), str(uuid.uuid4())], "days": [0], "ranges": []})

    assert resp.status_code == 404
    rows = (await db_session.execute(select(ShopOpeningHours).where(ShopOpeningHours.shop_id == a.id))).scalars()
    assert len(list(rows)) == 7
    assert await audit_rows(db_session) == []


async def test_bulk_hours_empty_ranges_close_the_days(client, factory, admin_h):
    a = await factory.shop("A")

    await client.post("/admin/hours/apply", headers=admin_h,
                      json={"shop_ids": [str(a.id)], "days": [5, 6], "ranges": []})

    hours = (await client.get(f"/admin/shops/{a.id}/hours", headers=admin_h)).json()["opening_hours"]
    assert sorted({h["weekday"] for h in hours}) == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("ranges, breaks", [
    ([{"opens_at": "08:00", "closes_at": "12:00"}, {"opens_at": "11:00", "closes_at": "15:00"}], []),
    ([{"opens_at": "12:00", "closes_at": "08:00"}], []),
    ([{"opens_at": "08:00", "closes_at": "12:00"}], [{"starts_at": "07:00", "ends_at": "13:00"}]),
])
async def test_bulk_hours_rejects_bad_templates(client, factory, admin_h, ranges, breaks):
    a = await factory.shop("A")

    resp = await client.post("/admin/hours/apply", headers=admin_h,
                             json={"shop_ids": [str(a.id)], "days": [0], "ranges": ranges, "breaks": breaks})

    assert resp.status_code == 422


# ── vendor logins ──

async def test_create_login_shows_password_once_and_it_works(client, db_session, factory, admin_h, caplog):
    shop = await factory.shop()

    created = await client.post("/admin/staff", json={"username": "Cafe.Owner", "shop_id": str(shop.id)},
                                headers=admin_h)
    password = created.json()["password"]
    login = await client.post("/auth/login", json={"username": "cafe.owner", "password": password})
    listed = (await client.get("/admin/staff", headers=admin_h)).json()

    assert created.status_code == 201 and len(password) >= 16
    assert login.status_code == 200
    assert "password" not in listed[0]
    assert password not in caplog.text
    rows = await audit_rows(db_session, "staff_created")
    assert password not in (rows[0].new_value or "")


async def test_reset_password_needs_pin_and_code_and_replaces_the_old_one(client, factory):
    admin, totp = await factory.admin()
    headers = factory.admin_headers(admin)
    shop = await factory.shop()
    staff = await factory.staff(shop, username="vendor1", password="old-pass")

    wrong = await client.post(f"/admin/staff/{staff.id}/reset-password", headers=headers,
                              json={"master_pin": "000000", "totp_code": totp.now()})
    reset = await client.post(f"/admin/staff/{staff.id}/reset-password", headers=headers,
                              json={"master_pin": "246810", "totp_code": totp.now()})
    old = await client.post("/auth/login", json={"username": "vendor1", "password": "old-pass"})
    new = await client.post("/auth/login", json={"username": "vendor1", "password": reset.json()["password"]})

    assert wrong.status_code == 403
    assert reset.status_code == 200
    assert (old.status_code, new.status_code) == (401, 200)


async def test_disabled_login_cannot_sign_in(client, factory, admin_h):
    shop = await factory.shop()
    staff = await factory.staff(shop, username="vendor2", password="pass-1234")

    await client.post(f"/admin/staff/{staff.id}/active", json={"active": False}, headers=admin_h)
    resp = await client.post("/auth/login", json={"username": "vendor2", "password": "pass-1234"})

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect username or password"


async def test_disabled_login_token_stops_working_on_next_request(client, db_session, factory, admin_h):
    shop = await factory.shop()
    staff = await factory.staff(shop)
    headers = factory.staff_headers(staff)
    before = await client.get("/menu", headers=headers)

    await client.post(f"/admin/staff/{staff.id}/active", json={"active": False}, headers=admin_h)
    after = await client.get("/menu", headers=headers)
    await client.post(f"/admin/staff/{staff.id}/active", json={"active": True}, headers=admin_h)
    again = await client.get("/menu", headers=headers)

    assert (before.status_code, after.status_code, again.status_code) == (200, 401, 200)
    row = await db_session.get(Staff, staff.id)
    await db_session.refresh(row)
    assert row.is_active is True
    assert [r.action for r in await audit_rows(db_session)] == ["staff_disabled", "staff_enabled"]
