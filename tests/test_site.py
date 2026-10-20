"""Public website v5 and legal pages (app/site/): render, strict CSP, real shop data, lead form, shop login, SEO files."""
import html
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.bot import messages
from app.core.config import settings
from app.models import OrderStatus, PickupSlot, VendorLead
from app.services.payment import calculate_checkout_amount
from app.site import shops as site_shops

PAGES = ["/", "/how-it-works", "/shops", "/for-shops", "/shop-login"]
LEGAL = ["/terms", "/refunds", "/privacy", "/contact"]
GOOD = {"name": "Asha", "shop_name": "Asha's Kitchen", "phone": "98765 43210", "area": "Block 34", "message": "Hi"}
STATIC = Path(__file__).resolve().parent.parent / "static"
JSON = {"Accept": "application/json"}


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


def areas_with(*shops: dict) -> list[dict]:
    base = {"area": "Food Square", "open": True, "opens": None, "dishes": [], "slot": "1:05 PM", "fill": 0.3}
    rows = [{**base, **s} for s in shops]
    for s in rows:
        s.setdefault("status", site_shops.slot_status(s["slot"], s["fill"]) if s["open"] else (s["opens"] or "Closed"))
    return [{"name": "Food Square", "shops": rows}]


SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S)


@pytest.mark.parametrize("path", PAGES + LEGAL)
async def test_pages_render_with_strict_csp_and_only_the_site_script(client, path):
    resp = await client.get(path)

    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    csp = resp.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "frame-ancestors 'none'" in csp and "http" not in csp          # no third-party hosts
    scripts = SCRIPT.findall(resp.text)
    assert len(scripts) == 1 and 'src="/site/js/site.js?v=6"' in scripts[0][0] and not scripts[0][1].strip()
    assert " style=" not in resp.text and " on" + "click=" not in resp.text
    assert '<meta name="description"' in resp.text and 'property="og:image"' in resp.text
    assert "fonts.googleapis" not in resp.text and '/site/fonts/manrope.woff2' in resp.text
    assert path == "/shop-login" or 'href="/shop-login"' in resp.text      # the shop login is one click away everywhere


@pytest.mark.parametrize("path", [p for p in PAGES if p != "/shop-login"] + LEGAL)
async def test_nav_and_footer_on_every_page(client, path):
    page = (await client.get(path)).text

    for link in ("/how-it-works", "/shops", "/for-shops", "/shop-login", "/terms", "/refunds", "/privacy", "/contact",
                 "/contact#grievance"):
        assert f'href="{link}"' in page
    assert 'class="pill pill-line" href="/shop-login">Shop login</a>' in page
    assert 'href="https://wa.me/919999900002?text=hi"' in page and "Order on WhatsApp" in page


async def test_spec_copy_is_kept(client):
    home = text_of((await client.get("/")).text)
    assert "Pre-order & pickup · not delivery" in home
    assert "Skip the line, not the meal." in home
    assert ("Pre-order from your campus canteen on WhatsApp, pick a pickup time and pay by UPI. It's cooked for your "
            "slot, so you just walk up and collect. No delivery, no waiting.") in home
    assert "Cook to the clock, not to the queue." in text_of((await client.get("/for-shops")).text)


async def test_whatsapp_number_comes_from_settings(client, monkeypatch):
    home = await client.get("/")
    assert "+91 99999 00002" in text_of(home.text)

    monkeypatch.setattr(settings, "WHATSAPP_PUBLIC_NUMBER", "+91 62848 00000")
    assert 'href="https://wa.me/916284800000?text=hi"' in (await client.get("/")).text

    monkeypatch.setattr(settings, "WHATSAPP_PUBLIC_NUMBER", "")
    page = (await client.get("/")).text
    assert "wa.me" not in page and "Order on WhatsApp" not in page          # no number: no dead buttons


async def test_site_files_are_served_and_old_ones_are_gone(client):
    for path in ("/site/js/site.js", "/site/fonts/manrope.woff2", "/site/fonts/manrope-rupee.woff2",
                 "/site/fonts/LICENSE.txt", "/site/site.css", "/favicon.svg", "/site/og.png"):
        assert (await client.get(path)).status_code == 200, path
    for path in ("/site/js/boot.js", "/site/fonts/rubik-500.woff2", "/site/fonts/shrikhand.woff2"):
        assert (await client.get(path)).status_code == 404, path


def test_motion_respects_reduced_motion():
    css = (STATIC / "site" / "site.css").read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "animation: none !important" in css
    js = (STATIC / "site" / "js" / "site.js").read_text(encoding="utf-8")
    assert "animate(" not in js and "requestAnimationFrame" not in js       # motion is CSS keyframes only


