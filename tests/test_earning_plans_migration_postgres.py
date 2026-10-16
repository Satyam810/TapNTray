"""
0013_earning_plans on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL).
Pinned to explicit revisions (see tests/test_postgres_tests_pin_revisions.py): existing shops
become TRIAL and keep their trial_ends_on, a non-zero commission moves into the shop's override,
paid orders get a money snapshot from what they paid, processed refunds get their gateway loss,
and downgrade puts the old columns back. Skipped when TEST_POSTGRES_URL is not set.
"""
import argparse
import asyncio
import os
import pathlib
from datetime import date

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
BEFORE = "0012_launch_ready"
TARGET = "0013_earning_plans"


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


def old_data() -> dict:
    """At 0012: a shop with a 7.5% commission and a trial date, one without; a paid order with a refund."""
    shop = sql("INSERT INTO shops (name, trial_ends_on) VALUES ('Old Shop', DATE '2026-12-31') RETURNING id")[0]["id"]
    sql("UPDATE shops SET commission_percent = 7.5 WHERE id = :s", {"s": shop}, fetch=False)
    sql("INSERT INTO shops (name) VALUES ('Plain Shop')", fetch=False)
    item = sql("INSERT INTO menu_items (shop_id, name, current_price) VALUES (:s, 'Thali', 80) RETURNING id",
               {"s": shop})[0]["id"]
    order = sql("INSERT INTO orders (student_reg_no, shop_id, status, checkout_amount, commission_paise, "
                "vendor_transfer_paise, razorpay_payment_id) "
                "VALUES ('R1', :s, 'picked_up', 163.87, 800, 15200, 'pay_old') RETURNING id", {"s": shop})[0]["id"]
    sql("INSERT INTO order_items (order_id, menu_item_id, qty, price_at_order_time) VALUES (:o, :i, 2, 80)",
        {"o": order, "i": item}, fetch=False)
    sql("INSERT INTO orders (student_reg_no, shop_id, status) VALUES ('R2', :s, 'pending_vendor')", {"s": shop},
        fetch=False)
    sql("INSERT INTO payment_refunds (order_id, razorpay_payment_id, amount, reason, status) "
        "VALUES (:o, 'pay_old', 163.87, 'vendor_cancelled', 'processed')", {"o": order}, fetch=False)
    return {"shop": shop, "order": order}


def test_upgrade_moves_shops_to_trial_and_snapshots_orders_then_downgrade_restores():
    alembic("downgrade", "base")
    alembic("upgrade", BEFORE)
    ids = old_data()

    alembic("upgrade", TARGET)

    assert sql("SELECT version_num FROM alembic_version")[0]["version_num"] == TARGET
    shops = {r["name"]: r for r in sql("SELECT name, plan, next_plan, trial_ends_on, pricing_override::text AS o "
                                       "FROM shops")}
    assert shops["Old Shop"]["plan"] == shops["Plain Shop"]["plan"] == "trial"
    assert shops["Old Shop"]["trial_ends_on"] == date(2026, 12, 31)
    assert '"commission_percent" : "7.50"' in shops["Old Shop"]["o"].replace('": "', '" : "')
    assert shops["Plain Shop"]["o"] is None
    [snap] = sql("SELECT pricing_plan, items_total_paise, student_fee_paise, gateway_fee_estimate_paise, "
                 "vendor_commission_paise, overall_cut_paise, shop_payout_paise, platform_net_paise "
                 "FROM orders WHERE id = :o", {"o": ids["order"]})
    assert snap == {"pricing_plan": "trial", "items_total_paise": 16000, "student_fee_paise": 387,
                    "gateway_fee_estimate_paise": 387, "vendor_commission_paise": 800, "overall_cut_paise": 0,
                    "shop_payout_paise": 15200, "platform_net_paise": 800}
    assert sql("SELECT items_total_paise FROM orders WHERE student_reg_no = 'R2'") == [{"items_total_paise": None}]
    assert sql("SELECT gateway_fee_lost_paise FROM payment_refunds") == [{"gateway_fee_lost_paise": 387}]
    with pytest.raises(IntegrityError):
        sql("UPDATE shops SET plan = 'free'", fetch=False)
    with pytest.raises(IntegrityError):
        sql("UPDATE orders SET shop_payout_paise = -1", fetch=False)
    period = ("INSERT INTO subscription_periods (shop_id, period_start, period_end, due_on, amount_paise) "
              "VALUES (:s, DATE '2026-11-01', DATE '2026-11-30', DATE '2026-11-01', 50000)")
    sql(period, {"s": ids["shop"]}, fetch=False)
    with pytest.raises(IntegrityError):
        sql(period, {"s": ids["shop"]}, fetch=False)
    sql("INSERT INTO whatsapp_message_log (shop_id, phone_masked, kind, billable, cost_paise, month) "
        "VALUES (:s, '91******01', 'utility_template', true, 14, '2026-10')", {"s": ids["shop"]}, fetch=False)

    alembic("downgrade", BEFORE)

    assert not column_exists("shops", "plan")
    assert not column_exists("orders", "items_total_paise")
    assert not column_exists("payment_refunds", "gateway_fee_lost_paise")
    assert not sql("SELECT 1 FROM pg_tables WHERE tablename IN ('subscription_periods', 'whatsapp_message_log')")
    assert sql("SELECT name, commission_percent FROM shops ORDER BY name") == [
        {"name": "Old Shop", "commission_percent": 7.5}, {"name": "Plain Shop", "commission_percent": None}]
    assert sql("SELECT vendor_transfer_paise, commission_paise FROM orders WHERE id = :o", {"o": ids["order"]}) == [
        {"vendor_transfer_paise": 15200, "commission_paise": 800}]

    alembic("upgrade", TARGET)      # and back up again cleanly
    assert column_exists("orders", "platform_net_paise")
