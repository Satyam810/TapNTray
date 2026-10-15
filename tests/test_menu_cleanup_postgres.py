"""
0004_menu_cleanup on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL).
Builds the rows the migration expects (from its own data file), then checks: upgrade applies
every change and logs it, downgrade restores exactly, the pre-flight aborts on a mismatch with
nothing changed, and downgrade refuses to overwrite values edited after the cleanup.
Skipped when TEST_POSTGRES_URL is not set (local runs use SQLite).
"""
import argparse
import asyncio
import importlib.util
import os
import pathlib

import pytest
from alembic import command
from alembic.config import Config
from alembic.util.exc import CommandError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "alembic" / "versions" / "0004_menu_cleanup.py"
BEFORE = "0003_deactivate_zero_price"
TARGET = "0004_menu_cleanup"  # the migration under test; never "head", so later migrations can't break this


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture(scope="module")
def cleanup():
    spec = importlib.util.spec_from_file_location("menu_cleanup_0004_pg", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def data(cleanup):
    return cleanup.load_data()


@pytest.fixture(autouse=True)
def postgres_settings(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)


def alembic(action: str, revision: str, *x: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=list(x)))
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


def version() -> str:
    return sql("SELECT version_num FROM alembic_version")[0]["version_num"]


def has_column(table: str, column: str) -> bool:
    return bool(sql(
        "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c",
        {"t": table, "c": column},
    ))


def load_fixture(data: dict) -> None:
    """Database at 0003 with exactly the rows 0004 expects (shops/categories get placeholder names)."""
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    items, cats = data["expected_items"], data["expected_categories"]
    category_shop = {cid: c["shop_id"] for cid, c in cats.items()}
    for item in items.values():
        if item["category_id"]:
            category_shop.setdefault(item["category_id"], item["shop_id"])
    shop_ids = {i["shop_id"] for i in items.values()} | set(category_shop.values())
    for n, shop_id in enumerate(sorted(shop_ids)):
        sql("INSERT INTO shops (id, name) VALUES (CAST(:id AS uuid), :name)", {"id": shop_id, "name": f"Shop {n}"},
            fetch=False)
    for cid, shop_id in sorted(category_shop.items()):
        cat = cats.get(cid, {"name": f"Category {cid[:8]}", "is_active": True})
        sql("INSERT INTO categories (id, shop_id, name, is_active) VALUES (CAST(:id AS uuid), CAST(:shop AS uuid), :name, :active)",
            {"id": cid, "shop": shop_id, "name": cat["name"], "active": cat["is_active"]}, fetch=False)
    for iid, item in sorted(items.items()):
        sql("INSERT INTO menu_items (id, shop_id, category_id, name, variant, current_price, is_active) "
            "VALUES (CAST(:id AS uuid), CAST(:shop AS uuid), CAST(:cat AS uuid), :name, :variant, CAST(:price AS numeric), :active)",
            {"id": iid, "shop": item["shop_id"], "cat": item["category_id"], "name": item["name"],
             "variant": item["variant"], "price": item["price"], "active": item["is_active"]}, fetch=False)


def live_items(ids) -> dict:
    rows = sql("SELECT id::text AS id, shop_id::text AS shop_id, category_id::text AS category_id, name, variant, "
               "current_price::text AS price, is_active FROM menu_items WHERE id::text = ANY(:ids)", {"ids": list(ids)})
    return {r.pop("id"): r for r in rows}


def live_categories(ids) -> dict:
    rows = sql("SELECT id::text AS id, shop_id::text AS shop_id, name, is_active FROM categories "
               "WHERE id::text = ANY(:ids)", {"ids": list(ids)})
    return {r.pop("id"): r for r in rows}


def test_fresh_database_gets_schema_only():
    alembic("downgrade", "base")
    alembic("upgrade", TARGET)

    assert version() == TARGET
    assert has_column("menu_items", "display_name")
    assert sql("SELECT count(*) AS n FROM menu_cleanup_log")[0]["n"] == 0


def test_upgrade_applies_every_change_and_downgrade_restores_exactly(data):
    load_fixture(data)

    alembic("upgrade", TARGET)

    assert version() == TARGET
    assert sql("SELECT count(*) AS n FROM menu_cleanup_log")[0]["n"] == len(data["changes"])
    final = {}
    for c in data["changes"]:
        final[(c["table"], c["id"], c["column"])] = c["new"]
    for (table, row_id, column), new in final.items():
        value = sql(f"SELECT {column} AS v FROM {table} WHERE id::text = :id", {"id": row_id})[0]["v"]
        assert value == new, (table, row_id, column)

    alembic("downgrade", BEFORE)

    assert version() == BEFORE
    assert not has_column("menu_items", "display_name")
    assert live_items(data["expected_items"]) == data["expected_items"]
    assert live_categories(data["expected_categories"]) == data["expected_categories"]

    alembic("upgrade", TARGET)
    assert version() == TARGET


def test_preflight_aborts_and_changes_nothing_when_a_row_differs(data):
    load_fixture(data)
    item_id = next(c["id"] for c in data["changes"] if c["table"] == "menu_items")
    sql("UPDATE menu_items SET name = name || ' (edited)' WHERE id::text = :id", {"id": item_id}, fetch=False)

    with pytest.raises((RuntimeError, CommandError), match="pre-flight check failed"):
        alembic("upgrade", TARGET)

    assert version() == BEFORE
    assert not has_column("menu_items", "display_name")


def test_unrelated_menu_data_needs_explicit_skip(data):
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    sql("INSERT INTO shops (name) VALUES ('Other campus shop')", fetch=False)
    sql("INSERT INTO menu_items (shop_id, name, current_price) SELECT id, 'Tea', 10 FROM shops", fetch=False)

    with pytest.raises((RuntimeError, CommandError), match="pre-flight check failed"):
        alembic("upgrade", TARGET)
    assert version() == BEFORE

    alembic("upgrade", TARGET, "skip_menu_cleanup=1")
    assert version() == TARGET
    assert sql("SELECT count(*) AS n FROM menu_cleanup_log")[0]["n"] == 0


def test_downgrade_refuses_to_overwrite_later_edits_unless_forced(data):
    load_fixture(data)
    alembic("upgrade", TARGET)
    renamed = next(c for c in data["changes"] if c["column"] == "name")
    sql("UPDATE menu_items SET name = 'Vendor edit' WHERE id::text = :id", {"id": renamed["id"]}, fetch=False)

    with pytest.raises((RuntimeError, CommandError), match="edited after the cleanup"):
        alembic("downgrade", BEFORE)
    assert version() == TARGET

    alembic("downgrade", BEFORE, "force_menu_cleanup_downgrade=1")
    assert version() == BEFORE
    assert live_items([renamed["id"]])[renamed["id"]]["name"] == "Vendor edit"
