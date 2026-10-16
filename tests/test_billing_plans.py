"""
Earning plans over time and the admin's Earnings screens (docs/earning-plans.md):
trial switch-over, subscription periods (due / overdue / paid, by link or by hand), the admin API
with its validation and audit rows, the live calculator, the earnings report and CSV, the
WhatsApp cost log, and admin alerts by email.
"""
import csv
import hashlib
import hmac
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.core.database as database_module
from app.billing import plans, subscriptions
from app.billing.config import PlatformCosts, save_costs
from app.billing.report import previous_months, suggested_price
from app.billing.wa_costs import about_shop, record_outbound
from app.core import alerts, email
from app.core.config import settings
from app.models import AuditLog, Order, OrderStatus, PaymentRefund, Shop, SubscriptionPeriod, WhatsAppMessageLog
from app.services import whatsapp
from app.slots.engine import IST
from tests.bot.harness import patch_everywhere

TODAY = datetime.now(IST).date()


@pytest.fixture
async def admin_h(factory):
    admin, _ = await factory.admin()
    return factory.admin_headers(admin)


async def audit_rows(db, action: str) -> list[AuditLog]:
    return list((await db.execute(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.created_at)
                                  .execution_options(populate_existing=True))).scalars())


async def periods(db, shop_id) -> list[SubscriptionPeriod]:
    return list((await db.execute(select(SubscriptionPeriod).where(SubscriptionPeriod.shop_id == shop_id)
                                  .order_by(SubscriptionPeriod.period_start)
                                  .execution_options(populate_existing=True))).scalars())


async def subscription_shop(db, factory, *, started_days_ago=0, monthly=50000, name="Sub Cafe") -> Shop:
    shop = await factory.shop(name)
    shop.plan, shop.subscription_monthly_paise = "subscription", monthly
    shop.plan_started_on = TODAY - timedelta(days=started_days_ago)
    await db.commit()
    return shop


# ── trial switch-over ──

async def test_ended_trial_moves_to_the_next_plan_once(db_session, factory):
    shop = await factory.shop()
    shop.trial_ends_on, shop.next_plan = TODAY - timedelta(days=1), "commission"
    await db_session.commit()

    first = await plans.switch_ended_trials(db_session, TODAY)
    second = await plans.switch_ended_trials(db_session, TODAY)

    await db_session.refresh(shop)
    assert (first, second) == (1, 0)
    assert (shop.plan, shop.next_plan, shop.plan_started_on) == ("commission", None, TODAY)
    [row] = await audit_rows(db_session, "plan_switched_after_trial")
    assert row.admin_id is None and json.loads(row.new_value)["plan"] == "commission"


async def test_trial_is_kept_on_its_last_day_and_when_it_cant_switch(db_session, factory):
    last_day, no_next, no_amount = [await factory.shop(n) for n in ("Last day", "No next", "No amount")]
    last_day.trial_ends_on, last_day.next_plan = TODAY, "commission"
    no_next.trial_ends_on = TODAY - timedelta(days=3)
    no_amount.trial_ends_on, no_amount.next_plan = TODAY - timedelta(days=3), "subscription"
    await db_session.commit()

    assert await plans.switch_ended_trials(db_session, TODAY) == 0
    assert plans.switch_blocked(no_next) == "no next plan chosen"
    assert plans.switch_blocked(no_amount) == "no monthly amount set"


async def test_trial_to_subscription_starts_billing(db_session, factory):
    shop = await factory.shop()
    shop.trial_ends_on, shop.next_plan, shop.subscription_monthly_paise = TODAY - timedelta(days=1), "subscription", 49900
    await db_session.commit()

    result = await plans.billing_tick(db_session, TODAY)

    [period] = await periods(db_session, shop.id)
    assert result["switched"] == 1
    assert (period.period_start, period.amount_paise, period.status) == (TODAY, 49900, "due")


# ── subscription periods ──

def test_months_are_added_with_the_day_clamped():
    from datetime import date
    assert subscriptions.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert subscriptions.period_bounds(date(2026, 1, 31), 1) == (date(2026, 2, 28), date(2026, 3, 30))
    assert subscriptions.add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


async def test_periods_are_created_up_to_today_once_and_keep_their_amount(db_session, factory):
    shop = await subscription_shop(db_session, factory, started_days_ago=40)

    await plans.billing_tick(db_session, TODAY)
    await plans.billing_tick(db_session, TODAY)
    shop.subscription_monthly_paise = 99900          # a new price: later periods only
    await db_session.commit()
    await plans.billing_tick(db_session, TODAY + timedelta(days=40))

    rows = await periods(db_session, shop.id)
    assert [p.amount_paise for p in rows] == [50000, 50000, 99900]
    assert rows[0].period_end == rows[1].period_start - timedelta(days=1)


