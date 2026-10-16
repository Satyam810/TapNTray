"""
0012_launch_ready on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL).
Pinned to explicit revisions (see tests/test_postgres_tests_pin_revisions.py): existing shops get
commission 0 and no trial date, the split columns have non-negative checks, whatsapp_contacts keys
on the phone; downgrade removes it all. Skipped when TEST_POSTGRES_URL is not set.
"""
import argparse
import asyncio
import os
import pathlib

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
BEFORE = "0011_vendor_leads"
TARGET = "0012_launch_ready"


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


def test_upgrade_resets_commission_adds_columns_then_downgrade_removes_them():
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    shop_id = sql("INSERT INTO shops (name, commission_percent) VALUES ('Old Shop', 7.5) RETURNING id")[0]["id"]
    sql("INSERT INTO shops (name) VALUES ('Default Shop')", fetch=False)

    alembic("upgrade", TARGET)

    assert sql("SELECT version_num FROM alembic_version")[0]["version_num"] == TARGET
    assert sql("SELECT name, commission_percent, trial_ends_on FROM shops ORDER BY name") == [
        {"name": "Default Shop", "commission_percent": 0, "trial_ends_on": None},
        {"name": "Old Shop", "commission_percent": 0, "trial_ends_on": None},
    ]
    sql("UPDATE shops SET trial_ends_on = DATE '2026-12-31' WHERE id = :s", {"s": shop_id}, fetch=False)
    for column in ("vendor_transfer_paise", "commission_paise", "route_account_id"):
        assert column_exists("orders", column)
    checks = {r["conname"]: r["def"] for r in sql(
        "SELECT conname, pg_get_constraintdef(oid) AS def FROM pg_constraint "
        "WHERE conname IN ('ck_orders_vendor_transfer_paise_nonneg', 'ck_orders_commission_paise_nonneg')")}
    assert "vendor_transfer_paise >= 0" in checks["ck_orders_vendor_transfer_paise_nonneg"]
    assert "commission_paise >= 0" in checks["ck_orders_commission_paise_nonneg"]
    sql("INSERT INTO whatsapp_contacts (phone_number, last_inbound_at) VALUES ('919800000001', now())", fetch=False)
    with pytest.raises(IntegrityError):
        sql("INSERT INTO whatsapp_contacts (phone_number, last_inbound_at) VALUES ('919800000001', now())",
            fetch=False)

    alembic("downgrade", BEFORE)

    assert not column_exists("shops", "trial_ends_on")
    assert not column_exists("orders", "vendor_transfer_paise")
    assert not column_exists("orders", "route_account_id")
    assert not sql("SELECT 1 FROM pg_constraint WHERE conname = 'ck_orders_commission_paise_nonneg'")
    assert not sql("SELECT 1 FROM pg_tables WHERE tablename = 'whatsapp_contacts'")
    assert sql("SELECT count(*) AS n FROM shops")[0]["n"] == 2

    alembic("upgrade", TARGET)      # and back up again cleanly
    assert column_exists("shops", "trial_ends_on")
