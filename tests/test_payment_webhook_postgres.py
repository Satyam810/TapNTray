"""
Razorpay webhooks racing on Postgres (CI `migrations` job sets TEST_POSTGRES_URL):
- payment_link.paid and payment.captured for one payment at the same moment -> exactly one
  confirmation and one student message;
- the same event delivered twice at once -> processed once;
- a late payment reported twice at once -> one refund row, one Razorpay refund.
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

import app.services.whatsapp as whatsapp_module
from app.core.config import settings
from app.models import Area, AuditLog, MenuItem, Order, OrderItem, OrderStatus, PaymentRefund, Shop, SubArea
from app.orders.payment_events import handle_payment_event, parse_payment_event
from tests.bot.harness import patch_everywhere

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.fixture
def sent(monkeypatch):
    texts = []

    async def fake(order, text, template=None):
        texts.append(text)

    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, fake)
    return texts


async def seed(factory, status: OrderStatus, expires_in_min: float) -> uuid.UUID:
    now = datetime.now(timezone.utc)
    async with factory() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Pay Cafe")
        item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
        order = Order(id=uuid.uuid4(), student_reg_no="PLACEHOLDER_REG_NO", phone_number="919876500001",
                      shop_id=shop.id, status=status, order_number=1, pickup_token=uuid.uuid4().hex,
                      checkout_amount=Decimal("82.05"), razorpay_payment_link_id=f"plink_{uuid.uuid4().hex[:8]}",
                      accept_mode="auto", accepted_at=now, payment_expires_at=now + timedelta(minutes=expires_in_min))
        s.add_all([area, sub, shop, item, order])
        await s.flush()
        s.add(OrderItem(order_id=order.id, menu_item_id=item.id, qty=1, price_at_order_time=Decimal("80.00")))
        await s.commit()
        return order.id


def payload(order_id: uuid.UUID, event: str) -> dict:
    return {"event": event, "payload": {
        "payment": {"entity": {"id": "pay_race", "amount": 8205, "notes": {"order_id": str(order_id)}}},
        "payment_link": {"entity": {"reference_id": str(order_id)}},
    }}


async def race(status: OrderStatus, expires_in: float, events: list[tuple[str, str]], fake):
    engine = create_async_engine(async_url(PG_URL), pool_size=len(events) + 2, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        order_id = await seed(factory, status, expires_in)

        async def one(event_type: str, event_id: str):
            async with factory() as s:
                notice = parse_payment_event(payload(order_id, event_type), event_id)
                return (await handle_payment_event(s, notice, datetime.now(timezone.utc))).kind

        kinds = await asyncio.gather(*(one(t, e) for t, e in events))
        async with factory() as s:
            order = await s.get(Order, order_id)
            confirmations = await s.scalar(select(func.count(AuditLog.id)).where(
                AuditLog.order_id == order_id, AuditLog.action == "payment_confirmed"))
            refund_rows = await s.scalar(select(func.count(PaymentRefund.id)))
        return sorted(kinds), order.status, confirmations, refund_rows
    finally:
        await engine.dispose()


def test_two_events_for_one_payment_confirm_exactly_once(migrated, fake_razorpay, sent):
    kinds, status, confirmations, refund_rows = asyncio.run(race(
        OrderStatus.awaiting_payment, 3, [("payment_link.paid", "evt_link"), ("payment.captured", "evt_cap")],
        fake_razorpay))

    assert kinds == ["already_paid", "confirmed"]
    assert (status, confirmations, refund_rows) == (OrderStatus.confirmed, 1, 0)
    assert len(sent) == 1
    assert fake_razorpay.refunds == []


def test_same_event_delivered_twice_at_once_is_processed_once(migrated, fake_razorpay, sent):
    kinds, status, confirmations, _ = asyncio.run(race(
        OrderStatus.awaiting_payment, 3, [("payment_link.paid", "evt_same"), ("payment_link.paid", "evt_same")],
        fake_razorpay))

    assert kinds == ["confirmed", "duplicate_event"]
    assert (status, confirmations) == (OrderStatus.confirmed, 1)
    assert len(sent) == 1


def test_late_payment_reported_twice_at_once_is_refunded_once(migrated, fake_razorpay, sent):
    kinds, status, confirmations, refund_rows = asyncio.run(race(
        OrderStatus.awaiting_payment, -1, [("payment_link.paid", "evt_a"), ("payment.captured", "evt_b")],
        fake_razorpay))

    assert kinds == ["already_handled", "late_payment"]
    assert (status, confirmations, refund_rows) == (OrderStatus.payment_expired, 0, 1)
    assert len(fake_razorpay.refunds) == 1
    assert len(sent) == 1