async def test_footer_has_the_four_columns_and_whatsapp(client):
    page = (await client.get("/shops")).text
    footer = page[page.index('<footer class="foot">'):]

    for head in ("Product", "For shops", "Legal", "Support"):
        assert f">{head}</p>" in footer
    for link in ("/how-it-works", "/shops", "/for-shops", "/for-shops#join", "/shop-login", "/terms", "/refunds",
                 "/privacy", "/contact#grievance", "/contact", "https://wa.me/919999900002?text=help"):
        assert f'href="{link}"' in footer
    assert "© 2026 Tap N Tray · Made at LPU, for LPU" in text_of(footer)
    assert "+91 99999 00002" in text_of(footer)


async def test_sticky_whatsapp_bar_only_on_home_and_how_it_works(client):
    for path in ("/", "/how-it-works"):
        assert "data-sticky-wa" in (await client.get(path)).text
    for path in ("/shops", "/for-shops", "/shop-login", "/terms"):
        assert "data-sticky-wa" not in (await client.get(path)).text


async def test_home_three_taps_copy(client):
    page = text_of((await client.get("/")).text)
    assert "No app, no sign-up. Pick a shop and your food in chat." in page
    assert "The fee is shown before you pay." in page
    assert "We message you when it's ready. Show the QR, take your food." in page
    assert "Vendor view" not in page                     # the floating vendor card is gone


async def test_how_it_works_faq_has_seven_answers_one_open(client):
    page = (await client.get("/how-it-works")).text

    assert page.count('class="qa-btn"') == 7
    assert page.count('aria-expanded="true"') == 1 and page.count('aria-expanded="false"') == 6
    text = text_of(page)
    for q in ("Is this a delivery service?", "How much extra do I pay?", "How do I pay?",
              "What if the shop can't take my order?", "Can I cancel my order?", "What if I'm late?",
              "Do I need an app?"):
        assert q in text
    assert "Your phone and the kitchen, on the same clock." in text
    assert "Example times. Shops set their own preparation time." in text
    assert "Watch 19 minutes" not in text


async def test_for_shops_has_no_before_after_and_the_new_copy(client):
    text = text_of((await client.get("/for-shops")).text)

    assert "Same kitchen. Different 1 PM." not in text and "Today, without it" not in text
    assert "Payments & pricing" in text and "Start taking orders in a day." in text
    assert "A small commission only on orders you get." in text
    assert "One fixed amount a month, any number of orders." in text


# ── real shop data ──

def test_slot_status_and_dish_labels():
    assert site_shops.slot_status("1:05 PM", 0.3) == "Next slot · 1:05 PM"
    assert site_shops.slot_status("1:05 PM", 0.9) == "Filling fast · 1:05 PM"
    assert site_shops.slot_status("1:05 PM", 1.0) == "Full · ask for 1:05 PM"
    assert site_shops.slot_status(None, None) == "No pickup time left today"
    assert site_shops.dish_label("GUD WALI CHAI (100ML)") == "Gud Wali Chai"
    assert site_shops.dish_label("Veg Momos (6 pcs)") == "Veg Momos"
    assert site_shops.dish_label("Paneer Tikka") == "Paneer Tikka"
    assert site_shops.ring(0.5) == "94.2 188.5" and site_shops.ring(None) == "0.0 188.5"


def test_open_summary_counts_open_shops():
    areas = areas_with({"name": "A"}, {"name": "B", "open": False, "slot": None, "fill": None},
                       {"name": "C", "slot": None, "fill": None}, {"name": "D"})
    summary = site_shops.open_summary(areas)

    assert (summary["open"], summary["total"]) == (3, 4)
    assert [s["name"] for s in summary["shops"]] == ["A", "D", "C"]       # those with a pickup time left first
    assert site_shops.open_summary([]) == {"open": 0, "total": 0, "shops": []}


