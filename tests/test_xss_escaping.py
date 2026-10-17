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


DASHBOARD_FILES = [STATIC / "dashboard.html", *sorted((STATIC / "dashboard").glob("*.js"))]
HTML_SINKS = re.compile(r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|createContextualFragment")


def test_vendor_dashboard_never_parses_strings_as_html():
    """The dashboard builds every node with createElement/textContent (static/dashboard/ui.js h())."""
    assert len(DASHBOARD_FILES) > 5
    for path in DASHBOARD_FILES:
        text = path.read_text(encoding="utf-8")
        assert not HTML_SINKS.search(text), f"{path.name} writes HTML from a string"


def test_dashboard_helper_sets_text_not_markup():
    ui = (STATIC / "dashboard" / "ui.js").read_text(encoding="utf-8")
    assert "el.textContent = value" in ui
    assert "document.createTextNode(String(child))" in ui


ADMIN_FILES = [STATIC / "admin.html", *sorted((STATIC / "admin").glob("*.js"))]


def test_admin_panel_never_parses_strings_as_html():
    """The admin panel builds every node with the dashboard's h()/textContent, like the vendor dashboard."""
    assert len(ADMIN_FILES) > 5
    for path in ADMIN_FILES:
        text = path.read_text(encoding="utf-8")
        assert not HTML_SINKS.search(text), f"{path.name} writes HTML from a string"
    page = (STATIC / "admin.html").read_text(encoding="utf-8")
    assert 'href="/dashboard/tokens.css"' in page
