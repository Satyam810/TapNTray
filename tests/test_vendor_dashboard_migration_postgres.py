"""
0006_vendor_dashboard on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL).
Pinned to explicit revisions (see tests/test_postgres_tests_pin_revisions.py): existing shops and
items keep working (new columns are NULL), the history table accepts a row and survives deleting
its item (ON DELETE SET NULL); downgrade removes it all. Skipped when TEST_POSTGRES_URL is not set.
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
BEFORE = "0005_pickup_slots_v2"
TARGET = "0006_vendor_dashboard"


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


def column_exists(table: str, column: str) -> bool:
    return bool(sql("SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c",
                    {"t": table, "c": column}))


def test_existing_rows_keep_working_history_survives_delete_then_downgrade_removes_all():
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    shop_id = sql("INSERT INTO shops (name) VALUES ('Existing Shop') RETURNING id")[0]["id"]
    item_id = sql("INSERT INTO menu_items (shop_id, name, current_price) VALUES (:s, 'Thali', 80) RETURNING id",
                  {"s": shop_id})[0]["id"]

    alembic("upgrade", TARGET)

    assert sql("SELECT version_num FROM alembic_version")[0]["version_num"] == TARGET
    assert sql("SELECT out_of_stock_until, out_of_stock_manual FROM menu_items") == [
        {"out_of_stock_until": None, "out_of_stock_manual": False}]
    assert sql("SELECT pickup_instructions FROM shops") == [{"pickup_instructions": None}]
    sql("INSERT INTO menu_change_log (shop_id, menu_item_id, subject, field, old_value, new_value) "
        "VALUES (:s, :i, 'Thali', 'price', '80.00', '90.00')", {"s": shop_id, "i": item_id}, fetch=False)
    sql("DELETE FROM menu_items WHERE id = :i", {"i": item_id}, fetch=False)
    assert sql("SELECT menu_item_id, subject FROM menu_change_log") == [{"menu_item_id": None, "subject": "Thali"}]

    alembic("downgrade", BEFORE)

    assert not sql("SELECT 1 FROM pg_tables WHERE tablename = 'menu_change_log'")
    assert not column_exists("menu_items", "out_of_stock_until")
    assert not column_exists("menu_items", "out_of_stock_manual")
    assert not column_exists("shops", "pickup_instructions")
    assert sql("SELECT name FROM shops") == [{"name": "Existing Shop"}]
