"""
Earning-plan money paths on Postgres (CI `migrations` job sets TEST_POSTGRES_URL), where real
concurrency happens:
- a subscription link webhook and a "Mark paid" at the same moment record one payment;
- two billing runs at once switch an ended trial once (one audit row) and create each period once;
- an order priced on Postgres keeps its snapshot through a settings change, its payment link and
  a full refund, which records the gateway loss.
Needs the current schema (ORM), so it migrates to the latest revision and names no revision.
Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.billing import plans, subscriptions
from app.billing.config import FeeSettings, PlatformCosts, save_costs, save_defaults
from app.billing.snapshot import apply_snapshot, quote_for_shop
from app.core.config import settings
from app.models import (
    Area, AuditLog, MenuItem, Order, OrderItem, OrderStatus, PaymentRefund, Shop, ShopOpeningHours, SubArea,
    SubscriptionPeriod,
)
from app.orders.payment_links import issue_payment_link
from app.orders.refunds import execute_refund, start_refund

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = date(2026, 3, 10)


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def run(body):
    async def main():
        engine = create_async_engine(async_url(PG_URL), pool_size=10, max_overflow=0)
        try:
            return await body(async_sessionmaker(engine, expire_on_commit=False))
        finally:
            await engine.dispose()
    return asyncio.run(main())


async def new_shop(sessions, **values) -> uuid.UUID:
    async with sessions() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name=f"Shop {uuid.uuid4().hex[:4]}", **values)
        s.add_all([area, sub, shop])
        await s.flush()
        s.add_all([ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=time(0), closes_at=time(23, 59))
                   for d in range(7)])
        await s.commit()
        return shop.id


# ── subscription: webhook vs "Mark paid" ──

def test_link_payment_and_mark_paid_at_once_record_one_payment(migrated):
    outcomes, period = run(_pay_twice)

    assert len([o for o in outcomes if o is True or o == "paid"]) == 1
    assert period.status == "paid"


async def _pay_twice(sessions):
    shop_id = await new_shop(sessions, plan="subscription", subscription_monthly_paise=50000, plan_started_on=TODAY)
    async with sessions() as db:
        await plans.billing_tick(db, TODAY)
        period_id = await db.scalar(select(SubscriptionPeriod.id).where(SubscriptionPeriod.shop_id == shop_id))
    payload = {"event": "payment_link.paid", "payload": {
        "payment_link": {"entity": {"reference_id": f"sub_{period_id}"}},
        "payment": {"entity": {"id": "pay_sub_pg", "amount": 50000}}}}

    async def by_link():
        async with sessions() as db:
            return await subscriptions.record_link_payment(db, payload, period_id)

    async def by_hand():
        async with sessions() as db:
            won = await subscriptions.mark_paid(db, period_id, via="manual", note="cash")
            await db.commit()
            return won

    outcomes = await asyncio.gather(by_link(), by_hand(), by_hand())
    async with sessions() as db:
        return list(outcomes), await db.get(SubscriptionPeriod, period_id)


# ── two billing runs at once ──

def test_two_billing_runs_switch_a_trial_once_and_create_each_period_once(migrated):
    switched_audits, period_count, plan = run(_two_ticks)

    assert (switched_audits, period_count, plan) == (1, 1, "subscription")


async def _two_ticks(sessions):
    shop_id = await new_shop(sessions, plan="trial", trial_ends_on=TODAY - timedelta(days=1), next_plan="subscription",
                             subscription_monthly_paise=49900)

    async def tick():
        async with sessions() as db:
            return await plans.billing_tick(db, TODAY)

    await asyncio.gather(tick(), tick(), tick())
    async with sessions() as db:
        audits = await db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "plan_switched_after_trial"))
        count = await db.scalar(select(func.count(SubscriptionPeriod.id)).where(SubscriptionPeriod.shop_id == shop_id))
        return audits, count, (await db.get(Shop, shop_id)).plan


# ── snapshot through link and refund ──

def test_snapshot_survives_a_settings_change_and_the_refund_is_the_full_amount(migrated, fake_razorpay, monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_ROUTE_ENABLED", True)
    order, refund = run(_book_change_refund)
    [link] = fake_razorpay.links

    # items 16000; Route fee 236 grossed up: ceil(16236 / 0.9764) = 16629; commission 5% = 800
    assert (order.items_total_paise, order.transfer_fee_estimate_paise, order.checkout_amount) == (
        16000, 236, Decimal("166.29"))
    assert (order.vendor_commission_paise, order.shop_payout_paise) == (800, 15200)
    assert link["transfer"].amount_paise == 15200 and link["amount"] == Decimal("166.29")
    assert refund.amount == Decimal("166.29") and refund.gateway_fee_lost_paise == order.gateway_fee_estimate_paise
    assert fake_razorpay.refunds[0]["reverse_all"] is True


async def _book_change_refund(sessions):
    async with sessions() as db:
        await save_costs(db, PlatformCosts(route_transfer_fee_paise=236))
        await db.commit()
    shop_id = await new_shop(sessions, plan="commission", razorpay_account_id="acc_ABCDEFGHIJ1234",
                             pricing_override={"commission_enabled": True, "commission_percent": "5.00"})
    now = datetime.now(timezone.utc)
    async with sessions() as db:
        shop = await db.get(Shop, shop_id)
        item = MenuItem(id=uuid.uuid4(), shop_id=shop_id, name="Thali", current_price=Decimal("80.00"))
        order = Order(id=uuid.uuid4(), student_reg_no="PLACEHOLDER_REG_NO", phone_number="919876500001",
                      shop_id=shop_id, status=OrderStatus.awaiting_payment, order_number=1,
                      pickup_token=uuid.uuid4().hex, accept_mode="auto", accepted_at=now,
                      payment_expires_at=now + timedelta(minutes=2))
        apply_snapshot(order, await quote_for_shop(db, shop, Decimal("160.00")))   # what book_order does
        db.add_all([item, order])
        await db.flush()
        db.add(OrderItem(order_id=order.id, menu_item_id=item.id, qty=2, price_at_order_time=Decimal("80.00")))
        await db.commit()
        order_id = order.id
        # Prices change after the order exists: the order must not notice
        await save_defaults(db, FeeSettings(flat_fee_paise=2000))
        await save_costs(db, PlatformCosts(gateway_fee_percent=Decimal(4), route_transfer_fee_paise=900))
        await db.commit()
        await issue_payment_link(db, order_id, now_utc=now)
        await db.commit()
        await db.execute(Order.__table__.update().where(Order.id == order_id).values(
            status=OrderStatus.confirmed, razorpay_payment_id="pay_snap_pg", paid_at=now))
        await db.commit()
        order = (await db.execute(select(Order).where(Order.id == order_id)
                                  .execution_options(populate_existing=True))).scalar_one()
        refund = await start_refund(db, order_id=order_id, payment_id="pay_snap_pg", amount=order.checkout_amount,
                                    reason="vendor_cancelled")
        await db.commit()
        await execute_refund(db, refund.id)
        row = (await db.execute(select(PaymentRefund).where(PaymentRefund.id == refund.id)
                                .execution_options(populate_existing=True))).scalar_one()
        return order, row
