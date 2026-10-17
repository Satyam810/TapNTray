"""
next_order_number under real concurrency on Postgres (CI `migrations` job sets TEST_POSTGRES_URL).
Skipped when TEST_POSTGRES_URL is not set (local runs use SQLite, which serializes writers).
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.orders.numbers import next_order_number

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


def test_parallel_calls_never_repeat_a_number(migrated):
    async def run() -> list[int]:
        engine = create_async_engine(async_url(PG_URL), pool_size=20, max_overflow=0)
        shop_id = uuid.uuid4()
        try:
            async with engine.begin() as conn:
                await conn.execute(text("INSERT INTO shops (id, name) VALUES (:id, 'Race Shop')"), {"id": shop_id})
            factory = async_sessionmaker(engine, expire_on_commit=False)

            async def one() -> int:
                async with factory() as s:
                    n = await next_order_number(s, shop_id, date(2026, 1, 15))
                    await s.commit()
                    return n

            return await asyncio.gather(*(one() for _ in range(20)))
        finally:
            await engine.dispose()

    numbers = asyncio.run(run())

    assert sorted(numbers) == list(range(1, 21))
