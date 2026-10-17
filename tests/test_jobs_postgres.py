"""
Jobs and vendor actions racing on Postgres (CI `migrations` job sets TEST_POSTGRES_URL):
- two app instances running the same job at once: every order is changed and messaged once;
- while one instance holds a job's advisory lock, the other skips the run;
- the vendor taps Accept at the moment the request-expiry job runs: exactly one of them wins.
Needs the current schema (ORM), so it migrates to the latest revision and names no revision.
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
from app.jobs import orders as jobs
from app.jobs.locks import EXPIRE_UNPAID, job_lock
from app.models import Area, AuditLog, MenuItem, Order, OrderItem, OrderStatus, Shop, SubArea
from app.orders.vendor_actions import NotARequest, RequestExpired, accept_request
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
        texts.append(order.id)

    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, fake)
    return texts


async def seed_orders(factory, n: int, **fields) -> list[uuid.UUID]:
    async with factory() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Job Cafe")
        item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
        s.add_all([area, sub, shop, item])
        ids = []
        for i in range(n):
            order = Order(id=uuid.uuid4(), student_reg_no="PLACEHOLDER_REG_NO", phone_number=f"91980000{i:04d}",
                          shop_id=shop.id, order_number=i + 1, pickup_token=uuid.uuid4().hex, **fields)
            s.add(order)
            s.add(OrderItem(order_id=order.id, menu_item_id=item.id, qty=1, price_at_order_time=Decimal("80.00")))
            ids.append(order.id)
        await s.commit()
        return ids


async def with_engine(body):
    engine = create_async_engine(async_url(PG_URL), pool_size=10, max_overflow=0)
    try:
        return await body(async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


def test_two_runners_at_once_process_each_order_once(migrated, sent, fake_razorpay):
    now = datetime.now(timezone.utc)

    async def body(factory):
        ids = await seed_orders(factory, 12, status=OrderStatus.awaiting_payment, accepted_at=now,
                                payment_expires_at=now - timedelta(seconds=1), checkout_amount=Decimal("82.05"))
        counts = await asyncio.gather(jobs.expire_unpaid(factory, now), jobs.expire_unpaid(factory, now))
        async with factory() as s:
            expired = await s.scalar(select(func.count(Order.id)).where(Order.status == OrderStatus.payment_expired))
            audits = await s.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "payment_expired"))
        return ids, counts, expired, audits

    ids, counts, expired, audits = asyncio.run(with_engine(body))

    assert sum(counts) == 12 and expired == 12 and audits == 12
    assert sorted(sent) == sorted(ids)            # one message per order, none twice


def test_a_held_lock_makes_the_other_instance_skip(migrated, sent, fake_razorpay):
    now = datetime.now(timezone.utc)

    async def body(factory):
        await seed_orders(factory, 3, status=OrderStatus.awaiting_payment, accepted_at=now,
                          payment_expires_at=now - timedelta(seconds=1), checkout_amount=Decimal("82.05"))
        async with job_lock(factory, EXPIRE_UNPAID) as got:
            assert got is True
            skipped = await jobs.expire_unpaid(factory, now)    # another "instance" while the lock is held
        after = await jobs.expire_unpaid(factory, now)
        return skipped, after

    assert asyncio.run(with_engine(body)) == (0, 3)


def test_vendor_accept_and_request_expiry_at_the_same_moment_one_wins(migrated, sent, fake_razorpay):
    deadline = datetime.now(timezone.utc) + timedelta(seconds=30)

    async def body(factory):
        outcomes = []
        for _ in range(5):
            [order_id] = await seed_orders(factory, 1, status=OrderStatus.pending_vendor, request_expires_at=deadline)

            async def vendor_taps_accept():
                async with factory() as s:
                    try:
                        await accept_request(s, order_id, staff_id=None, now_utc=deadline - timedelta(seconds=1))
                        await s.commit()
                        return "accepted"
                    except (NotARequest, RequestExpired):
                        return "refused"

            tap, expired = await asyncio.gather(vendor_taps_accept(),
                                                jobs.expire_requests(factory, deadline + timedelta(seconds=1)))
            async with factory() as s:
                status = await s.scalar(select(Order.status).where(Order.id == order_id))
                acts = (await s.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all()
            outcomes.append((tap, expired, status, sorted(a for a in acts if a in ("accepted", "auto_expired"))))
        return outcomes

    for tap, expired, status, acts in asyncio.run(with_engine(body)):
        if tap == "accepted":
            assert (expired, status, acts) == (0, OrderStatus.awaiting_payment, ["accepted"])
        else:
            assert (expired, status, acts) == (1, OrderStatus.vendor_expired, ["auto_expired"])
