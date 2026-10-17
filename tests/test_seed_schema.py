"""The seed never creates tables and matches category names case-insensitively."""
import os
import tempfile
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, Category
from scripts import seed_from_excel


def _sqlite_url() -> str:
    return f"sqlite+aiosqlite:///{os.path.join(tempfile.mkdtemp(prefix='seed-test-'), 'seed.db')}"


def _row(category, item, price="50"):
    return {
        "area": "Food Square", "sub_area": "Block A", "shop": "Pizza Point", "category": category,
        "item": item, "variant": None, "price": Decimal(price), "notes": None,
    }


async def test_seed_fails_clearly_when_tables_are_missing(monkeypatch):
    monkeypatch.setattr(seed_from_excel, "parse_excel", lambda: [_row("Pizza", "Margherita")])

    with pytest.raises(seed_from_excel.SchemaNotMigratedError, match="alembic upgrade head"):
        await seed_from_excel.seed_data(_sqlite_url())


async def test_seed_does_not_create_tables(monkeypatch):
    url = _sqlite_url()
    monkeypatch.setattr(seed_from_excel, "parse_excel", lambda: [_row("Pizza", "Margherita")])

    with pytest.raises(seed_from_excel.SchemaNotMigratedError):
        await seed_from_excel.seed_data(url)

    engine = create_async_engine(url)
    async with engine.connect() as conn:
        missing = await conn.run_sync(seed_from_excel.find_missing_tables)
    await engine.dispose()
    assert set(missing) == set(Base.metadata.tables)


async def test_seed_matches_categories_case_insensitively(monkeypatch, tmp_path):
    url = _sqlite_url()
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setattr(seed_from_excel, "CREDENTIALS_FILE", str(tmp_path / "creds.csv"))
    monkeypatch.setattr(seed_from_excel, "parse_excel", lambda: [
        _row("Pizza", "Margherita"),
        _row("PIZZA", "Farmhouse"),
        _row(" pizza ", "Veg Supreme"),
    ])

    await seed_from_excel.seed_data(url)
    # Running again must not add a case-variant duplicate either
    await seed_from_excel.seed_data(url)

    session = async_sessionmaker(engine)()
    count = (await session.execute(select(func.count(Category.id)))).scalar()
    await session.close()
    await engine.dispose()
    assert count == 1
