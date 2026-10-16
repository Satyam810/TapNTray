"""
Auto-accept under real concurrency on Postgres (CI `migrations` job sets TEST_POSTGRES_URL).
The pickup_slots row lock must let exactly `limit` concurrent bookings auto-accept; the rest
become requests. SQLite can't show this (it serializes writers), so it lives here.

Needs the current schema (it books through the ORM), so it migrates to the latest revision
and names no revision (tests/test_postgres_tests_pin_revisions.py). Skipped without TEST_POSTGRES_URL.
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
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Area, MenuItem, Order, OrderStatus, Shop, ShopOpeningHours, SubArea
from app.slots.availability import HOLDING
from app.slots.booking import book_order
from app.slots.engine import SlotTime

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=IST).astimezone(timezone.utc)


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def seed(factory, limit: int) -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as s:
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Race Cafe", max_orders_per_slot=limit)
        item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
        s.add_all([area, sub, shop, item])
        await s.flush()   # opening hours reference the shop; no ORM relationship orders the INSERTs
        s.add_all([ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=time(9), closes_at=time(17))
                   for d in range(7)])
        await s.commit()
        return shop.id, item.id


async def race(slots: list[SlotTime], limit: int) -> tuple[list[bool], int]:
    engine = create_async_engine(async_url(PG_URL), pool_size=len(slots) + 2, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        shop_id, item_id = await seed(factory, limit)

        async def one(slot: SlotTime, n: int) -> bool:
            async with factory() as s:
                result = await book_order(s, shop_id=shop_id, slot=slot, phone=f"9198765{n:05d}",
                                          cart={item_id: 1}, now_utc=NOW)
                await s.commit()
                return result.auto_accepted

        accepted = await asyncio.gather(*(one(slot, n) for n, slot in enumerate(slots)))
        async with factory() as s:
            holding = await s.scalar(select(func.count(Order.id)).where(Order.status.in_(HOLDING)))
            requests = await s.scalar(select(func.count(Order.id)).where(Order.status == OrderStatus.pending_vendor))
            numbers = (await s.execute(select(Order.order_number))).scalars().all()
        assert holding + requests == len(slots)
        assert sorted(numbers) == list(range(1, len(slots) + 1))
        return list(accepted), holding
    finally:
        await engine.dispose()


def test_last_spots_race_exactly_limit_auto_accept(migrated):
    slot = SlotTime(time(12, 30), time(12, 45))

    accepted, holding = asyncio.run(race([slot] * 10, limit=3))

    assert accepted.count(True) == 3
    assert accepted.count(False) == 7
    assert holding == 3


def test_last_single_spot_two_students_one_wins(migrated):
    slot = SlotTime(time(12, 30), time(12, 45))

    accepted, holding = asyncio.run(race([slot, slot], limit=1))

    assert sorted(accepted) == [False, True]
    assert holding == 1


def test_parallel_bookings_for_different_slots_all_auto_accept(migrated):
    slots = [
        SlotTime(time(12, 30), time(12, 45)), SlotTime(time(12, 45), time(13, 0)), SlotTime(time(13, 0), time(13, 15)),
        SlotTime(time(13, 15), time(13, 30)), SlotTime(time(13, 30), time(13, 45)),
    ]

    accepted, holding = asyncio.run(race(slots, limit=1))

    assert accepted == [True] * 5
    assert holding == 5
