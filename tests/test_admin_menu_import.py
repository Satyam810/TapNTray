"""Admin menu import (app/admin/menu_import.py): preview diff with row numbers, then apply all at once."""
import io
import zipfile

from sqlalchemy import select

from app.models import AuditLog, Category, MenuItem

CSV = (
    "Category,Name,Variant,Price\n"
    "Meals,Veg Thali,,80\n"           # unchanged
    "Meals,Masala Dosa,,65.50\n"      # changed (60 -> 65.50)
    "Snacks,Samosa,2 pcs,30\n"        # new, new category
    "Snacks,,,10\n"                   # error: no name
    "Snacks,Vada,,abc\n"              # error: price
    "Meals,veg thali,,80\n"           # error: same as row 2
    ",,,\n"                           # blank: skipped
)


async def setup(factory):
    admin, _ = await factory.admin()
    shop = await factory.shop()
    await factory.menu_item(shop, "Veg Thali", "80.00")
    await factory.menu_item(shop, "Masala Dosa", "60.00")
    return factory.admin_headers(admin), shop


def url(shop, step, name="menu.csv", **params):
    query = "&".join(f"{k}={v}" for k, v in {"filename": name, **params}.items())
    return f"/admin/shops/{shop.id}/menu/import/{step}?{query}"


async def test_preview_classifies_rows_with_row_numbers(client, factory):
    headers, shop = await setup(factory)

    resp = await client.post(url(shop, "preview"), content=CSV.encode(), headers=headers)

    body = resp.json()
    assert resp.status_code == 200
    assert body["summary"] == {"new": 1, "changed": 1, "unchanged": 1, "errors": 3}
    kinds = {r["row"]: (r["kind"], r["old_price"], r["price"]) for r in body["rows"]}
    assert kinds[2] == ("unchanged", "80.00", "80.00")
    assert kinds[3] == ("changed", "60.00", "65.50")
    assert kinds[4][0] == "new"
    assert {r["row"]: r["message"] for r in body["rows"] if r["kind"] == "error"} == {
        5: "Name is empty or longer than 100 characters.",
        6: "Price must be a number above 0 with at most 2 decimals.",
        7: "Same item as row 2.",
    }


async def test_apply_refuses_errors_then_applies_a_clean_file(client, db_session, factory):
    headers, shop = await setup(factory)
    clean = "\n".join(CSV.splitlines()[:4]).encode()
    dirty_hash = (await client.post(url(shop, "preview"), content=CSV.encode(), headers=headers)).json()["hash"]
    clean_hash = (await client.post(url(shop, "preview"), content=clean, headers=headers)).json()["hash"]

    refused = await client.post(url(shop, "apply", preview_hash=dirty_hash), content=CSV.encode(), headers=headers)
    applied = await client.post(url(shop, "apply", preview_hash=clean_hash), content=clean, headers=headers)

    assert refused.status_code == 422
    assert applied.json()["created"] == 1 and applied.json()["updated"] == 1
    items = {(i.name, i.variant): i.current_price for i in (await db_session.execute(
        select(MenuItem).where(MenuItem.shop_id == shop.id).execution_options(populate_existing=True))).scalars()}
    assert {k: f"{v:.2f}" for k, v in items.items()} == {
        ("Veg Thali", None): "80.00", ("Masala Dosa", None): "65.50", ("Samosa", "2 pcs"): "30.00"}
    assert await db_session.scalar(select(Category.name).where(Category.shop_id == shop.id)) == "Snacks"
    audit = (await db_session.execute(select(AuditLog).where(AuditLog.action == "menu_imported"))).scalar_one()
    assert '"new": 1' in audit.new_value


async def test_apply_after_menu_changed_is_409(client, factory):
    headers, shop = await setup(factory)
    clean = "\n".join(CSV.splitlines()[:4]).encode()
    preview_hash = (await client.post(url(shop, "preview"), content=clean, headers=headers)).json()["hash"]
    dosa = (await client.get(f"/admin/shops/{shop.id}/menu", headers=headers)).json()[0]
    await client.put(f"/admin/shops/{shop.id}/menu/{dosa['id']}", json={"current_price": "61.00"}, headers=headers)

    resp = await client.post(url(shop, "apply", preview_hash=preview_hash), content=clean, headers=headers)

    assert resp.status_code == 409


async def test_rejects_big_wrong_type_and_missing_columns(client, factory):
    headers, shop = await setup(factory)

    big = await client.post(url(shop, "preview"), content=b"a" * (2 * 1024 * 1024 + 1), headers=headers)
    exe = await client.post(url(shop, "preview", name="menu.exe"), content=b"MZ", headers=headers)
    cols = await client.post(url(shop, "preview"), content=b"Item,Cost\nTea,10\n", headers=headers)

    assert big.status_code == 413
    assert exe.status_code == 422
    assert cols.status_code == 422 and "category" in cols.json()["detail"]


def xlsx(rows) -> bytes:
    """A minimal .xlsx with inline strings; the second row leaves column C (variant) out."""
    def cell(ref, value):
        if isinstance(value, (int, float)):
            return f'<c r="{ref}"><v>{value}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>'
    body = "".join(
        f'<row r="{n}">' + "".join(cell(f"{col}{n}", v) for col, v in r.items()) + "</row>"
        for n, r in enumerate(rows, start=1))
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f"<sheetData>{body}</sheetData></worksheet>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


async def test_xlsx_with_missing_cells_keeps_columns_in_place(client, factory):
    headers, shop = await setup(factory)
    data = xlsx([{"A": "Category", "B": "Name", "C": "Variant", "D": "Price"},
                 {"A": "Drinks", "B": "Chai", "D": 15}])

    resp = await client.post(url(shop, "preview", name="menu.xlsx"), content=data, headers=headers)

    row = resp.json()["rows"][0]
    assert (row["kind"], row["name"], row["variant"], row["price"]) == ("new", "Chai", "", "15.00")