async def test_shops_show_next_slot_and_fill_from_real_bookings(client, factory, db_session):
    from app.slots.availability import slots_for_today
    from app.slots.engine import ist_now

    from datetime import time
    from sqlalchemy import update
    from app.models import ShopOpeningHours

    now = datetime.now(timezone.utc)
    shop = await factory.shop("Busy Cafe")              # 10 orders a slot
    await db_session.execute(update(ShopOpeningHours).where(ShopOpeningHours.shop_id == shop.id)
                             .values(opens_at=time(0, 0), closes_at=time(23, 59)))     # open all day
    await db_session.commit()
    item = await factory.menu_item(shop, "Masala Dosa (2 pcs)", "70.00")
    await factory.menu_item(shop, "IRANI CHAI", "40.00")
    views = await slots_for_today(db_session, shop, None, now)
    page = text_of((await client.get("/shops")).text)
    if not views:                                       # the last minutes before midnight: nothing left today
        assert "Busy Cafe" in page and "% full" not in page
        return

    slot = PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=ist_now(now).date(),
                      starts_at=views[0].slot.start, ends_at=views[0].slot.end)
    db_session.add(slot)
    await db_session.commit()
    for _ in range(3):
        order = await factory.order(shop, item, status=OrderStatus.confirmed)
        order.pickup_slot_id = slot.id
    await db_session.commit()
    site_shops.clear_cache()

    resp = await client.get("/shops")
    page = text_of(resp.text)
    label = messages.time_label(views[0].slot.start)
    assert f"Busy Cafe Irani Chai · Masala Dosa Next slot · {label}" in page     # menu order (here: by name)
    assert "30% full" in page                           # 3 booked of 10
    assert 'data-open="1"' in resp.text and 'data-area="' in resp.text


async def test_home_open_now_lists_open_shops_only(client, monkeypatch):
    from app.site import pages

    async def two_open(db):
        return areas_with({"name": "South City", "dishes": ["Dosa", "Thali"]}, {"name": "Chai Point", "fill": 0.9},
                          {"name": "Late Dhaba", "open": False, "opens": "Opens 8:00 AM", "slot": None, "fill": None})
    monkeypatch.setattr(pages, "load_areas", two_open)
    page = text_of((await client.get("/")).text)

    assert "2 open right now" in page
    assert "South City Dosa · Thali Next slot · 1:05 PM" in page
    assert "Chai Point Filling fast · 1:05 PM" in page
    assert "Late Dhaba" not in page

    async def none_open(db):
        return areas_with({"name": "Late Dhaba", "open": False, "opens": "Opens 8:00 AM", "slot": None, "fill": None})
    monkeypatch.setattr(pages, "load_areas", none_open)
    assert "No shop is taking orders right now" in text_of((await client.get("/")).text)


async def test_database_down_shows_empty_states_not_fake_shops(client, monkeypatch):
    async def broken(db):
        raise OperationalError("SELECT", {}, Exception("connection refused"))
    monkeypatch.setattr(site_shops, "shops_by_area", broken)

    home = await client.get("/")
    shops = await client.get("/shops")

    assert home.status_code == 200 and shops.status_code == 200
    assert "Shop times aren't loading right now" in text_of(home.text)
    assert "The shop list isn't loading right now" in text_of(shops.text)
    assert "% full" not in shops.text and "data-shop" not in shops.text


async def test_shop_names_are_escaped(client, factory):
    await factory.shop("<b>Evil</b> Cafe")

    resp = await client.get("/shops")

    assert "<b>Evil</b>" not in resp.text and "&lt;b&gt;Evil&lt;/b&gt; Cafe" in resp.text


async def test_shops_page_lists_onboarded_shops_with_hours_and_when_closed_ones_open(client, factory):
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


async def test_shops_filters_cover_every_area(client, monkeypatch):
    from app.site import pages

    async def areas(db):
        return [{"name": "UniMall", "shops": areas_with({"name": "Tealogy", "area": "UniMall"})[0]["shops"]},
                {"name": "Block 34", "shops": areas_with({"name": "Gupta", "area": "Block 34", "open": False,
                                                          "slot": None, "fill": None})[0]["shops"]}]
    monkeypatch.setattr(pages, "load_areas", areas)
    resp = await client.get("/shops")

    assert 'data-area="UniMall">UniMall</button>' in resp.text and 'data-area="Block 34">Block 34</button>' in resp.text
    assert "data-open-only" in resp.text and "1 open right now" in text_of(resp.text)
    assert 'data-text="gupta  block 34"' in resp.text


@pytest.mark.parametrize("now, expected", [
    ("2026-10-19 07:00", "Opens 9:00 AM"),         # Monday, before opening
    ("2026-10-19 18:00", "Opens Wed 9:00 AM"),     # after closing; no hours on Tuesday
])
def test_next_opening(now, expected):
    from datetime import time
    from app.slots.engine import IST

    rows = [(0, time(9), time(17)), (2, time(9), time(17))]
    assert site_shops.next_opening(rows, datetime.strptime(now, "%Y-%m-%d %H:%M").replace(tzinfo=IST)) == expected


def test_next_opening_without_hours_is_none():
    assert site_shops.next_opening([], datetime(2026, 10, 19, 9)) is None


# ── honest numbers ──