async def test_unpaid_period_turns_overdue_after_the_grace_days(db_session, factory):
    await save_costs(db_session, PlatformCosts(subscription_grace_days=5))
    shop = await subscription_shop(db_session, factory, started_days_ago=0)
    await plans.billing_tick(db_session, TODAY)

    await plans.billing_tick(db_session, TODAY + timedelta(days=5))
    within = (await periods(db_session, shop.id))[0].status
    await plans.billing_tick(db_session, TODAY + timedelta(days=6))

    assert (within, (await periods(db_session, shop.id))[0].status) == ("due", "overdue")


async def test_mark_paid_by_hand_once_with_a_note(db_session, factory, client, admin_h):
    shop = await subscription_shop(db_session, factory)
    await plans.billing_tick(db_session, TODAY)
    [period] = await periods(db_session, shop.id)

    paid = await client.post(f"/admin/billing/subscriptions/{period.id}/mark-paid", headers=admin_h,
                             json={"note": "UPI ref 123"})
    again = await client.post(f"/admin/billing/subscriptions/{period.id}/mark-paid", headers=admin_h,
                              json={"note": "twice"})

    assert paid.status_code == 200 and paid.json()["status"] == "paid" and paid.json()["note"] == "UPI ref 123"
    assert again.status_code == 409
    [row] = await audit_rows(db_session, "subscription_marked_paid")
    assert json.loads(row.old_value) == {"status": "due"}


async def test_payment_link_is_created_once(db_session, factory, client, admin_h, fake_razorpay):
    shop = await subscription_shop(db_session, factory)
    await plans.billing_tick(db_session, TODAY)
    [period] = await periods(db_session, shop.id)

    first = await client.post(f"/admin/billing/subscriptions/{period.id}/payment-link", headers=admin_h)
    second = await client.post(f"/admin/billing/subscriptions/{period.id}/payment-link", headers=admin_h)

    [link] = fake_razorpay.links
    assert first.json()["payment_link_url"] == second.json()["payment_link_url"] == link["url"]
    assert (link["reference_id"], link["amount"]) == (f"sub_{period.id}", Decimal("500"))
    assert link["notes"]["subscription_period_id"] == str(period.id)


def signed(body: dict) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Razorpay-Signature": sig, "Content-Type": "application/json"}


def link_paid(period_id, amount_paise: int, payment_id="pay_sub_1") -> dict:
    return {"event": "payment_link.paid", "payload": {
        "payment_link": {"entity": {"id": "plink_x", "reference_id": f"sub_{period_id}",
                                    "notes": {"subscription_period_id": str(period_id)}}},
        "payment": {"entity": {"id": payment_id, "amount": amount_paise, "notes": {}}}}}


async def test_paid_link_marks_the_period_paid_once(db_session, factory, client):
    shop = await subscription_shop(db_session, factory)
    await plans.billing_tick(db_session, TODAY)
    [period] = await periods(db_session, shop.id)

    replies = []
    for _ in range(2):
        raw, headers = signed(link_paid(period.id, 50000))
        replies.append((await client.post("/webhook/razorpay", content=raw, headers=headers)).json()["detail"])

    [row] = await periods(db_session, shop.id)
    assert replies == ["Subscription payment: paid", "Subscription payment: already_paid"]
    assert (row.status, row.paid_via, row.razorpay_payment_id) == ("paid", "link", "pay_sub_1")
    assert len(await audit_rows(db_session, "subscription_paid")) == 1


async def test_short_payment_leaves_the_period_unpaid(db_session, factory, client):
    shop = await subscription_shop(db_session, factory)
    await plans.billing_tick(db_session, TODAY)
    [period] = await periods(db_session, shop.id)

    raw, headers = signed(link_paid(period.id, 100))
    reply = await client.post("/webhook/razorpay", content=raw, headers=headers)

    assert reply.json()["detail"] == "Subscription payment: short_payment"
    assert (await periods(db_session, shop.id))[0].status == "due"


# ── admin: plans, defaults, costs ──

