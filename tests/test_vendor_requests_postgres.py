"""
A vendor accepting a request at the same moment the expiry job times it out, on real Postgres
(CI `migrations` job sets TEST_POSTGRES_URL). Both go through transition_order with
expected={pending_vendor}, so exactly one wins: either the order waits for payment and the job
skipped it, or it expired and the accept was refused. Never both, never a payment link on an
expired order.

Needs the current schema (it books through the ORM), so it migrates to the latest revision and
names no revision (tests/test_postgres_tests_pin_revisions.py). Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.jobs.orders import expire_requests
from app.models import Area, AuditLog, MenuItem, Order, OrderStatus, Shop, ShopOpeningHours, SubArea
from app.orders.vendor_actions import NotARequest, accept_request
from app.slots.booking import book_order
from app.slots.engine import SlotTime

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
SLOT = SlotTime(time(12, 30), time(12, 45))
ROUNDS = 8


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def a_request(factory) -> Order:
    """A shop with limit 1 and its spot taken, so the second booking is a request."""
    async with factory() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Race Cafe", max_orders_per_slot=1)
        item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
        s.add_all([area, sub, shop, item])
        await s.flush()   # opening hours reference the shop; no ORM relationship orders the INSERTs
        s.add_all([ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=time(9), closes_at=time(17))
                   for d in range(7)])
        await s.commit()
        orders = []
        for phone in ("919800000001", "919800000002"):
            result = await book_order(s, shop_id=shop.id, slot=SLOT, phone=phone, cart={item.id: 1}, now_utc=NOW)
            await s.commit()
            orders.append(result.order)
    assert orders[1].status == OrderStatus.pending_vendor
    return orders[1]


async def race_once(factory) -> tuple[OrderStatus, bool, int, list[str]]:
    request = await a_request(factory)
    expires = request.request_expires_at

    async def vendor_accepts() -> bool:
        async with factory() as s:
            try:
                await accept_request(s, request.id, staff_id=None, now_utc=expires - timedelta(milliseconds=1))
            except NotARequest:
                await s.rollback()
                return False
            await s.commit()
            return True

    accepted, expired = await asyncio.gather(vendor_accepts(), expire_requests(factory, expires))
    async with factory() as s:
        order = await s.get(Order, request.id)
        actions = (await s.execute(select(AuditLog.action).where(
            AuditLog.order_id == request.id, AuditLog.action.in_(["accepted", "auto_expired"])))).scalars().all()
    return order.status, accepted, expired, sorted(actions)


async def run() -> list[tuple]:
    engine = create_async_engine(async_url(PG_URL), pool_size=6, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        return [await race_once(factory) for _ in range(ROUNDS)]
    finally:
        await engine.dispose()


def test_accept_vs_auto_expire_one_wins(migrated, fake_razorpay, sent_whatsapp):
    results = asyncio.run(run())

    for status, accepted, expired, actions in results:
        if accepted:
            assert (status, expired, actions) == (OrderStatus.awaiting_payment, 0, ["accepted"])
        else:
            assert (status, expired, actions) == (OrderStatus.vendor_expired, 1, ["auto_expired"])
    # A payment link was made only for the orders the vendor won
    assert len(fake_razorpay.links) == sum(accepted for _, accepted, _, _ in results)
