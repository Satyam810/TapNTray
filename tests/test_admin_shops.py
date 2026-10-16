"""Admin shop list: hours_configured tells which shops have no opening hours (closed for online orders)."""


async def test_admin_shop_list_shows_hours_configured(client, factory):
    await factory.shop("Open Cafe")
    await factory.shop("New Cafe", hours=False)
    admin, _ = await factory.admin()

    resp = await client.get("/admin/shops", headers=factory.admin_headers(admin))

    assert resp.status_code == 200
    assert {s["name"]: s["hours_configured"] for s in resp.json()} == {"Open Cafe": True, "New Cafe": False}
