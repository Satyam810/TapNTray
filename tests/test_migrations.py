"""
Static checks on the Alembic chain. The real upgrade/check/downgrade run against
Postgres happens in CI (.github/workflows/ci.yml, job `migrations`).
"""
import contextlib
import io
import pathlib

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import settings

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def alembic_cfg():
    return Config(str(ROOT / "alembic.ini"))


@pytest.fixture
def offline_postgres(monkeypatch):
    # Offline (--sql) mode never connects; it only needs a Postgres URL to pick the dialect.
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:1/offline")


def render_sql(cfg, *args, **kwargs) -> str:
    buf = io.StringIO()
    cfg.stdout = buf
    with contextlib.redirect_stdout(buf):
        if args[0] == "upgrade":
            command.upgrade(cfg, args[1], sql=True)
        else:
            command.downgrade(cfg, args[1], sql=True)
    return buf.getvalue()


def test_chain_is_linear_with_expected_revisions(alembic_cfg):
    script = ScriptDirectory.from_config(alembic_cfg)

    assert script.get_heads() == ["0013_earning_plans"]
    revisions = [rev.revision for rev in script.walk_revisions("base", "heads")]
    assert revisions == [
        "0013_earning_plans", "0012_launch_ready", "0011_vendor_leads", "0010_refund_manual", "0009_admin_panel", "0008_payment_link_url", "0007_search_trgm", "0006_vendor_dashboard", "0005_pickup_slots_v2", "0004_menu_cleanup", "0003_deactivate_zero_price", "0002_reconcile", "0001_baseline",
    ]


def test_old_migrations_are_gone():
    names = sorted(p.name for p in (ROOT / "alembic" / "versions").glob("*.py"))
    assert names == [
        "0001_baseline.py", "0002_reconcile.py", "0003_deactivate_zero_price_items.py", "0004_menu_cleanup.py",
        "0005_pickup_slots_v2.py", "0006_vendor_dashboard.py", "0007_search_trgm.py",
        "0008_payment_link_url.py", "0009_admin_panel.py",
        "0010_refund_manual.py", "0011_vendor_leads.py", "0012_launch_ready.py",
        "0013_earning_plans.py",
    ]


def test_offline_upgrade_renders_expected_statements(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "upgrade", "head")

    for expected in (
        "CREATE TYPE order_status AS ENUM",
        "CREATE TABLE food_courts",
        "SET LOCAL lock_timeout = '5s'",
        "DROP TABLE food_courts",
        "DROP TYPE order_status",
        "ALTER TABLE orders DROP COLUMN is_advance_scheduled",
        "ALTER TABLE orders ALTER COLUMN reminder_sent SET NOT NULL",
        "ALTER TABLE menu_items ALTER COLUMN refund_eligible_after_prep SET NOT NULL",
        "CONSTRAINT ck_orders_status CHECK",
        "CONSTRAINT ck_menu_items_price_nonneg CHECK (current_price >= 0)",
        "CONSTRAINT ck_order_items_qty_pos CHECK (qty > 0)",
        "ON DELETE RESTRICT",
        "ALTER TABLE staff ADD COLUMN is_active BOOLEAN DEFAULT true NOT NULL",
        "CREATE UNIQUE INDEX uq_categories_shop_lower_name ON categories (shop_id, lower(name))",
        "CREATE UNIQUE INDEX uq_orders_pickup_token ON orders (pickup_token) WHERE pickup_token IS NOT NULL",
        "CREATE TABLE zero_price_deactivations",
        "UPDATE menu_items SET is_active = false",
        "ALTER TABLE menu_items ADD COLUMN display_name VARCHAR(24)",
        "CREATE TABLE menu_cleanup_log",
        "-- 0004 menu data cleanup is skipped in offline (--sql) mode",
        "CREATE TABLE shop_order_counters",
        "CREATE TABLE shop_opening_hours",
        "CREATE TABLE shop_capacity_rules",
        "CREATE TABLE pickup_slots",
        "CREATE TABLE payment_events",
        "CREATE TABLE processed_whatsapp_messages",
        "ALTER TABLE shops ADD COLUMN slot_length_minutes",
        "ALTER TABLE shops ADD COLUMN max_orders_per_slot",
        "ALTER TABLE shops ADD COLUMN auto_accept_enabled",
        "ALTER TABLE shops ADD COLUMN prep_lead_minutes",
        "ALTER TABLE shops ADD COLUMN busy_extra_minutes",
        "ALTER TABLE orders ADD COLUMN pickup_slot_id",
        "ALTER TABLE orders ADD COLUMN razorpay_payment_id",
        "CREATE TABLE payment_refunds",
        "INSERT INTO shop_opening_hours",
        "CREATE UNIQUE INDEX uq_orders_razorpay_payment_id ON orders (razorpay_payment_id) "
        "WHERE razorpay_payment_id IS NOT NULL",
        "CREATE INDEX ix_orders_pickup_slot_status ON orders (pickup_slot_id, status)",
        "CONSTRAINT ck_shop_order_counters_last_number_pos CHECK (last_number > 0)",
        "PRIMARY KEY (shop_id, day)",
        "ALTER TABLE menu_items ADD COLUMN out_of_stock_until TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE menu_items ADD COLUMN out_of_stock_manual BOOLEAN DEFAULT false NOT NULL",
        "ALTER TABLE shops ADD COLUMN pickup_instructions VARCHAR(60)",
        "CREATE TABLE menu_change_log",
        "CREATE INDEX ix_menu_change_log_shop_created ON menu_change_log (shop_id, created_at)",
        "CREATE EXTENSION IF NOT EXISTS pg_trgm",
        "ALTER TABLE orders ADD COLUMN payment_link_url TEXT",
        "CREATE INDEX ix_shops_name_trgm ON shops USING gin (name gin_trgm_ops)",
        "CREATE INDEX ix_menu_items_name_trgm ON menu_items USING gin (name gin_trgm_ops)",
        "CREATE INDEX ix_menu_items_display_name_trgm ON menu_items USING gin (display_name gin_trgm_ops)",
    ):
        assert expected in sql, expected
    assert "CONCURRENTLY" not in sql


