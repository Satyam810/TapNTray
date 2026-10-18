"""Public website and legal pages (app/site/): render, strict CSP, lead form, refund numbers, SEO files."""
import html
import re
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.bot import messages
from app.core.config import settings
from app.models import VendorLead
from app.site import shops as site_shops

LEGAL = ["/terms", "/refunds", "/privacy", "/contact"]
GOOD = {"name": "Asha", "shop_name": "Asha's Kitchen", "phone": "98765 43210", "area": "Block 34", "message": "Hi"}


@pytest.fixture(autouse=True)
def fresh_shop_cache():
    site_shops.clear_cache()
    yield
    site_shops.clear_cache()


def text_of(page: str) -> str:
    """Visible text, tags removed, whitespace folded, entities decoded."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


async def lead_count(db) -> int:
    return await db.scalar(select(func.count(VendorLead.id)))


SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S)


SITE_SCRIPT = re.compile(r'src="/site/js/[a-z]+\.js\?v=\d+"')


@pytest.mark.parametrize("path", ["/", "/shops", "/for-shops", *LEGAL])
async def test_pages_render_with_strict_csp_and_only_own_script_files(client, path):
    resp = await client.get(path)

    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    csp = resp.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "frame-ancestors 'none'" in csp and "http" not in csp          # no third-party hosts
    scripts = SCRIPT.findall(resp.text)
    for attrs, body in scripts:                       # only files served by this site, never inline code
        assert SITE_SCRIPT.search(attrs) and not body.strip(), attrs
    assert bool(scripts) == (path not in LEGAL)       # legal pages run no JavaScript at all
    assert " style=" not in resp.text and " on" + "click=" not in resp.text
    assert '<meta name="description"' in resp.text and 'property="og:image"' in resp.text
    for link in ("/terms", "/refunds", "/privacy", "/contact", "/contact#grievance", "/shops", "/for-shops"):
        assert f'href="{link}"' in resp.text


async def test_site_scripts_and_fonts_are_served(client):
    for path in ("/site/js/boot.js", "/site/js/site.js", "/site/fonts/shrikhand.woff2", "/site/fonts/rubik-500.woff2",
                 "/site/fonts/rubik-700.woff2", "/site/fonts/LICENSE.txt", "/favicon.svg", "/site/og.png"):
        assert (await client.get(path)).status_code == 200, path


@pytest.mark.parametrize("path", LEGAL)
async def test_legal_pages_show_draft_banner_and_placeholders(client, monkeypatch, path):
    draft = await client.get(path)
    monkeypatch.setattr(settings, "LEGAL_DRAFT", False)
    final = await client.get(path)

    assert "Draft — under legal review" in draft.text
    assert "Draft — under legal review" not in final.text
    assert "Last updated 2026-10-17" in draft.text
    if path != "/refunds":
        assert "[to be added]" in draft.text           # business details not configured in tests


async def test_business_details_come_from_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "GRIEVANCE_OFFICER_NAME", "R. Sharma")
    monkeypatch.setattr(settings, "GRIEVANCE_OFFICER_EMAIL", "grievance@example.in")

    page = text_of((await client.get("/contact")).text)

    assert "R. Sharma" in page and "grievance@example.in" in page


async def test_refund_policy_numbers_follow_settings(client, monkeypatch):
    page = text_of((await client.get("/refunds")).text)
    assert f"{settings.PAYMENT_WINDOW_MINUTES} minutes to pay" in page
    assert f"within {settings.PICKUP_GRACE_MINUTES} minutes after your pickup slot ends" in page
    assert f"{settings.REFUND_DAYS_MIN}–{settings.REFUND_DAYS_MAX} working days" in page
    assert (settings.PAYMENT_WINDOW_MINUTES, settings.PICKUP_GRACE_MINUTES) == (2, 20)
    assert (settings.REFUND_DAYS_MIN, settings.REFUND_DAYS_MAX) == (5, 7)

    monkeypatch.setattr(settings, "PAYMENT_WINDOW_MINUTES", 3)
    monkeypatch.setattr(settings, "PICKUP_GRACE_MINUTES", 25)
    monkeypatch.setattr(settings, "REFUND_DAYS_MAX", 10)
    changed = text_of((await client.get("/refunds")).text)
    assert "3 minutes to pay" in changed and "within 25 minutes after" in changed and "5–10 working days" in changed
    # the bot says the same number of days
    assert "(5–10 working days)" in messages.student_cancelled_paid(12, 120, "rfnd_1")


async def test_home_shows_real_bot_messages_and_whatsapp_link(client):
    from app.services.payment import calculate_checkout_amount
    page = text_of((await client.get("/")).text)

    total = messages.format_inr(calculate_checkout_amount(Decimal("140")))   # 2× Masala Dosa ₹70
    assert "No line" in page and "Just lunch." in page
    assert messages.MAIN_MENU_BODY in page
    assert "⏰ Pick a time" in page and "⚡ ASAP · 1:15 PM" in page
    assert f"Pay {total} within 2 min" in page
    assert "Paid ✓ Order #12 confirmed for 1:15 PM." in page
    assert "Order #12 is ready at South City Cafe." in page
    resp = await client.get("/")
    assert 'href="https://wa.me/919999900002?text=hi"' in resp.text
    assert '<svg class="qr"' in resp.text


def test_open_summary_counts_open_shops():
    from app.site.shops import open_summary

    areas = [
        {"name": "CSE Block", "shops": [{"name": "A", "open": True, "opens": None},
                                        {"name": "B", "open": False, "opens": "Opens 8:00 AM"}]},
        {"name": "UniMall", "shops": [{"name": "C", "open": True, "opens": None}]},
    ]

    assert open_summary(areas) == {"open": 2, "total": 3, "shops": [{"name": "A", "area": "CSE Block"},
                                                                     {"name": "C", "area": "UniMall"}]}
    assert open_summary([]) == {"open": 0, "total": 0, "shops": []}


async def test_home_live_count_and_map_pins_come_from_open_shops(client, monkeypatch):
    from app.site import pages

    async def two_open(db):
        return [{"name": "CSE Block", "shops": [{"name": "South_City", "open": True, "opens": None},
                                                {"name": "Chai Point", "open": True, "opens": None},
                                                {"name": "Late Dhaba", "open": False, "opens": "Opens 8:00 AM"}]},
                {"name": "Somewhere New", "shops": [{"name": "Far Cafe", "open": False, "opens": None}]}]
    monkeypatch.setattr(pages, "shops_by_area", two_open)
    page = text_of((await client.get("/")).text)
    assert "2 shops open now" in page
    assert "CSE Block 2 of 3 open" in page and "South City" in page and "Chai Point" in page
    assert "Late Dhaba" not in page and "Somewhere New" not in page    # closed shops aren't "cooking"; unknown areas aren't drawn

    async def none_open(db):
        return [{"name": "CSE Block", "shops": [{"name": "Late Dhaba", "open": False, "opens": "Opens 8:00 AM"}]}]
    monkeypatch.setattr(pages, "shops_by_area", none_open)
    page = text_of((await client.get("/")).text)
    assert "Shops are closed right now" in page and "No shop here is open right now." in page


def test_map_pins_follow_areas():
    from app.site.campus import NAMED, map_pins

    shops = [{"name": f"S{i}", "open": i % 2 == 0, "opens": None} for i in range(12)]
    pins = map_pins([{"name": "UniMall ", "shops": shops}, {"name": "Elsewhere", "shops": shops}])

    assert len(pins) == 1 and pins[0]["place"] == "mall" and pins[0]["name"] == "UniMall"
    assert (pins[0]["open"], pins[0]["total"]) == (6, 12)
    assert pins[0]["names"] == ["S0", "S2", "S4", "S6"][:NAMED] and pins[0]["more"] == 2


async def test_home_dishes_are_real_and_escaped(client):
    from app.site.dishes import DISHES

    page = text_of((await client.get("/")).text)

    for d in DISHES[:5]:
        assert d.name in page
    assert "Masala Dosa, ₹70 at South City Cafe" in (await client.get("/")).text   # the sticker's label


async def test_shop_names_are_escaped(client, factory):
    await factory.shop("<b>Evil</b> Cafe")

    resp = await client.get("/shops")

    assert "<b>Evil</b>" not in resp.text and "&lt;b&gt;Evil&lt;/b&gt; Cafe" in resp.text


async def test_shops_page_lists_onboarded_shops_with_hours_and_when_closed_ones_open(client, factory):
    from datetime import datetime
    from sqlalchemy import delete
    from app.models import ShopOpeningHours
    from app.slots.engine import IST

    today = datetime.now(IST).weekday()
    other_day = (today + 2) % 7
    later = await factory.shop("Later Dhaba")        # hours only on another weekday: closed today
    await factory.session.execute(delete(ShopOpeningHours).where(ShopOpeningHours.shop_id == later.id,
                                                                 ShopOpeningHours.weekday != other_day))
    switched_off = await factory.shop("Paused Cafe")
    switched_off.is_accepting_orders = False
    await factory.shop("No Hours Cafe", hours=False)
    demo = await factory.shop("Demo Cafe")
    demo.status = "demo"
    await factory.session.commit()

    page = text_of((await client.get("/shops")).text)

    day = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[other_day]
    assert f"Later Dhaba Opens {day} 9:00 AM" in page
    assert "Paused Cafe Closed" in page               # its own switch is off: no opening time promised
    assert "No Hours Cafe" not in page and "Demo Cafe" not in page


@pytest.mark.parametrize("now, expected", [
    ("2026-10-19 06:30", "Opens 8:00 AM"),            # Monday morning, before the first window
    ("2026-10-19 14:30", "Opens 3:00 PM"),            # Monday, during the break
    ("2026-10-19 21:00", "Opens Wed 8:00 AM"),        # Monday night; closed on Tuesday
    ("2026-10-25 12:00", "Opens Mon 8:00 AM"),        # Sunday: wraps to next week
])
def test_next_opening(now, expected):
    from datetime import datetime, time
    from app.site.shops import next_opening
    from app.slots.engine import IST

    rows = [(d, time(8), time(14)) for d in (0, 2, 3, 4, 5)] + [(d, time(15), time(20)) for d in (0, 2, 3, 4, 5)]

    assert next_opening(rows, datetime.strptime(now, "%Y-%m-%d %H:%M").replace(tzinfo=IST)) == expected


def test_next_opening_without_hours_is_none():
    from datetime import datetime
    from app.site.shops import next_opening

    assert next_opening([], datetime(2026, 10, 19, 9)) is None


BANNED = re.compile(r"\b\d{1,3}(,\d{3})+\+|testimonial|award|AI-powered|trusted by|★|⭐", re.I)


@pytest.mark.parametrize("path", ["/", "/shops", "/for-shops"])
async def test_pages_have_no_fake_claims(client, path):
    page = text_of((await client.get(path)).text)

    assert not BANNED.search(page)


# ── vendor lead form ──

def form(**overrides) -> dict:
    return {**GOOD, "website": "", **overrides}


async def test_lead_is_stored_and_redirects(client, db_session):
    resp = await client.post("/vendors/lead", data=form())

    assert resp.status_code == 303 and resp.headers["location"] == "/for-shops?lead=sent#join"
    lead = (await db_session.execute(select(VendorLead))).scalar_one()
    assert (lead.name, lead.shop_name, lead.phone, lead.area, lead.status) == (
        "Asha", "Asha's Kitchen", "919876543210", "Block 34", "new")
    thanks = await client.get("/for-shops?lead=sent")
    assert "Thanks, we got it." in thanks.text


@pytest.mark.parametrize("field, value, message", [
    ("name", "", "Enter your name."),
    ("shop_name", "  ", "Enter the shop&#39;s name."),
    ("phone", "12345", "Enter a 10-digit Indian mobile number."),
    ("phone", "5876543210", "Enter a 10-digit Indian mobile number."),
    ("area", "x" * 81, "Keep it under 80 characters."),
    ("message", "y" * 1001, "Keep it under 1000 characters."),
])
async def test_lead_validation_shows_errors_and_keeps_input(client, db_session, field, value, message):
    resp = await client.post("/vendors/lead", data=form(**{field: value}))

    assert resp.status_code == 422
    assert message in resp.text
    assert "Asha&#39;s Kitchen" in resp.text or field == "shop_name"
    assert await lead_count(db_session) == 0


async def test_lead_form_escapes_what_was_typed(client):
    resp = await client.post("/vendors/lead", data=form(name="<script>x</script>", phone="1"))

    assert "<script>x</script>" not in resp.text
    assert "&lt;script&gt;x&lt;/script&gt;" in resp.text


async def test_honeypot_looks_like_success_but_stores_nothing(client, db_session):
    resp = await client.post("/vendors/lead", data=form(website="http://spam.example"))

    assert resp.status_code == 303
    assert await lead_count(db_session) == 0


async def test_lead_form_is_rate_limited_per_ip(make_client, db_session):
    a = await make_client("10.0.0.7")
    b = await make_client("10.0.0.8")

    codes = [(await a.post("/vendors/lead", data=form(shop_name=f"Shop {i}"))).status_code for i in range(6)]
    other = await b.post("/vendors/lead", data=form())

    assert codes == [303] * 5 + [429]
    assert other.status_code == 303
    assert await lead_count(db_session) == 6


# ── SEO and old URLs ──

async def test_robots_and_sitemap(client):
    robots = await client.get("/robots.txt")
    sitemap = await client.get("/sitemap.xml")

    assert "Disallow: /admin" in robots.text and "Sitemap: https://tapntray.test/sitemap.xml" in robots.text
    assert sitemap.headers["content-type"].startswith("application/xml")
    for path in ["/", "/shops", "/for-shops", *LEGAL]:
        assert f"<loc>https://tapntray.test{path}</loc>" in sitemap.text


@pytest.mark.parametrize("old, new", [("/terms.html", "/terms"), ("/refunds.html", "/refunds"),
                                      ("/privacy.html", "/privacy"), ("/contact.html", "/contact"),
                                      ("/index.html", "/"), ("/favicon.ico", "/favicon.svg")])
async def test_old_urls_redirect(client, old, new):
    resp = await client.get(old)

    assert resp.status_code == 301 and resp.headers["location"] == new


async def test_admin_and_dashboard_pages_still_served(client):
    assert (await client.get("/admin.html")).status_code == 200
    assert (await client.get("/dashboard.html")).status_code == 200
    assert (await client.get("/site/site.css")).status_code == 200
    assert (await client.get("/favicon.svg")).status_code == 200


async def test_home_footer_hides_missing_entity_but_legal_pages_show_it(client, monkeypatch):
    home = text_of((await client.get("/")).text)
    terms = text_of((await client.get("/terms")).text)
    assert "Run by" not in home                       # no "[to be added]" on the public home page
    assert "Run by [to be added]" in terms            # legal pages still flag the missing detail

    monkeypatch.setattr(settings, "LEGAL_ENTITY_NAME", "Tap N Tray Foods LLP")
    assert "Run by Tap N Tray Foods LLP" in text_of((await client.get("/")).text)


# ── dishes on the home page ──

async def test_dishes_use_live_price_and_drop_items_not_on_sale(client, factory, db_session):
    from decimal import Decimal as D
    from sqlalchemy import update
    from app.models import MenuItem
    from app.site import dishes as site_dishes

    shop = await factory.shop("South City Cafe")
    await factory.menu_item(shop, name="Masala Dosa", price="85.00")
    paper = await factory.menu_item(shop, name="Paper Dosa", price="60.00")
    await db_session.execute(update(MenuItem).where(MenuItem.id == paper.id).values(is_active=False))
    await db_session.commit()

    dishes = await site_dishes.dishes(db_session)

    masala = next(d for d in dishes if d.item == "Masala Dosa")
    assert masala.live and masala.price == D("85.00") and masala.price_label == "₹85"
    assert not any(d.item == "Paper Dosa" for d in dishes)                 # off the menu today: not shown
    assert any(d.item == "Maggi Original" and not d.live for d in dishes)  # not in this database: menu data


async def test_lab_pages_are_gone(client):
    for path in ("/lab/a", "/lab/b", "/lab/c"):
        assert (await client.get(path)).status_code == 404
