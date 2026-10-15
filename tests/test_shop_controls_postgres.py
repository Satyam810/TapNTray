"""
Vendor control taps racing on Postgres (CI `migrations` job sets TEST_POSTGRES_URL): taps from
two staff phones at the same moment both count, and limits stay in range.
Needs the current schema (ORM), so it migrates to the latest revision and names no revision.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from functools import partial

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Area, Shop, SubArea
from app.shops.controls import add_busy_minutes, change_limit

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


async def run(taps) -> Shop:
    engine = create_async_engine(async_url(PG_URL), pool_size=12, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as s:
            area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
            sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
            shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Tap Cafe", max_orders_per_slot=198)
            s.add_all([area, sub, shop])
            await s.commit()

        async def one(tap):
            async with factory() as s:
                await tap(s, shop.id)
                await s.commit()

        await asyncio.gather(*(one(t) for t in taps))
        async with factory() as s:
            return await s.get(Shop, shop.id)
    finally:
        await engine.dispose()


def test_concurrent_taps_all_count_and_stay_in_range(migrated):
    plus = partial(change_limit, delta=1)
    busy = partial(add_busy_minutes, add=10)

    shop = asyncio.run(run([plus, plus, busy, busy, busy, busy, busy, busy, busy]))

    assert shop.max_orders_per_slot == 200      # 198 + 2
    assert shop.busy_extra_minutes == 60        # 7 x 10, capped at 60