def test_offline_downgrade_of_0005_drops_only_its_table(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0005_pickup_slots_v2:0004_menu_cleanup")

    for expected in (
        "DROP TABLE shop_order_counters",
        "DROP TABLE pickup_slots",
        "DROP TABLE shop_opening_hours",
        "DROP TABLE shop_capacity_rules",
        "DROP TABLE payment_events",
        "DROP TABLE processed_whatsapp_messages",
        "DROP TABLE payment_refunds",
        "ALTER TABLE orders DROP COLUMN pickup_slot_id",
        "ALTER TABLE shops DROP COLUMN slot_length_minutes",
    ):
        assert expected in sql, expected
    assert "DROP TABLE orders" not in sql
    assert "DROP TABLE shops" not in sql


def test_offline_downgrade_of_0006_drops_only_its_objects(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0006_vendor_dashboard:0005_pickup_slots_v2")

    for expected in (
        "DROP INDEX ix_menu_change_log_shop_created",
        "DROP TABLE menu_change_log",
        "ALTER TABLE shops DROP COLUMN pickup_instructions",
        "ALTER TABLE menu_items DROP COLUMN out_of_stock_until",
        "ALTER TABLE menu_items DROP COLUMN out_of_stock_manual",
    ):
        assert expected in sql, expected
    assert "DROP TABLE menu_items" not in sql
    assert "DROP TABLE shops" not in sql


def test_offline_downgrade_of_0007_drops_only_its_indexes(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0007_search_trgm:0006_vendor_dashboard")

    for expected in ("DROP INDEX ix_menu_items_display_name_trgm", "DROP INDEX ix_menu_items_name_trgm",
                     "DROP INDEX ix_shops_name_trgm"):
        assert expected in sql, expected
    assert "DROP EXTENSION" not in sql
    assert "DROP TABLE" not in sql


def test_offline_downgrade_of_0008_drops_only_its_column(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0008_payment_link_url:0007_search_trgm")

    assert "ALTER TABLE orders DROP COLUMN payment_link_url" in sql
    assert "DROP TABLE" not in sql


def test_offline_upgrade_of_0009_backfills_status_and_adds_only(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "upgrade", "0008_payment_link_url:0009_admin_panel")

    for expected in (
        "ALTER TABLE shops ADD COLUMN status VARCHAR(12) DEFAULT 'onboarded' NOT NULL",
        "UPDATE shops SET status = 'hidden' WHERE is_active = false",
        "ADD CONSTRAINT ck_shops_commission_percent",
        "ALTER TABLE audit_log ADD COLUMN admin_id UUID",
        "CREATE TABLE platform_settings",
    ):
        assert expected in sql, expected
    assert "DROP " not in sql


def test_offline_downgrade_of_0009_drops_only_its_objects(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0009_admin_panel:0008_payment_link_url")

    for expected in ("DROP TABLE platform_settings", "ALTER TABLE shops DROP COLUMN status",
                     "ALTER TABLE audit_log DROP COLUMN admin_id", "ALTER TABLE areas DROP COLUMN display_order"):
        assert expected in sql, expected
    assert "DROP TABLE audit_log" not in sql
    assert "DROP TABLE shops" not in sql


def test_offline_downgrade_renders(alembic_cfg, offline_postgres):
    sql = render_sql(alembic_cfg, "downgrade", "0004_menu_cleanup:base")

    assert "UPDATE menu_items SET is_active = true" in sql
    assert "ALTER TABLE menu_items DROP COLUMN display_name" in sql
    assert "DROP TABLE menu_cleanup_log" in sql
    assert "ON DELETE CASCADE" in sql
    assert "DROP TABLE orders" in sql


def test_offline_0010_only_widens_the_refund_status_check(alembic_cfg, offline_postgres):
    up = render_sql(alembic_cfg, "upgrade", "0009_admin_panel:0010_refund_manual")
    down = render_sql(alembic_cfg, "downgrade", "0010_refund_manual:0009_admin_panel")

    assert "'manual'" in up and "DROP TABLE" not in up
    assert "UPDATE payment_refunds SET status = 'processed' WHERE status = 'manual'" in down