async def test_plan_change_is_saved_and_audited(db_session, factory, client, admin_h):
    shop = await factory.shop()

    reply = await client.put(f"/admin/billing/shops/{shop.id}", headers=admin_h, json={
        "plan": "commission", "next_plan": "subscription",
        "pricing_override": {"commission_enabled": True, "commission_percent": "7.5"}})

    body = reply.json()
    assert reply.status_code == 200, reply.text
    assert (body["plan"], body["next_plan"], body["plan_started_on"]) == ("commission", None, TODAY.isoformat())
    assert (body["effective"]["commission_enabled"], body["effective"]["commission_percent"]) == (True, "7.50")
    [row] = await audit_rows(db_session, "shop_plan_updated")
    assert json.loads(row.old_value)["plan"] == "trial"
    assert json.loads(row.new_value)["pricing_override"] == {"commission_enabled": True, "commission_percent": "7.50"}


async def test_same_values_add_no_audit_row(db_session, factory, client, admin_h):
    shop = await factory.shop()

    await client.put(f"/admin/billing/shops/{shop.id}", headers=admin_h, json={"plan": "trial"})

    assert await audit_rows(db_session, "shop_plan_updated") == []


@pytest.mark.parametrize("body, detail", [
    ({"plan": "subscription"}, "monthly subscription amount"),
    ({"next_plan": "subscription"}, "monthly subscription amount"),
    ({"pricing_override": {"commission_enabled": True, "commission_percent": "70",
                           "cut_enabled": True, "cut_percent": "30"}}, "below 100%"),
    ({"plan": "free"}, None),
    ({"subscription_monthly_paise": -1}, None),
])
async def test_plan_validation(db_session, factory, client, admin_h, body, detail):
    shop = await factory.shop()

    reply = await client.put(f"/admin/billing/shops/{shop.id}", headers=admin_h, json=body)

    assert reply.status_code == 422
    if detail:
        assert detail in reply.json()["detail"]


async def test_switching_to_subscription_creates_the_first_period(db_session, factory, client, admin_h):
    shop = await factory.shop()

    reply = await client.put(f"/admin/billing/shops/{shop.id}", headers=admin_h,
                             json={"plan": "subscription", "subscription_monthly_paise": 75000})

    assert reply.json()["latest_period"]["amount_paise"] == 75000
    assert reply.json()["unpaid_periods"] == 1


async def test_defaults_and_costs_are_saved_with_only_the_changes_audited(db_session, client, admin_h):
    current = (await client.get("/admin/billing/settings", headers=admin_h)).json()

    await client.put("/admin/billing/defaults", headers=admin_h,
                     json={**current["defaults"], "cut_enabled": True, "cut_percent": "2"})
    await client.put("/admin/billing/costs", headers=admin_h, json={**current["costs"], "route_transfer_fee_paise": 236})
    await client.put("/admin/billing/costs", headers=admin_h, json={**current["costs"], "route_transfer_fee_paise": 236})
    bad = await client.put("/admin/billing/costs", headers=admin_h, json={**current["costs"], "gateway_fee_percent": "11"})

    [defaults_row] = await audit_rows(db_session, "pricing_defaults_updated")
    [costs_row] = await audit_rows(db_session, "platform_costs_updated")
    assert json.loads(defaults_row.new_value) == {"cut_enabled": True, "cut_percent": "2.00"}
    assert json.loads(costs_row.old_value) == {"route_transfer_fee_paise": 0}
    assert bad.status_code == 422


# ── calculator ──

async def test_calculator_default_is_100_rupees(client, admin_h):
    body = (await client.post("/admin/billing/calculate", headers=admin_h, json={"plan": "trial"})).json()

    assert (body["total_paise"], body["razorpay_takes_paise"], body["shop_payout_paise"], body["platform_net_paise"],
            body["loss"]) == (10242, 242, 10000, 0, False)


async def test_calculator_flags_a_loss(client, admin_h):
    body = (await client.post("/admin/billing/calculate", headers=admin_h, json={
        "plan": "commission", "amount": "250", "draft": {"student_fee_enabled": False}})).json()

    assert body["platform_net_paise"] < 0 and body["loss"] is True


