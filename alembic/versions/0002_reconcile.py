"""reconcile: bring the baseline schema to the models, add integrity constraints

Runs on both a fresh database (after 0001_baseline) and existing databases that were
stamped at 0001_baseline, so both end up with exactly the models' schema.

A pre-flight check first compares the live schema and data with the captured baseline
and raises, changing nothing, if they differ.

Revision ID: 0002_reconcile
Revises: 0001_baseline
Create Date: 2026-10-15
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_reconcile"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORDER_STATUSES = (
    "pending_vendor", "rejected", "vendor_expired", "awaiting_payment", "payment_expired",
    "scheduled_awaiting_payment", "scheduled", "confirmed", "preparing", "ready",
    "picked_up", "abandoned", "cancelled",
)
# Label order of the leftover enum type, needed to recreate it exactly on downgrade
ORDER_STATUS_ENUM_LABELS = (
    "pending_vendor", "rejected", "vendor_expired", "awaiting_payment", "payment_expired",
    "confirmed", "preparing", "ready", "picked_up", "abandoned", "scheduled",
    "scheduled_awaiting_payment", "cancelled",
)
STATUS_LIST_SQL = ", ".join(f"'{s}'" for s in ORDER_STATUSES)

# (table, column) -> (udt_name, is_nullable), captured from the dev branch (copy of production)
# in data/dev_schema_snapshot.txt. This is exactly what 0001_baseline creates.
EXPECTED_BASELINE_COLUMNS = {
    ("admin_users", "admin_phone"): ("varchar", True),
    ("admin_users", "created_at"): ("timestamptz", False),
    ("admin_users", "id"): ("uuid", False),
    ("admin_users", "master_pin_hash"): ("varchar", False),
    ("admin_users", "password_hash"): ("varchar", False),
    ("admin_users", "recovery_codes_hash"): ("varchar", True),
    ("admin_users", "role"): ("varchar", False),
    ("admin_users", "totp_secret"): ("varchar", True),
    ("admin_users", "username"): ("varchar", False),
    ("areas", "created_at"): ("timestamptz", False),
    ("areas", "id"): ("uuid", False),
    ("areas", "is_active"): ("bool", False),
    ("areas", "name"): ("varchar", False),
    ("audit_log", "action"): ("varchar", False),
    ("audit_log", "created_at"): ("timestamptz", False),
    ("audit_log", "id"): ("uuid", False),
    ("audit_log", "order_id"): ("uuid", True),
    ("audit_log", "staff_id"): ("uuid", True),
    ("categories", "created_at"): ("timestamptz", False),
    ("categories", "display_order"): ("int4", False),
    ("categories", "id"): ("uuid", False),
    ("categories", "is_active"): ("bool", False),
    ("categories", "name"): ("varchar", False),
    ("categories", "shop_id"): ("uuid", False),
    ("conversation_state", "cart_json"): ("json", True),
    ("conversation_state", "current_step"): ("varchar", False),
    ("conversation_state", "phone_number"): ("varchar", False),
    ("conversation_state", "selected_area_id"): ("uuid", True),
    ("conversation_state", "selected_category_id"): ("uuid", True),
    ("conversation_state", "selected_shop_id"): ("uuid", True),
    ("conversation_state", "selected_sub_area_id"): ("uuid", True),
    ("conversation_state", "updated_at"): ("timestamptz", False),
    ("food_courts", "created_at"): ("timestamptz", False),
    ("food_courts", "id"): ("uuid", False),
    ("food_courts", "name"): ("varchar", False),
    ("item_slot_overrides", "created_at"): ("timestamptz", False),
    ("item_slot_overrides", "id"): ("uuid", False),
    ("item_slot_overrides", "menu_item_id"): ("uuid", False),
    ("item_slot_overrides", "override_capacity"): ("int4", False),
    ("item_slot_overrides", "slot_start_time"): ("varchar", False),
    ("item_slot_overrides", "updated_at"): ("timestamptz", False),
    ("menu_items", "category_id"): ("uuid", True),
    ("menu_items", "created_at"): ("timestamptz", False),
    ("menu_items", "current_price"): ("numeric", False),
    ("menu_items", "default_slot_capacity"): ("int4", True),
    ("menu_items", "id"): ("uuid", False),
    ("menu_items", "is_active"): ("bool", False),
    ("menu_items", "name"): ("varchar", False),
    ("menu_items", "notes"): ("text", True),
    ("menu_items", "prep_time_minutes"): ("int4", True),
    ("menu_items", "refund_eligible_after_prep"): ("bool", True),
    ("menu_items", "shop_id"): ("uuid", False),
    ("menu_items", "stock_qty"): ("int4", True),
    ("menu_items", "updated_at"): ("timestamptz", False),
    ("menu_items", "variant"): ("varchar", True),
    ("order_items", "id"): ("uuid", False),
    ("order_items", "menu_item_id"): ("uuid", False),
    ("order_items", "order_id"): ("uuid", False),
    ("order_items", "price_at_order_time"): ("numeric", False),
    ("order_items", "qty"): ("int4", False),
    ("order_items", "variant_name"): ("varchar", True),
    ("orders", "checkout_amount"): ("numeric", True),
    ("orders", "created_at"): ("timestamptz", False),
    ("orders", "id"): ("uuid", False),
    ("orders", "is_advance_scheduled"): ("bool", True),
    ("orders", "order_number"): ("int4", True),
    ("orders", "phone_number"): ("varchar", True),
    ("orders", "pickup_code"): ("varchar", True),
    ("orders", "pickup_time"): ("timestamptz", True),
    ("orders", "pickup_token"): ("varchar", True),
    ("orders", "razorpay_payment_link_id"): ("varchar", True),
    ("orders", "refund_amount"): ("numeric", True),
    ("orders", "reminder_sent"): ("bool", True),
    ("orders", "scheduled_date"): ("timestamptz", True),
    ("orders", "scheduled_slot_end"): ("varchar", True),
    ("orders", "scheduled_slot_start"): ("varchar", True),
    ("orders", "shop_id"): ("uuid", False),
    ("orders", "status"): ("varchar", False),
    ("orders", "student_reg_no"): ("varchar", False),
    ("orders", "updated_at"): ("timestamptz", False),
    ("rate_limit_attempts", "action_name"): ("varchar", False),
    ("rate_limit_attempts", "created_at"): ("timestamptz", False),
    ("rate_limit_attempts", "endpoint"): ("varchar", False),
    ("rate_limit_attempts", "id"): ("uuid", False),
    ("rate_limit_attempts", "identifier"): ("varchar", False),
    ("shops", "created_at"): ("timestamptz", False),
    ("shops", "id"): ("uuid", False),
    ("shops", "is_accepting_orders"): ("bool", False),
    ("shops", "is_active"): ("bool", False),
    ("shops", "name"): ("varchar", False),
    ("shops", "razorpay_account_id"): ("varchar", True),
    ("shops", "sub_area_id"): ("uuid", True),
    ("staff", "created_at"): ("timestamptz", False),
    ("staff", "id"): ("uuid", False),
    ("staff", "password_hash"): ("varchar", False),
    ("staff", "shop_id"): ("uuid", False),
    ("staff", "username"): ("varchar", False),
    ("sub_areas", "area_id"): ("uuid", False),
    ("sub_areas", "created_at"): ("timestamptz", False),
    ("sub_areas", "id"): ("uuid", False),
    ("sub_areas", "is_active"): ("bool", False),
    ("sub_areas", "name"): ("varchar", False),
}

# Foreign keys this migration drops and re-creates, with their current ON DELETE (pg confdeltype)
EXPECTED_CASCADE_FKS = ("orders_shop_id_fkey", "staff_shop_id_fkey", "audit_log_order_id_fkey", "menu_items_shop_id_fkey")
EXPECTED_INDEXES = ("ix_orders_pickup_token",)

# pg_catalog columns such as contype and confdeltype use Postgres's internal one-byte "char"
# type, which asyncpg decodes as bytes (b"c"). Always cast them to text, in the select list and
# in comparisons, so results and conditions behave the same whatever the driver.
# (tests/test_reconcile_preflight.py fails if a "char" column appears without ::text.)
FK_RULES_SQL = (
    "SELECT conname, confdeltype::text AS confdeltype FROM pg_constraint "
    "WHERE contype::text = 'f' AND connamespace = current_schema()::regnamespace"
)


def pg_char(value) -> str:
    """Normalises a Postgres "char" value to str, also if a driver hands it over as bytes."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("ascii")
    return str(value)


