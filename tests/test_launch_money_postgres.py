"""
Launch money paths on Postgres (CI `migrations` job sets TEST_POSTGRES_URL):
- with Route on, the payment link carries item total minus commission and the split is saved
  on the order by the conditional update; two links issued at once save only one;
- a routed refund is sent with reverse_all and returns the full amount paid, fee included;
- many messages from one phone at the same moment leave one whatsapp_contacts row.
Needs the current schema (ORM), so it migrates to the latest revision and names no revision.
Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Area, MenuItem, Order, OrderItem, OrderStatus, Shop, SubArea, WhatsAppContact
from app.orders.payment_links import issue_payment_link
from app.orders.refunds import execute_refund, start_refund
from app.services.payment import calculate_checkout_amount
from app.services.razorpay_client import Transfer
from app.services.whatsapp_window import record_inbound

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
ACCOUNT = "acc_ABCDEFGHIJ1234"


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
    """Runs body(sessions) on its own engine and event loop (alembic above runs its own loop)."""
    async def main():
        engine = create_async_engine(async_url(PG_URL), pool_size=10, max_overflow=0)
        try:
            return await body(async_sessionmaker(engine, expire_on_commit=False))
        finally:
            await engine.dispose()
    return asyncio.run(main())


async def accepted_order(factory) -> uuid.UUID:
    """An accepted, unpaid order for 2 x ₹80 at a shop with a linked account and 5% commission."""
    now = datetime.now(timezone.utc)
    async with factory() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Route Cafe", razorpay_account_id=ACCOUNT,
                    plan="commission", pricing_override={"commission_enabled": True, "commission_percent": "5.00"})
        item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
        order = Order(id=uuid.uuid4(), student_reg_no="PLACEHOLDER_REG_NO", phone_number="919876500001",
                      shop_id=shop.id, status=OrderStatus.awaiting_payment, order_number=1,
                      pickup_token=uuid.uuid4().hex, accept_mode="auto", accepted_at=now,
                      payment_expires_at=now + timedelta(minutes=2))
        s.add_all([area, sub, shop, item, order])
        await s.flush()
        s.add(OrderItem(order_id=order.id, menu_item_id=item.id, qty=2, price_at_order_time=Decimal("80.00")))
        await s.commit()
        return order.id


def test_route_split_is_saved_once_even_when_two_links_race(migrated, fake_razorpay, monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_ROUTE_ENABLED", True)
    order = run(_race_two_links)

    assert all(link["transfer"] == Transfer(ACCOUNT, 15200) for link in fake_razorpay.links)
    assert order.razorpay_payment_link_id in {link["id"] for link in fake_razorpay.links}
    assert (order.shop_payout_paise, order.vendor_commission_paise, order.route_account_id) == (15200, 800, ACCOUNT)
    assert order.checkout_amount == calculate_checkout_amount(Decimal("160.00"))


async def _race_two_links(sessions) -> Order:
    order_id = await accepted_order(sessions)
    now = datetime.now(timezone.utc)

    async def issue():
        async with sessions() as db:
            try:
                url = await issue_payment_link(db, order_id, now_utc=now)
                await db.commit()
                return url
            except Exception:
                await db.rollback()
                return None

    await asyncio.gather(issue(), issue())
    async with sessions() as db:
        return await db.get(Order, order_id)


def test_routed_refund_reverses_the_transfer_for_the_full_amount(migrated, fake_razorpay):
    outcome = run(_routed_refund)

    [call] = fake_razorpay.refunds
    assert outcome.status == "processed"
    assert call["reverse_all"] is True
    assert call["amount"] == calculate_checkout_amount(Decimal("160.00"))


async def _routed_refund(sessions):
    order_id = await accepted_order(sessions)
    async with sessions() as db:
        order = await db.get(Order, order_id)
        order.status = OrderStatus.confirmed
        order.checkout_amount = calculate_checkout_amount(Decimal("160.00"))
        order.razorpay_payment_id = "pay_route_pg"
        order.route_account_id = ACCOUNT
        await db.commit()
        refund = await start_refund(db, order_id=order_id, payment_id="pay_route_pg", amount=order.checkout_amount,
                                    reason="vendor_cancelled")
        await db.commit()

        return await execute_refund(db, refund.id)


def test_simultaneous_messages_from_one_phone_leave_one_contact_row(migrated):
    base = datetime.now(timezone.utc)
    rows, last = run(lambda sessions: _eight_messages(sessions, base))

    assert rows == 1
    assert base <= last <= base + timedelta(seconds=7)


async def _eight_messages(sessions, base):

    async def write(i: int):
        async with sessions() as db:
            await record_inbound(db, "+91 98000 00001", base + timedelta(seconds=i))
            await db.commit()

    await asyncio.gather(*(write(i) for i in range(8)))

    async with sessions() as db:
        rows = (await db.execute(select(func.count()).select_from(WhatsAppContact))).scalar_one()
        last = await db.scalar(select(WhatsAppContact.last_inbound_at))
    return rows, last