async def test_calculator_uses_the_shops_override_and_route(db_session, factory, client, admin_h, monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_ROUTE_ENABLED", True)
    await save_costs(db_session, PlatformCosts(route_transfer_fee_paise=236))
    await db_session.commit()
    shop = await factory.shop()
    shop.razorpay_account_id = "acc_ABCDEFGHIJ1234"
    shop.pricing_override = {"commission_enabled": True, "commission_percent": "10"}
    await db_session.commit()

    body = (await client.post("/admin/billing/calculate", headers=admin_h,
                              json={"plan": "commission", "shop_id": str(shop.id)})).json()

    assert (body["vendor_commission_paise"], body["transfer_fee_estimate_paise"], body["route"]) == (1000, 236, True)


# ── report ──

async def paid(db, factory, shop, *, fee, commission=0, cut=0, gateway, transfer=0, refunded=False):
    item = await factory.menu_item(shop, f"Item {uuid.uuid4().hex[:4]}", "100.00")
    order = await factory.order(shop, item, status=OrderStatus.picked_up, checkout_amount=str(Decimal(10000 + fee) / 100))
    payment = f"pay_{uuid.uuid4().hex[:8]}"
    await db.execute(Order.__table__.update().where(Order.id == order.id).values(
        paid_at=datetime.now(timezone.utc), razorpay_payment_id=payment, pricing_plan="commission",
        items_total_paise=10000, student_fee_paise=fee, vendor_commission_paise=commission, overall_cut_paise=cut,
        gateway_fee_estimate_paise=gateway, transfer_fee_estimate_paise=transfer,
        shop_payout_paise=10000 - commission - cut, platform_net_paise=fee + commission + cut - gateway - transfer))
    if refunded:
        db.add(PaymentRefund(id=uuid.uuid4(), order_id=order.id, razorpay_payment_id=payment,
                             amount=Decimal(10000 + fee) / 100, reason="vendor_cancelled", status="processed",
                             gateway_fee_lost_paise=gateway))
    await db.commit()
    return order


async def test_earnings_report_income_costs_and_net(db_session, factory, client, admin_h):
    a, b = await factory.shop("A Cafe"), await factory.shop("B Cafe")
    await paid(db_session, factory, a, fee=242, commission=500, cut=100, gateway=242, transfer=236)
    await paid(db_session, factory, a, fee=242, commission=500, gateway=242, transfer=236, refunded=True)
    b.plan, b.subscription_monthly_paise, b.plan_started_on = "subscription", 50000, TODAY
    await db_session.commit()
    await plans.billing_tick(db_session, TODAY)
    [period] = await periods(db_session, b.id)
    await subscriptions.mark_paid(db_session, period.id, via="manual", note="cash")
    await db_session.commit()
    with about_shop(b.id):
        await record_outbound("+919800000001", "utility_template",
                              async_sessionmaker(db_session.bind, expire_on_commit=False))
    await save_costs(db_session, PlatformCosts())   # rates logged above were 0; set the row by hand instead
    await db_session.execute(WhatsAppMessageLog.__table__.update().values(cost_paise=80))
    await db_session.commit()

    data = (await client.get("/admin/earnings", headers=admin_h)).json()

    t = data["totals"]
    assert (t["orders"], t["refunded_orders"]) == (2, 1)
    assert (t["student_fees"], t["commission"], t["cut"], t["subscriptions"]) == (242, 500, 100, 50000)
    assert (t["gateway"], t["transfer"], t["refund_losses"], t["whatsapp"]) == (242, 472, 242, 80)
    assert t["net"] == (242 + 500 + 100 + 50000) - (242 + 472 + 242 + 80)
    shops = {s["shop_name"]: s for s in data["shops"]}
    assert shops["A Cafe"]["net"] == 842 - 956 and shops["B Cafe"]["net"] == 50000 - 80
    assert [m["month"] for m in data["months"]] == [TODAY.strftime("%Y-%m")]
    assert {s["shop_name"] for s in data["suggestions"]} == {"A Cafe", "B Cafe"}


@pytest.mark.parametrize("group, first", [("day", "Date (IST)"), ("month", "Month"), ("shop", "Shop")])
async def test_earnings_csv(db_session, factory, client, admin_h, group, first):
    shop = await factory.shop("=Formula Cafe")
    await paid(db_session, factory, shop, fee=242, gateway=242)

    reply = await client.get(f"/admin/exports/earnings.csv?group={group}", headers=admin_h)

    rows = list(csv.reader(io.StringIO(reply.text)))
    assert rows[0][0] == first and rows[0][-1] == "Net (INR)"
    assert rows[-1][0] == "Total" and rows[-1][1] == "1"
    if group == "shop":
        assert rows[1][0] == "'=Formula Cafe"


def test_suggested_subscription_price():
    costs = PlatformCosts(infra_share_paise=20000, margin_percent=Decimal(25))
    # (300 + 20000) x 1.25 = 25375 paise -> ₹253.75, rounded up to ₹254
    assert suggested_price(Decimal(300), costs) == 25400
    assert previous_months(datetime(2026, 1, 10).date(), 3) == ["2025-12", "2025-11", "2025-10"]


async def test_earnings_need_an_admin(client):
    assert (await client.get("/admin/earnings")).status_code == 401


# ── needs attention ──

async def test_overview_lists_trials_ending_and_overdue_subscriptions(db_session, factory, client, admin_h):
    ending = await factory.shop("Ending")
    ending.trial_ends_on, ending.next_plan = TODAY + timedelta(days=7), "commission"
    stuck = await factory.shop("Stuck")
    stuck.trial_ends_on = TODAY - timedelta(days=2)
    await db_session.commit()
    sub = await subscription_shop(db_session, factory, started_days_ago=20, name="Late Payer")
    await plans.billing_tick(db_session, TODAY)

    data = (await client.get("/admin/overview", headers=admin_h)).json()

    assert [(t["name"], t["next_plan"], t["blocked"]) for t in data["trials_ending"]] == [
        ("Stuck", None, "no next plan chosen"), ("Ending", "commission", None)]
    assert [o["shop_name"] for o in data["subscriptions_overdue"]] == ["Late Payer"]
    assert data["subscriptions_overdue"][0]["shop_id"] == str(sub.id)


# ── WhatsApp cost log ──

@pytest.fixture
def sessions(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    patch_everywhere(monkeypatch, database_module.AsyncSessionLocal, factory)
    return factory


class FakeMeta:
    """Stands in for httpx.AsyncClient: Meta accepts every message."""
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        return type("R", (), {"status_code": 200, "text": "{}"})()


async def test_every_accepted_message_is_logged_with_its_rate(db_session, sessions, factory, monkeypatch):
    shop = await factory.shop()
    await save_costs(db_session, PlatformCosts(wa_rate_utility_paise=14, wa_rate_service_paise=0))
    await db_session.commit()
    monkeypatch.setattr(whatsapp, "_credentials_missing", lambda: False)
    monkeypatch.setattr(whatsapp.httpx, "AsyncClient", FakeMeta)

    with about_shop(shop.id):
        await whatsapp.send_whatsapp_message("+919812345678", "hello")
        await whatsapp.send_whatsapp_template("+919812345678", whatsapp.Template("order_ready", ("12", "Cafe")))
    await whatsapp.send_whatsapp_interactive_buttons("+919812345678", "pick", [{"id": "1", "title": "One"}])

    rows = (await db_session.execute(select(WhatsAppMessageLog).order_by(WhatsAppMessageLog.created_at))).scalars().all()
    assert [(r.kind, r.billable, r.cost_paise, r.shop_id) for r in rows] == [
        ("service", False, 0, shop.id), ("utility_template", True, 14, shop.id), ("service", False, 0, None)]
    assert all("12345678" not in r.phone_masked for r in rows)
    assert rows[0].month == datetime.now(IST).strftime("%Y-%m")


async def test_refused_or_mocked_messages_are_not_logged(db_session, sessions):
    await whatsapp.send_whatsapp_message("+919812345678", "credentials are placeholders: mocked")

    assert await db_session.scalar(select(func.count(WhatsAppMessageLog.id))) == 0


async def test_a_broken_cost_log_never_breaks_sending():
    def broken():
        raise RuntimeError("database down")

    await record_outbound("+919812345678", "service", broken)   # logged, not raised


# ── admin alerts by email ──

async def test_alert_goes_by_email_even_without_a_phone(sessions, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "ADMIN_ALERT_EMAIL", "ops@example.test, owner@example.test")
    monkeypatch.setattr(email, "_send", lambda subject, body: sent.append((subject, body)))

    delivered = await alerts.alert_admin(sessions, "job:test", "background job test failed", timedelta(minutes=60))
    again = await alerts.alert_admin(sessions, "job:test", "background job test failed", timedelta(minutes=60))

    assert (delivered, again) == (True, False)
    assert sent == [("Tap N Tray alert: job:test", "background job test failed")]
    assert email.recipients() == ["ops@example.test", "owner@example.test"]


async def test_email_is_off_without_smtp_and_a_failed_send_is_swallowed(monkeypatch):
    assert email.email_enabled() is False
    assert await email.send_admin_email("s", "b") is False

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "ADMIN_ALERT_EMAIL", "ops@example.test")

    def refuse(subject, body):
        raise OSError("connection refused")

    monkeypatch.setattr(email, "_send", refuse)
    assert await email.send_admin_email("s", "b") is False
