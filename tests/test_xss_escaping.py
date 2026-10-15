"""B5: user-controlled values are escaped in the receipt page and in dashboard/admin rendering."""
import pathlib
import re

from app.models import OrderStatus

STATIC = pathlib.Path(__file__).resolve().parent.parent / "static"
PAYLOAD = '<script>alert("x")</script>'


async def test_receipt_escapes_shop_and_item_names(client, factory):
    shop = await factory.shop(name=f"Evil {PAYLOAD} Shop")
    item = await factory.menu_item(shop, name=f'Thali"><img src=x onerror=alert(1)>{PAYLOAD}')
    order = await factory.order(shop, item, status=OrderStatus.ready)

    resp = await client.get(f"/orders/receipt/{order.id}")

    assert resp.status_code == 200
    page = resp.text
    assert PAYLOAD not in page
    assert "<img src=x" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page


def _esc_function(html_text: str) -> str:
    match = re.search(r"function escHtml\(value\) \{.*?\n\}", html_text, re.S)
    assert match, "escHtml helper missing"
    return match.group(0)


def test_dashboard_and_admin_escape_helper_covers_quotes():
    for name in ("dashboard.html", "admin.html"):
        helper = _esc_function((STATIC / name).read_text(encoding="utf-8"))
        for needle in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
            assert needle in helper, f"{name} escHtml does not produce {needle}"


def test_dashboard_audit_rows_escape_server_values():
    page = (STATIC / "dashboard.html").read_text(encoding="utf-8")

    for expr in ("escHtml(itemsText)", "escHtml(log.order_ref)", "escHtml(log.action)",
                 "escHtml(log.staff_username)", "escHtml(item.name.toLowerCase())"):
        assert expr in page
    assert 'title="${itemsText}"' not in page
    assert ">${itemsText}<" not in page


def test_admin_staff_reset_button_does_not_inline_username_into_js():
    page = (STATIC / "admin.html").read_text(encoding="utf-8")

    assert "promptResetStaffPassword('${s.id}'" not in page
    assert "promptResetStaffPassword(this.dataset.staffId, this.dataset.username)" in page