BANNED = re.compile(r"\b\d{1,3}(,\d{3})+\+|testimonial|award|AI-powered|trusted by|enterprise|★|⭐", re.I)


@pytest.mark.parametrize("path", PAGES)
async def test_pages_have_no_fake_claims(client, path):
    assert not BANNED.search(text_of((await client.get(path)).text))


async def test_example_amounts_use_the_real_fee_maths(client):
    total = calculate_checkout_amount(Decimal("120"))
    fee = messages.format_inr(total - Decimal("120"))
    for_shops = text_of((await client.get("/for-shops")).text)
    assert f"Student pays {messages.format_inr(total)}" in for_shops
    assert f"₹120 food + {fee} fee, paid by the student" in for_shops
    assert "Your bank gets ₹120" in for_shops
    assert "Example amounts. We agree your plan with you before the trial ends." in for_shops
    assert f"Paid {messages.format_inr(total)}" in text_of((await client.get("/")).text)
    assert f"On a ₹120 order the fee is {fee}." in text_of((await client.get("/how-it-works")).text)


async def test_faq_follows_the_refund_rules(client, monkeypatch):
    monkeypatch.setattr(settings, "PICKUP_GRACE_MINUTES", 25)
    page = text_of((await client.get("/how-it-works")).text)
    assert "Collect your order within 25 minutes after your pickup slot ends" in page
    assert f"usually in {settings.REFUND_DAYS_MIN}–{settings.REFUND_DAYS_MAX} working days" in page


# ── legal pages ──

@pytest.mark.parametrize("path", LEGAL)
async def test_legal_pages_show_draft_banner_and_placeholders(client, monkeypatch, path):
    draft = await client.get(path)
    monkeypatch.setattr(settings, "LEGAL_DRAFT", False)
    final = await client.get(path)

    assert "Draft — under legal review" in draft.text
    assert "Draft — under legal review" not in final.text
    assert "Last updated 2026-10-17" in draft.text
    assert 'aria-current="page"' in draft.text           # the legal page switcher marks this page
    if path != "/refunds":
        assert "[to be added]" in draft.text           # business details not configured in tests


async def test_business_details_come_from_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "GRIEVANCE_OFFICER_NAME", "R. Sharma")
    monkeypatch.setattr(settings, "GRIEVANCE_OFFICER_EMAIL", "grievance@example.in")

    page = text_of((await client.get("/contact")).text)

    assert "R. Sharma" in page and "grievance@example.in" in page
    assert "Forgot your dashboard password?" in page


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


async def test_footer_hides_run_by_until_the_entity_is_set(client, monkeypatch):
    for path in ("/", "/terms", "/shops"):
        assert "Run by" not in text_of((await client.get(path)).text)     # no "Run by [to be added]" anywhere

    monkeypatch.setattr(settings, "LEGAL_ENTITY_NAME", "Tap N Tray Foods LLP")
    assert "Run by Tap N Tray Foods LLP" in text_of((await client.get("/")).text)


# ── vendor lead form ──

def form(**overrides) -> dict:
    return {**GOOD, "website": "", **overrides}


async def test_lead_form_fields_post_to_the_leads_endpoint(client):
    page = (await client.get("/for-shops")).text

    assert 'action="/vendors/lead"' in page and 'method="post"' in page
    for name in ("name", "shop_name", "phone", "area", "website"):
        assert f'name="{name}"' in page
    for label in ("Your name", "Shop name", "Mobile number", "Where on campus"):
        assert f">{label}</label>" in page


async def test_lead_is_stored_and_redirects(client, db_session):
    resp = await client.post("/vendors/lead", data=form())

    assert resp.status_code == 303 and resp.headers["location"] == "/for-shops?lead=sent#join"
    lead = (await db_session.execute(select(VendorLead))).scalar_one()
    assert (lead.name, lead.shop_name, lead.phone, lead.area, lead.status) == (
        "Asha", "Asha's Kitchen", "919876543210", "Block 34", "new")
    thanks = (await client.get("/for-shops?lead=sent")).text
    assert re.search(r'<div class="sent" role="status" data-sent>', thanks)          # shown, not hidden
    assert "We'll call you within a day to set up your shop." in text_of(thanks)


async def test_lead_json_mode_for_the_page_script(client, db_session):
    ok = await client.post("/vendors/lead", data=form(), headers=JSON)
    bad = await client.post("/vendors/lead", data=form(phone="12345", name=""), headers=JSON)
    bot = await client.post("/vendors/lead", data=form(website="http://spam.example"), headers=JSON)

    assert ok.status_code == 200 and ok.json() == {"ok": True}
    assert bad.status_code == 422
    assert bad.json() == {"ok": False, "errors": {"name": "Enter your name.",
                                                  "phone": "Enter a 10-digit Indian mobile number."}}
    assert bot.status_code == 200 and bot.json() == {"ok": True}
    assert await lead_count(db_session) == 1                  # the bad one and the bot stored nothing