def foreign_key_problems(fks: dict) -> list:
    """fks: constraint name -> confdeltype ('c' = CASCADE, 'r' = RESTRICT, 'a' = NO ACTION, ...)."""
    problems = []
    for name in EXPECTED_CASCADE_FKS:
        if name not in fks:
            problems.append(f"missing foreign key {name}")
        elif pg_char(fks[name]) != "c":
            problems.append(f"foreign key {name} is not ON DELETE CASCADE (confdeltype={fks[name]!r})")
    return problems

# Data that would make a new constraint fail or a drop lose data. Each query must return 0.
DATA_CHECKS = {
    "orders with a status outside the model's list":
        f"SELECT count(*) FROM orders WHERE status NOT IN ({STATUS_LIST_SQL})",
    "menu_items with current_price < 0": "SELECT count(*) FROM menu_items WHERE current_price < 0",
    "menu_items with default_slot_capacity <= 0": "SELECT count(*) FROM menu_items WHERE default_slot_capacity <= 0",
    "order_items with qty <= 0": "SELECT count(*) FROM order_items WHERE qty <= 0",
    "order_items with price_at_order_time < 0": "SELECT count(*) FROM order_items WHERE price_at_order_time < 0",
    "orders with checkout_amount < 0": "SELECT count(*) FROM orders WHERE checkout_amount < 0",
    "orders with refund_amount < 0": "SELECT count(*) FROM orders WHERE refund_amount < 0",
    "orders with refund_amount > checkout_amount":
        "SELECT count(*) FROM orders WHERE refund_amount > checkout_amount",
    "item_slot_overrides with override_capacity <= 0":
        "SELECT count(*) FROM item_slot_overrides WHERE override_capacity <= 0",
    "categories duplicated by (shop_id, lower(name))":
        "SELECT count(*) FROM (SELECT 1 FROM categories GROUP BY shop_id, lower(name) HAVING count(*) > 1) d",
    "orders sharing a razorpay_payment_link_id":
        "SELECT count(*) FROM (SELECT 1 FROM orders WHERE razorpay_payment_link_id IS NOT NULL "
        "GROUP BY razorpay_payment_link_id HAVING count(*) > 1) d",
    "orders sharing a pickup_token":
        "SELECT count(*) FROM (SELECT 1 FROM orders WHERE pickup_token IS NOT NULL "
        "GROUP BY pickup_token HAVING count(*) > 1) d",
    "rows in food_courts (the table is dropped)": "SELECT count(*) FROM food_courts",
    "orders with is_advance_scheduled = true (the column is dropped)":
        "SELECT count(*) FROM orders WHERE is_advance_scheduled",
    "columns still using the order_status enum type (the type is dropped)":
        "SELECT count(*) FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE t.typname IN ('order_status', '_order_status') AND a.attnum > 0 AND NOT a.attisdropped",
}


