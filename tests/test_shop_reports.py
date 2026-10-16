"""
Vendor reports (/shop/reports): today and this week (IST, week from Monday), paid orders only,
minus refunds, and this week's best sellers. Frozen moment: Thursday 15 Jan 2026, 15:00 IST.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import app.api.shop_reports as shop_reports
from app.models import OrderStatus, PaymentRefund

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 15, 0, tzinfo=IST)


def ist(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=IST).astimezone(timezone.utc)


@pytest.fixture
async def vendor(factory, make_client, monkeypatch):
    monkeypatch.setattr(shop_reports, "now_utc", lambda: NOW.astimezone(timezone.utc))
    shop = await factory.shop("Report Cafe")
    staff = await factory.staff(shop)
    client = await make_client()
    client.headers.update(factory.staff_headers(staff))
    return shop, client


@pytest.fixture
async def menu(factory, vendor):
    shop = vendor[0]
    return await factory.menu_item(shop, "Veg Thali", "80.00"), await factory.menu_item(shop, "Masala Dosa", "60.00")


async def order(factory, db, shop, item, status, paid: datetime | None, qty=1, created: datetime | None = None):
    o = await factory.order(shop, item, status=status, qty=qty)
    o.created_at = created or (paid - timedelta(minutes=2))
    o.paid_at = paid
    await db.commit()
    return o


async def refund(db, o, status="processed"):
    """A full refund of the order's own payment."""
    o.razorpay_payment_id = f"pay_{uuid.uuid4().hex[:8]}"
    db.add(PaymentRefund(order_id=o.id, razorpay_payment_id=o.razorpay_payment_id, amount=Decimal("82.00"),
                         reason="vendor_cancelled", status=status))
    await db.commit()


async def test_today_and_week_paid_only_minus_refunds(vendor, menu, factory, db_session):
    shop, client = vendor
    thali, dosa = menu
    S = OrderStatus
    await order(factory, db_session, shop, thali, S.confirmed, ist(15, 10), qty=2)        # today 160
    refunded = await order(factory, db_session, shop, thali, S.cancelled, ist(15, 11))     # today 80, refunded
    await refund(db_session, refunded)
    failed = await order(factory, db_session, shop, dosa, S.cancelled, ist(14, 12))        # week 60, refund failed
    await refund(db_session, failed, status="failed")
    await order(factory, db_session, shop, dosa, S.picked_up, ist(13, 13))                 # week 60
    await order(factory, db_session, shop, dosa, S.picked_up, None, created=ist(12, 9))    # old flow, week 60
    await order(factory, db_session, shop, thali, S.confirmed, ist(11, 23))                # last Sunday: out
    await order(factory, db_session, shop, thali, S.awaiting_payment, None, created=ist(15, 12))   # unpaid: out
    await order(factory, db_session, shop, thali, S.payment_expired, None, created=ist(15, 12))    # unpaid: out
    await order(factory, db_session, shop, thali, S.rejected, None, created=ist(15, 12))           # never paid: out
    other = await factory.shop("Other")
    await order(factory, db_session, other, await factory.menu_item(other, "Burger", "90.00"), S.confirmed,
                ist(15, 10))

    body = (await client.get("/shop/reports")).json()

    assert {k: body["today"][k] for k in ("orders", "refunded_orders", "revenue", "refunded", "net")} == {
        "orders": 2, "refunded_orders": 1, "revenue": "240.00", "refunded": "80.00", "net": "160.00"}
    assert {k: body["week"][k] for k in ("orders", "refunded_orders", "revenue", "refunded", "net")} == {
        "orders": 5, "refunded_orders": 1, "revenue": "420.00", "refunded": "80.00", "net": "340.00"}
    assert body["week"]["from"].startswith("2026-01-12T00:00:00")


async def test_old_flow_partial_refund_is_subtracted(vendor, menu, factory, db_session):
    shop, client = vendor
    thali, _ = menu
    o = await order(factory, db_session, shop, thali, OrderStatus.cancelled, None, created=ist(15, 9))
    o.refund_amount = Decimal("40.00")
    await db_session.commit()

    today = (await client.get("/shop/reports")).json()["today"]

    assert (today["orders"], today["revenue"], today["refunded"], today["net"]) == (1, "80.00", "40.00", "40.00")


async def test_refunded_duplicate_payment_keeps_the_order_paid(vendor, menu, factory, db_session):
    shop, client = vendor
    thali, _ = menu
    o = await order(factory, db_session, shop, thali, OrderStatus.confirmed, ist(15, 10))
    o.razorpay_payment_id = "pay_first"
    db_session.add(PaymentRefund(order_id=o.id, razorpay_payment_id="pay_second", amount=Decimal("82.00"),
                                 reason="duplicate_payment", status="processed"))
    await db_session.commit()

    today = (await client.get("/shop/reports")).json()["today"]

    assert (today["revenue"], today["refunded"], today["net"]) == ("80.00", "0.00", "80.00")


async def test_best_sellers_this_week_by_quantity(vendor, menu, factory, db_session):
    shop, client = vendor
    thali, dosa = menu
    S = OrderStatus
    await order(factory, db_session, shop, dosa, S.confirmed, ist(15, 10), qty=3)
    await order(factory, db_session, shop, thali, S.confirmed, ist(14, 10), qty=2)
    refunded = await order(factory, db_session, shop, thali, S.cancelled, ist(14, 11), qty=5)
    await refund(db_session, refunded)
    await order(factory, db_session, shop, thali, S.confirmed, ist(5, 10), qty=9)          # last week
    await order(factory, db_session, shop, thali, S.awaiting_payment, None, qty=9, created=ist(15, 12))

    best = (await client.get("/shop/reports")).json()["best_sellers"]

    assert [(b["name"], b["qty"], b["revenue"]) for b in best] == [("Masala Dosa", 3, "180.00"),
                                                                   ("Veg Thali", 2, "160.00")]


async def test_empty_shop(vendor):
    _, client = vendor

    body = (await client.get("/shop/reports")).json()

    assert (body["today"]["orders"], body["week"]["net"], body["best_sellers"]) == (0, "0.00", [])