@pytest.mark.parametrize("field, value, message", [
    ("name", "", "Enter your name."),
    ("shop_name", "  ", "Enter the shop&#39;s name."),
    ("phone", "12345", "Enter a 10-digit Indian mobile number."),
    ("phone", "5876543210", "Enter a 10-digit Indian mobile number."),
    ("area", "x" * 81, "Keep it under 80 characters."),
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
    limited_json = await a.post("/vendors/lead", data=form(), headers=JSON)
    other = await b.post("/vendors/lead", data=form())

    assert codes == [303] * 5 + [429]
    assert limited_json.status_code == 429 and "Too many requests" in limited_json.json()["errors"]["form"]
    assert other.status_code == 303
    assert await lead_count(db_session) == 6


# ── shop login ──

async def test_shop_login_page_has_a_labelled_form(client):
    page = (await client.get("/shop-login")).text

    assert '<label for="login-user">Username</label>' in page and 'autocomplete="username"' in page
    assert '<label for="login-pass">Password</label>' in page and 'autocomplete="current-password"' in page
    assert 'aria-controls="login-pass"' in page                      # the show/hide button
    assert 'href="https://wa.me/919999900002?text=Forgot%20shop%20password"' in page    # reset on WhatsApp
    assert 'href="/for-shops#join"' in page and "Admins use" not in page
    assert '<meta name="robots" content="noindex">' in page


def test_shop_login_script_uses_the_dashboards_token_and_page():
    site = (STATIC / "site" / "js" / "site.js").read_text(encoding="utf-8")
    dashboard_api = (STATIC / "dashboard" / "api.js").read_text(encoding="utf-8")

    assert 'fetch("/auth/login"' in site
    token_key = re.search(r'var TOKEN_KEY = "([^"]+)"', site).group(1)
    assert f"const TOKEN_KEY = '{token_key}'" in dashboard_api        # the dashboard reads the same key
    assert 'var DASHBOARD = "/dashboard.html"' in site


async def test_shop_login_then_dashboard(client, factory):
    """What the login page does: the existing staff login gives a token, and the dashboard accepts it."""
    shop = await factory.shop("Login Cafe")
    await factory.staff(shop, username="logincafe", password="right-pass")

    wrong = await client.post("/auth/login", json={"username": "logincafe", "password": "nope"})
    right = await client.post("/auth/login", json={"username": "logincafe", "password": "right-pass"})
    dashboard = await client.get("/dashboard.html")
    orders = await client.get("/orders/confirmed", headers={"Authorization": f"Bearer {right.json()['access_token']}"})

    assert wrong.status_code == 401
    assert right.status_code == 200 and right.json()["token_type"] == "bearer"
    assert dashboard.status_code == 200
    assert orders.status_code == 200                          # the dashboard's first call works with that token


# ── dashboards share the v5 brand ──

def test_dashboards_use_the_v5_logo_font_and_accents():
    tokens = (STATIC / "dashboard" / "tokens.css").read_text(encoding="utf-8")
    assert "/site/fonts/manrope.woff2" in tokens and "Rubik" not in tokens and "Shrikhand" not in tokens
    assert "--brand-tomato: #FF6A1F;" in tokens and "--brand-mustard: #FFB020;" in tokens
    assert ':root[data-theme="dark"]' in tokens                       # both themes still there
    for page in ("dashboard.html", "admin.html"):
        markup = (STATIC / page).read_text(encoding="utf-8")
        assert '<symbol id="i-logo" viewBox="0 0 36 36">' in markup and 'id="g-logo"' in markup
    assert "#FF5A1F" in (STATIC / "favicon.svg").read_text(encoding="utf-8")


# ── SEO and old URLs ──

async def test_robots_and_sitemap(client):
    robots = await client.get("/robots.txt")
    sitemap = await client.get("/sitemap.xml")

    assert "Disallow: /admin" in robots.text and "Sitemap: https://tapntray.test/sitemap.xml" in robots.text
    assert sitemap.headers["content-type"].startswith("application/xml")
    for path in [*PAGES, *LEGAL]:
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


async def test_lab_pages_are_gone(client):
    for path in ("/lab/a", "/lab/b", "/lab/c"):
        assert (await client.get(path)).status_code == 404