def preflight() -> None:
    """Raises, before any change, if the live schema or data is not what this migration expects."""
    if context.is_offline_mode():
        op.execute("-- pre-flight check skipped in offline (--sql) mode")
        return

    bind = op.get_bind()
    problems = []

    live = {
        (row.table_name, row.column_name): (row.udt_name, row.is_nullable == "YES")
        for row in bind.execute(sa.text(
            "SELECT table_name, column_name, udt_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name <> 'alembic_version'"
        ))
    }
    for key in sorted(EXPECTED_BASELINE_COLUMNS.keys() - live.keys()):
        problems.append(f"missing column {key[0]}.{key[1]}")
    for key in sorted(live.keys() - EXPECTED_BASELINE_COLUMNS.keys()):
        problems.append(f"unexpected column {key[0]}.{key[1]}")
    for key in sorted(EXPECTED_BASELINE_COLUMNS.keys() & live.keys()):
        if live[key] != EXPECTED_BASELINE_COLUMNS[key]:
            problems.append(f"{key[0]}.{key[1]} is {live[key]}, expected {EXPECTED_BASELINE_COLUMNS[key]}")

    fks = {row.conname: row.confdeltype for row in bind.execute(sa.text(FK_RULES_SQL))}
    problems.extend(foreign_key_problems(fks))

    indexes = {row[0] for row in bind.execute(sa.text(
        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"))}
    for name in EXPECTED_INDEXES:
        if name not in indexes:
            problems.append(f"missing index {name}")

    if not bind.execute(sa.text("SELECT count(*) FROM pg_type WHERE typname = 'order_status'")).scalar():
        problems.append("missing enum type order_status")

    # Data checks need the baseline tables and columns, so only run them when the schema matched
    if not problems:
        for label, sql in DATA_CHECKS.items():
            count = bind.execute(sa.text(sql)).scalar()
            if count:
                problems.append(f"{count} {label}")

    if problems:
        raise RuntimeError(
            "0002_reconcile pre-flight check failed; nothing was changed:\n  - " + "\n  - ".join(problems)
        )


CHECKS = (
    ("orders", "ck_orders_status", f"status IN ({STATUS_LIST_SQL})"),
    ("orders", "ck_orders_checkout_amount_nonneg", "checkout_amount >= 0"),
    ("orders", "ck_orders_refund_amount_nonneg", "refund_amount >= 0"),
    ("orders", "ck_orders_refund_le_checkout", "refund_amount <= checkout_amount"),
    ("menu_items", "ck_menu_items_price_nonneg", "current_price >= 0"),
    ("menu_items", "ck_menu_items_slot_capacity_pos", "default_slot_capacity > 0"),
    ("order_items", "ck_order_items_qty_pos", "qty > 0"),
    ("order_items", "ck_order_items_price_nonneg", "price_at_order_time >= 0"),
    ("item_slot_overrides", "ck_item_slot_overrides_capacity_pos", "override_capacity > 0"),
)

# (constraint name, table, column, referred table): ON DELETE CASCADE -> RESTRICT
RESTRICT_FKS = (
    ("orders_shop_id_fkey", "orders", "shop_id", "shops"),
    ("staff_shop_id_fkey", "staff", "shop_id", "shops"),
    ("audit_log_order_id_fkey", "audit_log", "order_id", "orders"),
    ("menu_items_shop_id_fkey", "menu_items", "shop_id", "shops"),
)

NEW_INDEXES = (
    ("ix_orders_shop_status_created", "orders", ["shop_id", "status", "created_at"]),
    ("ix_orders_status_updated", "orders", ["status", "updated_at"]),
    ("ix_orders_phone_status_created", "orders", ["phone_number", "status", "created_at"]),
    ("ix_rate_limit_attempts_lookup", "rate_limit_attempts", ["identifier", "endpoint", "created_at"]),
    ("ix_audit_log_created_at", "audit_log", ["created_at"]),
)

# (name, table, columns or expressions, partial-index condition)
NEW_UNIQUE_INDEXES = (
    ("uq_categories_shop_lower_name", "categories", ["shop_id", "lower(name)"], None),
    ("uq_orders_pickup_token", "orders", ["pickup_token"], "pickup_token IS NOT NULL"),
    ("uq_orders_razorpay_payment_link_id", "orders", ["razorpay_payment_link_id"],
     "razorpay_payment_link_id IS NOT NULL"),
)

# (name, table, columns): baseline indexes replaced by the unique ones above
DROPPED_INDEXES = (
    ("ix_orders_pickup_token", "orders", ["pickup_token"]),
)


def _index_elements(columns):
    """Plain column names stay strings; expressions such as lower(name) become SQL text."""
    return [sa.text(c) if "(" in c else c for c in columns]


def upgrade() -> None:
    """Upgrade schema."""
    # Fail fast instead of queueing behind long-running transactions
    op.execute("SET LOCAL lock_timeout = '5s'")
    preflight()

    # 1. Leftovers that nothing uses (pre-flight confirmed they hold no data)
    op.drop_table("food_courts")
    op.execute("DROP TYPE order_status")
    op.drop_column("orders", "is_advance_scheduled")

    # 2. Nullability to match the models
    op.execute("UPDATE orders SET reminder_sent = false WHERE reminder_sent IS NULL")
    op.alter_column("orders", "reminder_sent", existing_type=sa.Boolean(),
                    existing_server_default=sa.text("false"), nullable=False)
    op.execute("UPDATE menu_items SET refund_eligible_after_prep = true WHERE refund_eligible_after_prep IS NULL")
    op.alter_column("menu_items", "refund_eligible_after_prep", existing_type=sa.Boolean(),
                    existing_server_default=sa.text("true"), nullable=False)

    # 3. CHECK constraints
    for table, name, condition in CHECKS:
        op.create_check_constraint(name, table, condition)

    # 4. Deleting a shop or an order must not silently delete orders, staff or history
    for name, table, column, referred in RESTRICT_FKS:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete="RESTRICT")

    # 5. Staff can be deactivated without being deleted
    op.add_column("staff", sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False))

    # 6. Unique and lookup indexes (tables are tiny: plain CREATE INDEX inside the transaction)
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns)
    for name, table, _columns in DROPPED_INDEXES:
        op.drop_index(name, table_name=table)
    for name, table, columns, where in NEW_UNIQUE_INDEXES:
        op.create_index(name, table, _index_elements(columns), unique=True,
                        postgresql_where=sa.text(where) if where else None)


