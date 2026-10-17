"""
The vendor menu API on real Postgres (CI `migrations` job sets TEST_POSTGRES_URL). SQLite doesn't
enforce foreign keys and stores timestamps without a zone, so this checks what it can't: history rows
are inserted after the category or item they point at, deleting an item keeps its history
(ON DELETE SET NULL), and "back at" times compare correctly as timestamptz.

Needs the current schema, so it migrates to the latest revision and names no revision
(tests/test_postgres_tests_pin_revisions.py). Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import uuid
from datetime import datetime, time, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.menu.stock import available
from app.models import Area, MenuChange, MenuItem, Shop, ShopOpeningHours, Staff, SubArea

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


async def scenario() -> dict:
    engine = create_async_engine(async_url(PG_URL))
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with factory() as s:
            area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
            sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
            shop = Shop(id=uuid.uuid4(), sub_area_id=sub.id, name="PG Cafe")
            staff = Staff(id=uuid.uuid4(), shop_id=shop.id, username="pg-staff", password_hash="x")
            s.add_all([area, sub, shop, staff])
            await s.flush()
            s.add_all([ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=time(9), closes_at=time(17))
                       for d in range(7)])
            await s.commit()
        token = create_access_token({"staff_id": str(staff.id), "shop_id": str(shop.id)})
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as c:
            category = await c.post("/menu/categories", json={"name": "Meals"})
            item = await c.post("/menu", json={"name": "Thali", "current_price": "80.00",
                                               "category_id": category.json()["id"]})
            later = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(microsecond=0)
            stock = await c.put(f"/menu/{item.json()['id']}/stock", json={"mode": "until", "until": later.isoformat()})
            bulk = await c.post("/menu/bulk/price", json={"item_ids": [item.json()["id"]], "percent": "10"})
            spare = await c.post("/menu", json={"name": "Spare", "current_price": "5.00"})
            deleted = await c.delete(f"/menu/{spare.json()['id']}")
            history = await c.get("/menu/history")

        async with factory() as s:
            item_id = uuid.UUID(item.json()["id"])
            hidden_now = await s.scalar(select(MenuItem.id).where(MenuItem.id == item_id, available()))
            back_later = await s.scalar(select(MenuItem.id).where(
                MenuItem.id == item_id, available(later + timedelta(seconds=1))))
            spare_rows = (await s.execute(select(MenuChange.menu_item_id).where(MenuChange.subject == "Spare"))
                          ).scalars().all()
        return {"codes": [r.status_code for r in (category, item, stock, bulk, spare, deleted, history)],
                "stock": stock.json(), "price": bulk.json()[0]["current_price"], "deleted": deleted.json(),
                "fields": sorted(h["field"] for h in history.json()), "hidden_now": hidden_now,
                "back_later": back_later, "item_id": item_id, "later": later, "spare_rows": spare_rows}
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


def test_menu_api_on_postgres(migrated):
    r = asyncio.run(scenario())

    assert r["codes"] == [201, 201, 200, 200, 201, 200, 200]
    assert datetime.fromisoformat(r["stock"]["back_at"]) == r["later"]
    assert r["stock"]["in_stock"] is False
    assert r["price"] == "88.00"
    assert r["deleted"]["action"] == "deleted"
    assert r["fields"] == ["created", "created", "created", "deleted", "price", "stock"]
    assert r["hidden_now"] is None                       # out of stock until `later`
    assert r["back_later"] == r["item_id"]               # back by itself once `later` has passed
    assert r["spare_rows"] == [None, None]               # history kept, item reference cleared
