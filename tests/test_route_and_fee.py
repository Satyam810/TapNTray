"""
Business model at launch (docs/runbooks/launch.md): the student pays every cost, the shop gets its
full item total, and with Razorpay Route on the shop's transfer is item total minus commission
(0 during the trial) while the platform keeps the fee. Fake Razorpay throughout.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import AuditLog, Order, OrderStatus, PaymentRefund
from app.orders.payment_links import issue_payment_link
from app.orders.refunds import execute_refund, start_refund
from app.orders.split import split_payment
from app.orders.vendor_actions import cancel_by_vendor
from app.services.payment import calculate_checkout_amount
from app.services.razorpay_client import Transfer
from app.slots.booking import book_order
from app.slots.engine import IST, SlotTime

NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
SLOT = SlotTime(time(12, 30), time(12, 45))
ACCOUNT = "acc_ABCDEFGHIJ1234"


@pytest.fixture
def route_on(monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_ROUTE_ENABLED", True)


async def booked(db, factory, *, account: str | None = ACCOUNT, commission: str | None = "5.00"):
    """An auto-accepted order for 2 x ₹80 (item total ₹160) at a shop with the given Route settings."""
    shop = await factory.shop()
    shop.razorpay_account_id = account
    shop.commission_percent = Decimal(commission) if commission is not None else None
    item = await factory.menu_item(shop, "Veg Thali", "80.00")
    await db.commit()
    result = await book_order(db, shop_id=shop.id, slot=SLOT, phone="919876500001", cart={item.id: 2}, now_utc=NOW)
    await db.commit()
    return shop, result.order


async def fresh(db, order_id) -> Order:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


async def actions(db, order_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all())


# ── fee: gateway gross-up plus PLATFORM_FEE_FLAT, rounded up to the paisa ──

@pytest.mark.parametrize("items, rate, flat, total", [
    ("120.00", 0.0236, "0", "122.91"),     # 122.9004... rounds up
    ("100.00", 0.02, "0", "102.05"),       # 102.0408...
    ("100.00", 0.02, "2", "104.09"),       # (100 + 2) / 0.98 = 104.0816...
    ("1.00", 0.0236, "0", "1.03"),
    ("0.98", 0.02, "0", "1.00"),           # exact: no extra paisa
])
def test_fee_is_rounded_up_to_the_paisa(monkeypatch, items, rate, flat, total):
    monkeypatch.setattr(settings, "PAYMENT_GATEWAY_FEE_RATE", rate)
    monkeypatch.setattr(settings, "PLATFORM_FEE_FLAT", Decimal(flat))

    assert calculate_checkout_amount(Decimal(items)) == Decimal(total)


@pytest.mark.parametrize("rate", [0.02, 0.0236])
def test_shop_keeps_the_full_item_total_after_the_gateway_fee(monkeypatch, rate):
    monkeypatch.setattr(settings, "PAYMENT_GATEWAY_FEE_RATE", rate)
    monkeypatch.setattr(settings, "PLATFORM_FEE_FLAT", Decimal("0"))
    for paise in range(100, 200_001, 677):
        items = Decimal(paise) / 100
        total = calculate_checkout_amount(items)
        gateway = (total * Decimal(str(rate))).quantize(Decimal("0.01"), ROUND_HALF_UP)
        assert total - gateway >= items, items
        assert total - gateway - items <= Decimal("0.01"), items     # never more than a paisa extra


def test_negative_flat_fee_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_FEE_FLAT", Decimal("-1"))

    with pytest.raises(ValueError):
        calculate_checkout_amount(Decimal("100"))


async def test_refund_returns_the_full_amount_paid_including_the_fee(db_session, factory, fake_razorpay):
    shop = await factory.shop()
    item = await factory.menu_item(shop, price="120.00")
    order = await factory.order(shop, item, status=OrderStatus.confirmed, checkout_amount="122.91")
    order.razorpay_payment_id = "pay_fee"
    await db_session.commit()

    result = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    outcome = await execute_refund(db_session, result.refund_id)

    assert outcome.amount == Decimal("122.91")
    assert fake_razorpay.refunds[0]["amount"] == Decimal("122.91")


# ── split, in paise ──

@pytest.mark.parametrize("items, checkout, percent, vendor, commission, fee", [
    ("160.00", "163.87", "0", 16000, 0, 387),
    ("160.00", "163.87", "5", 15200, 800, 387),
    ("99.99", "102.41", "7.5", 9249, 750, 242),      # 749.925 rounds half up to 750
    ("0.10", "0.11", "5", 9, 1, 1),                  # 0.5 paisa rounds up
    ("50.00", "51.21", "100", 0, 5000, 121),
])
def test_split_in_paise_adds_up(items, checkout, percent, vendor, commission, fee):
    split = split_payment(Decimal(items), Decimal(checkout), Decimal(percent))

    assert (split.vendor_paise, split.commission_paise, split.fee_paise) == (vendor, commission, fee)
    assert split.vendor_paise + split.commission_paise == split.item_paise


@pytest.mark.parametrize("percent", ["-0.01", "100.01"])
def test_split_refuses_a_bad_percent(percent):
    with pytest.raises(ValueError):
        split_payment(Decimal("10"), Decimal("11"), Decimal(percent))


def test_split_refuses_a_checkout_below_the_item_total():
    with pytest.raises(ValueError):
        split_payment(Decimal("10"), Decimal("9.99"), Decimal("0"))


# ── payment links with Route on and off ──

async def test_link_carries_transfer_of_item_total_minus_commission(db_session, factory, fake_razorpay, route_on):
    _, order = await booked(db_session, factory)

    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    [link] = fake_razorpay.links
    assert link["transfer"] == Transfer(ACCOUNT, 15200)        # 16000 - 5%
    assert link["amount"] == calculate_checkout_amount(Decimal("160.00"))
    saved = await fresh(db_session, order.id)
    assert (saved.vendor_transfer_paise, saved.commission_paise, saved.route_account_id) == (15200, 800, ACCOUNT)


async def test_trial_commission_zero_transfers_the_full_item_total(db_session, factory, fake_razorpay, route_on):
    _, order = await booked(db_session, factory, commission="0")

    await issue_payment_link(db_session, order.id, now_utc=NOW)

    assert fake_razorpay.links[0]["transfer"] == Transfer(ACCOUNT, 16000)


async def test_shop_without_commission_uses_the_platform_default(db_session, factory, fake_razorpay, route_on,
                                                                 monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_COMMISSION_PERCENT", 10.0)
    _, order = await booked(db_session, factory, commission=None)

    await issue_payment_link(db_session, order.id, now_utc=NOW)

    assert fake_razorpay.links[0]["transfer"] == Transfer(ACCOUNT, 14400)


async def test_flag_off_sends_no_transfer(db_session, factory, fake_razorpay):
    assert settings.RAZORPAY_ROUTE_ENABLED is False
    _, order = await booked(db_session, factory)

    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    assert fake_razorpay.links[0]["transfer"] is None
    saved = await fresh(db_session, order.id)
    # The split is still recorded for reports; no account means refunds won't reverse anything
    assert (saved.vendor_transfer_paise, saved.commission_paise, saved.route_account_id) == (15200, 800, None)
    assert "route_skipped_no_account" not in await actions(db_session, order.id)


async def test_no_linked_account_keeps_money_with_platform_and_is_flagged(db_session, factory, fake_razorpay,
                                                                          route_on, client):
    shop, order = await booked(db_session, factory, account=None)
    admin, _ = await factory.admin()

    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()
    overview = (await client.get("/admin/overview", headers=factory.admin_headers(admin))).json()

    assert fake_razorpay.links[0]["transfer"] is None
    assert (await fresh(db_session, order.id)).route_account_id is None
    assert "route_skipped_no_account" in await actions(db_session, order.id)
    assert overview["route_without_account"] == [{"id": str(shop.id), "name": shop.name}]


async def test_overview_lists_no_route_items_while_route_is_off(db_session, factory, client):
    await factory.shop()
    admin, _ = await factory.admin()

    overview = (await client.get("/admin/overview", headers=factory.admin_headers(admin))).json()

    assert overview["route_without_account"] == []


# ── refunds of routed payments ──

async def routed_paid_order(db, factory, *, routed: bool):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.payment_expired, checkout_amount="82.00")
    order.razorpay_payment_id = "pay_route"
    order.route_account_id = ACCOUNT if routed else None
    await db.commit()
    refund = await start_refund(db, order_id=order.id, payment_id="pay_route", amount=Decimal("82.00"),
                                reason="late_payment")
    await db.commit()
    return order, refund


@pytest.mark.parametrize("routed", [True, False])
async def test_refund_reverses_the_transfer_only_for_routed_payments(db_session, factory, fake_razorpay, routed):
    _, refund = await routed_paid_order(db_session, factory, routed=routed)

    outcome = await execute_refund(db_session, refund.id)

    assert outcome.status == "processed"
    assert fake_razorpay.refunds[0]["reverse_all"] is routed
    assert fake_razorpay.refunds[0]["amount"] == Decimal("82.00")


async def test_refused_reversal_stays_pending_then_succeeds_on_retry(db_session, factory, fake_razorpay):
    _, refund = await routed_paid_order(db_session, factory, routed=True)
    fake_razorpay.fail_reversals = 1

    first = await execute_refund(db_session, refund.id)
    second = await execute_refund(db_session, refund.id)

    assert (first.status, second.status) == ("pending", "processed")
    row = await db_session.get(PaymentRefund, refund.id)
    await db_session.refresh(row)
    assert row.attempts == 2
    assert len(fake_razorpay.refunds) == 1


# ── trial end dates ──

async def test_trial_date_is_editable_and_overview_lists_trials_ending_within_a_week(db_session, factory, client):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    today = datetime.now(IST).date()
    soon, later, ended, hidden = [await factory.shop(n) for n in ("Soon", "Later", "Ended", "Hidden")]
    for shop, days in ((soon, 7), (later, 8), (ended, -1), (hidden, 1)):
        reply = await client.patch(f"/admin/shops/{shop.id}", headers=headers,
                                   json={"trial_ends_on": (today + timedelta(days=days)).isoformat()})
        assert reply.status_code == 200, reply.text
        assert reply.json()["trial_ends_on"] == (today + timedelta(days=days)).isoformat()
    await client.patch(f"/admin/shops/{hidden.id}", headers=headers, json={"status": "hidden"})
    audit = (await client.get("/admin/audit?entity_type=shop", headers=headers)).json()

    overview = (await client.get("/admin/overview", headers=headers)).json()

    assert [s["name"] for s in overview["trials_ending"]] == ["Ended", "Soon"]
    assert any("trial_ends_on" in (a["new_value"] or "") for a in audit)


async def test_trial_date_can_be_cleared(db_session, factory, client):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    shop = await factory.shop()
    await client.patch(f"/admin/shops/{shop.id}", headers=headers, json={"trial_ends_on": date(2026, 1, 1).isoformat()})

    reply = await client.patch(f"/admin/shops/{shop.id}", headers=headers, json={"trial_ends_on": None})

    assert reply.json()["trial_ends_on"] is None