def downgrade() -> None:
    """Downgrade schema back to exactly 0001_baseline. Rows are kept."""
    op.execute("SET LOCAL lock_timeout = '5s'")

    for name, table, _columns, _where in reversed(NEW_UNIQUE_INDEXES):
        op.drop_index(name, table_name=table)
    for name, table, columns in DROPPED_INDEXES:
        op.create_index(name, table, columns)
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)

    op.drop_column("staff", "is_active")

    for name, table, column, referred in reversed(RESTRICT_FKS):
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete="CASCADE")

    for table, name, _condition in reversed(CHECKS):
        op.drop_constraint(name, table, type_="check")

    op.alter_column("menu_items", "refund_eligible_after_prep", existing_type=sa.Boolean(),
                    existing_server_default=sa.text("true"), nullable=True)
    op.alter_column("orders", "reminder_sent", existing_type=sa.Boolean(),
                    existing_server_default=sa.text("false"), nullable=True)

    op.add_column("orders", sa.Column("is_advance_scheduled", sa.Boolean(), server_default=sa.text("false"),
                                      nullable=True))
    labels = ", ".join(f"'{label}'" for label in ORDER_STATUS_ENUM_LABELS)
    op.execute(f"CREATE TYPE order_status AS ENUM ({labels})")
    op.create_table(
        "food_courts",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="food_courts_pkey"),
    )
