"""
Bot search on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL): pg_trgm and
the GIN trigram indexes from migration 0007 exist, typos match ("biriyani" -> Chicken Biryani),
the indexes serve the query, and search inside a shop stays in that shop.

Needs the current schema (it seeds through the ORM), so it migrates to the latest revision and
names no revision (tests/test_postgres_tests_pin_revisions.py). Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.search import search
from app.core.config import settings
from app.models import Area, Category, MenuItem, Shop, SubArea

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRGM_INDEXES = {"ix_shops_name_trgm", "ix_menu_items_name_trgm", "ix_menu_items_display_name_trgm"}


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def seed(s) -> dict[str, uuid.UUID]:
    area = Area(id=uuid.uuid4(), name="North Campus")
    sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block A")
    kitchen = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Hyderabadi Kitchen")
    dosa = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="Dosa Point")
    s.add_all([area, sub, kitchen, dosa])
    await s.flush()
    mains, tiffin = Category(id=uuid.uuid4(), shop_id=kitchen.id, name="Mains"), \
        Category(id=uuid.uuid4(), shop_id=dosa.id, name="Tiffin")
    s.add_all([mains, tiffin])
    await s.flush()
    ids = {}
    for key, shop, cat, name, display, extra in (
        ("biryani", kitchen, mains, "Chicken Biryani", None, {}),
        ("pulao", kitchen, mains, "Veg Pulao", None, {}),
        ("paneer", kitchen, mains, "Paneer Butter Masala With Two Butter Naan", "Paneer Butter Masala", {}),
        ("kebab", kitchen, mains, "Seekh Kebab", None, {"out_of_stock_manual": True}),
        ("dosa", dosa, tiffin, "Masala Dosa", None, {}),
        ("idli", dosa, tiffin, "Idli Vada", None, {}),
    ):
        ids[key] = uuid.uuid4()
        s.add(MenuItem(id=ids[key], shop_id=shop.id, category_id=cat.id, name=name, display_name=display,
                       current_price=Decimal("80.00"), **extra))
        await s.flush()
    ids["kitchen"], ids["dosa_point"] = kitchen.id, dosa.id
    await s.commit()
    return ids


def names(results) -> list[str]:
    return [h.name for h in results.items]


async def run_checks() -> None:
    engine = create_async_engine(async_url(PG_URL))
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as s:
            ids = await seed(s)
            assert names(await search(s, "biriyani")) == ["Chicken Biryani"]
            assert names(await search(s, "chiken biryani")) == ["Chicken Biryani"]
            assert names(await search(s, "masla dosa")) == ["Masala Dosa"]
            assert names(await search(s, "paner butter")) == ["Paneer Butter Masala With Two Butter Naan"]
            assert [sh.name for sh in (await search(s, "dosa pont")).shops] == ["Dosa Point"]
            assert not await search(s, "seekh kebab")   # out of stock
            assert not await search(s, "pizza")
            assert names(await search(s, "dosa", shop_id=ids["kitchen"])) == []
            assert names(await search(s, "biryani", shop_id=ids["kitchen"])) == ["Chicken Biryani"]
            await s.rollback()

            ext = (await s.execute(text("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'"))).all()
            assert ext == [("pg_trgm",)]
            rows = (await s.execute(text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE indexname LIKE '%_trgm'"))).all()
            assert {name for name, _ in rows} == TRGM_INDEXES
            assert all("USING gin" in d and "gin_trgm_ops" in d for _, d in rows)

            # The similarity operator the search uses is served by the trigram index
            await s.execute(text("SET LOCAL enable_seqscan = off"))
            plan = "\n".join(r[0] for r in (await s.execute(text(
                "EXPLAIN SELECT id FROM menu_items WHERE name %> 'biriyani'"))).all())
            assert "ix_menu_items_name_trgm" in plan, plan
            await s.rollback()
            assert (await s.execute(select(MenuItem.id).where(MenuItem.id == ids["dosa"]))).scalar_one()
    finally:
        await engine.dispose()


def test_trigram_search_matches_typos_and_uses_the_indexes(migrated):
    asyncio.run(run_checks())
