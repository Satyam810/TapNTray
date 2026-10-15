"""
0005_pickup_slots_v2 on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL).
Pinned to explicit revisions (see tests/test_postgres_tests_pin_revisions.py): an existing shop
gets the slot defaults and 09:00-17:00 opening hours on all 7 days; downgrade removes it all.
Skipped when TEST_POSTGRES_URL is not set (local runs use SQLite).
"""
import argparse
import asyncio
import os
import pathlib

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
BEFORE = "0004_menu_cleanup"
TARGET = "0005_pickup_slots_v2"
NEW_TABLES = ("shop_order_counters", "shop_opening_hours", "shop_capacity_rules", "pickup_slots",
              "payment_events", "processed_whatsapp_messages", "payment_refunds")


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture(autouse=True)
def postgres_settings(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)


def alembic(action: str, revision: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    getattr(command, action)(cfg, revision)


def sql(statement: str, params: dict | None = None, fetch: bool = True):
    async def run():
        engine = create_async_engine(async_url(PG_URL))
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(statement), params or {})
                return [dict(r) for r in result.mappings().all()] if fetch else None
        finally:
            await engine.dispose()
    return asyncio.run(run())


def tables() -> set[str]:
    return {r["tablename"] for r in sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def test_existing_shop_gets_defaults_and_opening_hours_then_downgrade_removes_all():
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    sql("INSERT INTO shops (name) VALUES ('Existing Shop')", fetch=False)

    alembic("upgrade", TARGET)

    assert sql("SELECT version_num FROM alembic_version")[0]["version_num"] == TARGET
    assert set(NEW_TABLES) <= tables()
    shop = sql("SELECT slot_length_minutes, max_orders_per_slot, prep_lead_minutes, busy_extra_minutes, "
               "auto_accept_enabled FROM shops")[0]
    assert shop == {"slot_length_minutes": 15, "max_orders_per_slot": 10, "prep_lead_minutes": 10,
                    "busy_extra_minutes": 0, "auto_accept_enabled": True}
    hours = sql("SELECT weekday, opens_at::text AS o, closes_at::text AS c FROM shop_opening_hours ORDER BY weekday")
    assert hours == [{"weekday": d, "o": "09:00:00", "c": "17:00:00"} for d in range(7)]
    assert sql("SELECT razorpay_payment_id, payment_expires_at FROM orders LIMIT 0") == []

    alembic("downgrade", BEFORE)

    assert not set(NEW_TABLES) & tables()
    assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'shops' "
                   "AND column_name = 'max_orders_per_slot'")
    assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'orders' "
                   "AND column_name = 'pickup_slot_id'")

    alembic("upgrade", TARGET)
    assert sql("SELECT count(*) AS n FROM shop_opening_hours")[0]["n"] == 7
