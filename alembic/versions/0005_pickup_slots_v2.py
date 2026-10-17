"""pickup slots v2: order counters, slot settings, opening hours, capacity rules, pickup slots

docs/plans/pickup-slots-v2.md, sections 1.1 to 1.6. Only adds things; nothing is dropped and
no order status changes, so old rows and the old bot flow keep working.

- shop_order_counters: atomic per-shop daily order numbers (Task 1).
- shops: slot_length_minutes, max_orders_per_slot, auto_accept_enabled, prep_lead_minutes,
  busy_extra_minutes (vendor settings, with range checks).
- shop_opening_hours (backfilled 09:00-17:00 on all 7 days for every existing shop, the same
  hours as the old fixed slot grid) and shop_capacity_rules (peak overrides, none by default).
- pickup_slots: one row per booked (shop, IST day, start time); the booking lock.
- orders: slot, deadline, acceptance and payment columns (all nullable).
- payment_refunds: one row per refunded Razorpay payment (unique payment id = refund claimed once).
- payment_events and processed_whatsapp_messages: dedup of Razorpay events and WhatsApp messages.

Revision ID: 0005_pickup_slots_v2
Revises: 0004_menu_cleanup
Create Date: 2026-10-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_pickup_slots_v2"
down_revision: Union[str, Sequence[str], None] = "0004_menu_cleanup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)

# Read by tests/test_models_match_migrated_schema.py. (name, table, columns)
NEW_INDEXES = (
    ("ix_shop_opening_hours_shop_id", "shop_opening_hours", ["shop_id"]),
    ("ix_shop_capacity_rules_shop_id", "shop_capacity_rules", ["shop_id"]),
    ("ix_orders_pickup_slot_status", "orders", ["pickup_slot_id", "status"]),
    ("ix_payment_refunds_order_id", "payment_refunds", ["order_id"]),
    ("ix_payment_refunds_status_updated", "payment_refunds", ["status", "updated_at"]),
)
# (name, table, columns, partial-index condition)
NEW_UNIQUE_INDEXES = (
    ("uq_orders_razorpay_payment_id", "orders", ["razorpay_payment_id"], "razorpay_payment_id IS NOT NULL"),
)
# (name, table, columns)
NEW_UNIQUE_CONSTRAINTS = (
    ("uq_shop_opening_hours_shop_day_open", "shop_opening_hours", ["shop_id", "weekday", "opens_at"]),
    ("uq_pickup_slots_shop_date_start", "pickup_slots", ["shop_id", "slot_date", "starts_at"]),
    ("uq_payment_refunds_payment_id", "payment_refunds", ["razorpay_payment_id"]),
)
REFUND_REASONS_SQL = "'late_payment', 'duplicate_payment', 'student_cancelled', 'vendor_cancelled', 'admin_cancelled'"

# (column, server default, check name, check condition)
SHOP_COLUMNS = (
    ("slot_length_minutes", "15", "ck_shops_slot_length_minutes", "slot_length_minutes IN (10, 15, 20, 30)"),
    ("max_orders_per_slot", "10", "ck_shops_max_orders_per_slot", "max_orders_per_slot BETWEEN 1 AND 200"),
    ("prep_lead_minutes", "10", "ck_shops_prep_lead_minutes", "prep_lead_minutes BETWEEN 0 AND 120"),
    ("busy_extra_minutes", "0", "ck_shops_busy_extra_minutes", "busy_extra_minutes BETWEEN 0 AND 60"),
)

# Nullable timestamp/text columns added to orders
ORDER_COLUMNS = (
    ("ready_by", sa.DateTime(timezone=True)),
    ("pickup_deadline", sa.DateTime(timezone=True)),
    ("cancel_deadline", sa.DateTime(timezone=True)),
    ("accept_mode", sa.String(10)),
    ("request_expires_at", sa.DateTime(timezone=True)),
    ("accepted_at", sa.DateTime(timezone=True)),
    ("payment_expires_at", sa.DateTime(timezone=True)),
    ("paid_at", sa.DateTime(timezone=True)),
    ("razorpay_payment_id", sa.Text()),
    ("reminder_sent_at", sa.DateTime(timezone=True)),
    ("cancel_reason", sa.String(40)),
)


def upgrade() -> None:
    op.create_table(
        "shop_order_counters",
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("last_number", sa.Integer(), nullable=False),
        sa.CheckConstraint("last_number > 0", name="ck_shop_order_counters_last_number_pos"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("shop_id", "day"),
    )

    # ── shop settings ──
    op.add_column("shops", sa.Column("auto_accept_enabled", sa.Boolean(), server_default=sa.text("true"),
                                     nullable=False))
    for column, default, check_name, condition in SHOP_COLUMNS:
        op.add_column("shops", sa.Column(column, sa.Integer(), server_default=sa.text(default), nullable=False))
        op.create_check_constraint(check_name, "shops", condition)

    op.create_table(
        "shop_opening_hours",
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("opens_at", sa.Time(), nullable=False),
        sa.Column("closes_at", sa.Time(), nullable=False),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_shop_opening_hours_weekday"),
        sa.CheckConstraint("closes_at > opens_at", name="ck_shop_opening_hours_window"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shop_id", "weekday", "opens_at", name="uq_shop_opening_hours_shop_day_open"),
    )
    op.create_table(
        "shop_capacity_rules",
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=True),
        sa.Column("starts_at", sa.Time(), nullable=False),
        sa.Column("ends_at", sa.Time(), nullable=False),
        sa.Column("max_orders", sa.Integer(), nullable=False),
        sa.CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_shop_capacity_rules_weekday"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_shop_capacity_rules_window"),
        sa.CheckConstraint("max_orders >= 0", name="ck_shop_capacity_rules_max_orders"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "pickup_slots",
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("slot_date", sa.Date(), nullable=False),
        sa.Column("starts_at", sa.Time(), nullable=False),
        sa.Column("ends_at", sa.Time(), nullable=False),
        sa.Column("capacity_override", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("capacity_override IS NULL OR capacity_override >= 0",
                           name="ck_pickup_slots_capacity_override"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_pickup_slots_window"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shop_id", "slot_date", "starts_at", name="uq_pickup_slots_shop_date_start"),
    )

    # ── orders ──
    op.add_column("orders", sa.Column("pickup_slot_id", UUID, nullable=True))
    op.create_foreign_key(None, "orders", "pickup_slots", ["pickup_slot_id"], ["id"])
    for column, type_ in ORDER_COLUMNS:
        op.add_column("orders", sa.Column(column, type_, nullable=True))
    op.create_check_constraint("ck_orders_accept_mode", "orders",
                               "accept_mode IS NULL OR accept_mode IN ('auto', 'manual')")

    # ── dedup tables ──
    op.create_table(
        "payment_events",
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("order_id", UUID, nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_table(
        "payment_refunds",
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", UUID, nullable=False),
        sa.Column("razorpay_payment_id", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("razorpay_refund_id", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_payment_refunds_amount_pos"),
        sa.CheckConstraint(f"reason IN ({REFUND_REASONS_SQL})", name="ck_payment_refunds_reason"),
        sa.CheckConstraint("status IN ('pending', 'processed', 'failed')", name="ck_payment_refunds_status"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("razorpay_payment_id", name="uq_payment_refunds_payment_id"),
    )
    op.create_table(
        "processed_whatsapp_messages",
        sa.Column("message_id", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("message_id"),
    )

    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns)
    for name, table, columns, where in NEW_UNIQUE_INDEXES:
        op.create_index(name, table, columns, unique=True, postgresql_where=sa.text(where))

    # Every existing shop keeps the old grid's hours: 09:00-17:00, all week
    op.execute(
        "INSERT INTO shop_opening_hours (shop_id, weekday, opens_at, closes_at) "
        "SELECT shops.id, d.weekday, TIME '09:00', TIME '17:00' "
        "FROM shops CROSS JOIN generate_series(0, 6) AS d(weekday)"
    )


def downgrade() -> None:
    for name, table, _columns, _where in reversed(NEW_UNIQUE_INDEXES):
        op.drop_index(name, table_name=table)
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)

    op.drop_table("processed_whatsapp_messages")
    op.drop_table("payment_refunds")
    op.drop_table("payment_events")

    op.drop_constraint("ck_orders_accept_mode", "orders", type_="check")
    for column, _type in reversed(ORDER_COLUMNS):
        op.drop_column("orders", column)
    op.drop_column("orders", "pickup_slot_id")  # drops its foreign key too

    op.drop_table("pickup_slots")
    op.drop_table("shop_capacity_rules")
    op.drop_table("shop_opening_hours")

    for column, _default, check_name, _condition in reversed(SHOP_COLUMNS):
        op.drop_constraint(check_name, "shops", type_="check")
        op.drop_column("shops", column)
    op.drop_column("shops", "auto_accept_enabled")

    op.drop_table("shop_order_counters")
