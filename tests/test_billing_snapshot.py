"""
The order money snapshot (app/billing/snapshot.py): taken when the order is booked, and the only
numbers the payment link, the Route transfer, refunds and reports use afterwards. A later change
to prices, plans or costs never touches an order that already exists.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.billing.config import FeeSettings, PlatformCosts, save_costs, save_defaults
from app.core.config import settings
from app.models import Order, OrderStatus, PaymentRefund
from app.orders.payment_links import issue_payment_link
from app.orders.refunds import execute_refund
from app.orders.vendor_actions import cancel_by_vendor
from app.services.razorpay_client import Transfer
from app.slots.booking import book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
SLOT = SlotTime(time(12, 30), time(12, 45))
ACCOUNT = "acc_ABCDEFGHIJ1234"
COMMISSION_5 = {"commission_enabled": True, "commission_percent": "5", "cut_enabled": True, "cut_percent": "1"}


async def book(db, factory, *, plan="commission", override=None, account=None):
    """2 x ₹80 = ₹160 of items."""
    shop = await factory.shop()
    shop.plan, shop.pricing_override, shop.razorpay_account_id = plan, override, account
    item = await factory.menu_item(shop, "Veg Thali", "80.00")
    await db.commit()
    result = await book_order(db, shop_id=shop.id, slot=SLOT, phone="919876500001", cart={item.id: 2}, now_utc=NOW)
    await db.commit()
    return shop, await fresh(db, result.order.id)


async def fresh(db, order_id) -> Order:
    return (await db.execute(select(Order).where(Order.id == order_id).execution_options(populate_existing=True))
            ).scalar_one()


def snapshot(o: Order) -> tuple:
    return (o.pricing_plan, o.items_total_paise, o.student_fee_paise, o.gateway_fee_estimate_paise,
            o.transfer_fee_estimate_paise, o.vendor_commission_paise, o.overall_cut_paise, o.shop_payout_paise,
            o.platform_net_paise, o.checkout_amount)


async def test_booking_takes_the_snapshot(db_session, factory):
    _, order = await book(db_session, factory, override=COMMISSION_5)

    # fee: ceil(16000 / 0.9764) - 16000 = 387; commission 800; cut 1% of 16387 = 164
    assert snapshot(order) == ("commission", 16000, 387, 387, 0, 800, 164, 15036, 964, Decimal("163.87"))


async def test_snapshot_is_unchanged_after_settings_change(db_session, factory, fake_razorpay):
    shop, order = await book(db_session, factory, override=COMMISSION_5)
    before = snapshot(order)

    await save_defaults(db_session, FeeSettings(flat_fee_paise=1000, cut_enabled=True, cut_percent=Decimal(9)))
    await save_costs(db_session, PlatformCosts(gateway_fee_percent=Decimal(3), route_transfer_fee_paise=500))
    shop.plan, shop.pricing_override = "trial", None
    await db_session.commit()
    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    assert snapshot(await fresh(db_session, order.id)) == before
    assert fake_razorpay.links[0]["amount"] == Decimal("163.87")


async def test_new_orders_get_the_new_settings(db_session, factory):
    await save_defaults(db_session, FeeSettings(flat_fee_paise=500))
    await db_session.commit()

    _, order = await book(db_session, factory, plan="trial")

    # ceil((16000 + 500) / 0.9764) = 16899
    assert (order.student_fee_paise, order.checkout_amount) == (899, Decimal("168.99"))


@pytest.mark.parametrize("route", [True, False])
async def test_route_transfer_is_the_snapshot_payout_and_its_fee_is_charged(db_session, factory, fake_razorpay,
                                                                           monkeypatch, route):
    monkeypatch.setattr(settings, "RAZORPAY_ROUTE_ENABLED", route)
    await save_costs(db_session, PlatformCosts(route_transfer_fee_paise=236))
    await db_session.commit()
    _, order = await book(db_session, factory, override=COMMISSION_5, account=ACCOUNT)

    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    [link] = fake_razorpay.links
    assert order.transfer_fee_estimate_paise == (236 if route else 0)
    assert link["transfer"] == (Transfer(ACCOUNT, order.shop_payout_paise) if route else None)
    assert link["amount"] == order.checkout_amount


async def test_old_order_without_snapshot_is_priced_once_at_link_time(db_session, factory, fake_razorpay):
    _, order = await book(db_session, factory, plan="trial")
    await db_session.execute(Order.__table__.update().where(Order.id == order.id).values(
        items_total_paise=None, checkout_amount=None, pricing_plan=None))
    await db_session.commit()

    await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    saved = await fresh(db_session, order.id)
    assert (saved.items_total_paise, saved.checkout_amount) == (16000, Decimal("163.87"))


async def test_refund_is_the_full_paid_amount_and_records_the_gateway_loss(db_session, factory, fake_razorpay):
    _, order = await book(db_session, factory, override=COMMISSION_5)
    await db_session.execute(Order.__table__.update().where(Order.id == order.id).values(
        status=OrderStatus.confirmed, razorpay_payment_id="pay_snap", paid_at=NOW))
    await db_session.commit()
    await save_costs(db_session, PlatformCosts(gateway_fee_percent=Decimal(5)))   # changed later: not used
    await db_session.commit()

    result = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    outcome = await execute_refund(db_session, result.refund_id)

    assert outcome.amount == Decimal("163.87") == fake_razorpay.refunds[0]["amount"]
    row = await db_session.get(PaymentRefund, result.refund_id)
    await db_session.refresh(row)
    assert row.gateway_fee_lost_paise == order.gateway_fee_estimate_paise == 387
