"""
Admin money and concurrency paths on real Postgres (CI `migrations` job sets TEST_POSTGRES_URL):
- a double-clicked refund (two requests at the same moment) makes exactly one refund row and one
  Razorpay refund;
- two bulk hours applies over overlapping shops at the same moment don't deadlock, and each shop
  ends up with one whole template, never a mix.
Needs the current schema, so it migrates to the latest revision and names no revision. Skipped
without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib
import secrets
import uuid
from datetime import time
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.services.razorpay_client as razorpay_client
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models import (
    AdminUser, Area, MenuItem, Order, OrderItem, OrderStatus, PaymentRefund, Shop, ShopOpeningHours, SubArea,
)
from tests.fake_razorpay import FakeRazorpay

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


class SlowRazorpay(FakeRazorpay):
    """Holds each refund call a moment, so a second request has every chance to overlap."""

    async def create_refund(self, payment_id, amount, notes):
        await asyncio.sleep(0.2)
        return await super().create_refund(payment_id, amount, notes)


async def _setup(s, shops: int = 1):
    area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
    sub = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block")
    made = [Shop(id=uuid.uuid4(), sub_area_id=sub.id, name=f"PG Shop {i}") for i in range(shops)]
    admin = AdminUser(id=uuid.uuid4(), username="pg-root", password_hash="x", master_pin_hash="x")
    s.add_all([area, sub, *made, admin])
    await s.commit()
    token = create_access_token({"admin_id": str(admin.id), "is_admin": True, "role": "super_admin"})
    return made, {"Authorization": f"Bearer {token}"}


async def _run(body):
    engine = create_async_engine(async_url(PG_URL), pool_size=10, max_overflow=0)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        return await body(factory)
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


def test_double_clicked_refund_is_one_refund(migrated, monkeypatch):
    fake = SlowRazorpay()
    monkeypatch.setattr(razorpay_client, "get_razorpay_client", lambda: fake)

    async def body(factory):
        async with factory() as s:
            (shop,), headers = await _setup(s)
            item = MenuItem(id=uuid.uuid4(), shop_id=shop.id, name="Thali", current_price=Decimal("80.00"))
            order = Order(id=uuid.uuid4(), student_reg_no="X", phone_number=None, shop_id=shop.id,
                          status=OrderStatus.abandoned, order_number=1, pickup_token=secrets.token_urlsafe(16),
                          checkout_amount=Decimal("82.00"), razorpay_payment_id="pay_pg_double")
            s.add(item)
            await s.flush()
            s.add(order)
            await s.flush()
            s.add(OrderItem(id=uuid.uuid4(), order_id=order.id, menu_item_id=item.id, qty=1,
                            price_at_order_time=Decimal("80.00")))
            await s.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as c:
            a, b = await asyncio.gather(c.post(f"/admin/orders/{order.id}/refund", json={}),
                                        c.post(f"/admin/orders/{order.id}/refund", json={}))
        async with factory() as s:
            rows = await s.scalar(select(func.count(PaymentRefund.id)))
        return [a.status_code, b.status_code], sorted([a.json()["already_refunded"], b.json()["already_refunded"]]), rows

    codes, already, rows = asyncio.run(_run(body))

    assert codes == [200, 200]
    assert already == [False, True]
    assert rows == 1
    assert len(fake.refunds) == 1


def test_concurrent_bulk_hours_never_mix_templates(migrated):
    async def body(factory):
        async with factory() as s:
            shops, headers = await _setup(s, shops=4)
        ids = [str(shop.id) for shop in shops]
        morning = {"shop_ids": ids[:3], "days": [0, 1, 2, 3, 4, 5, 6],
                   "ranges": [{"opens_at": "08:00", "closes_at": "12:00"}]}
        evening = {"shop_ids": list(reversed(ids[1:])), "days": [0, 1, 2, 3, 4, 5, 6],
                   "ranges": [{"opens_at": "16:00", "closes_at": "22:00"}]}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as c:
            results = await asyncio.gather(*[c.post("/admin/hours/apply", json=t)
                                             for t in (morning, evening, morning, evening)])
        async with factory() as s:
            rows = (await s.execute(select(ShopOpeningHours.shop_id, ShopOpeningHours.opens_at))).all()
        return [r.status_code for r in results], rows, shops

    codes, rows, shops = asyncio.run(_run(body))

    assert codes == [200, 200, 200, 200]
    per_shop: dict = {}
    for shop_id, opens_at in rows:
        per_shop.setdefault(shop_id, set()).add(opens_at)
    assert per_shop[shops[0].id] == {time(8)}
    for shop in shops[1:]:
        assert per_shop[shop.id] in ({time(8)}, {time(16)})      # one whole template, never both
    assert sum(1 for shop_id, _ in rows if shop_id == shops[3].id) == 7
