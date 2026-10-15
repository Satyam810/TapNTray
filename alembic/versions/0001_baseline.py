"""baseline: production schema as it exists today

Reproduces, from an empty database, the schema captured from the Neon dev branch
(a copy of production) on 2026-10-15 in data/dev_schema_snapshot.txt, including
its leftovers (food_courts, the unused order_status enum type,
orders.is_advance_scheduled) and its constraint and index names.

Existing databases never run this upgrade: they are stamped to this revision once
(`alembic stamp --purge 0001_baseline`) and then continue with 0002_reconcile.
See docs/runbooks/db-migration-production.md.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-10-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORDER_STATUS_LABELS = (
    "pending_vendor", "rejected", "vendor_expired", "awaiting_payment", "payment_expired",
    "confirmed", "preparing", "ready", "picked_up", "abandoned", "scheduled",
    "scheduled_awaiting_payment", "cancelled",
)

UUID = postgresql.UUID(as_uuid=True)
TSTZ = sa.DateTime(timezone=True)


def _id():
    return sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at():
    return sa.Column("created_at", TSTZ, server_default=sa.text("now()"), nullable=False)


def upgrade() -> None:
    """Upgrade schema."""
    # Leftover enum type: no column uses it (orders.status is VARCHAR). Dropped in 0002.
    labels = ", ".join(f"'{label}'" for label in ORDER_STATUS_LABELS)
    op.execute(f"CREATE TYPE order_status AS ENUM ({labels})")

    op.create_table(
        "admin_users",
        _id(),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=False),
        sa.Column("master_pin_hash", sa.String(), nullable=False),
        sa.Column("role", sa.String(), server_default=sa.text("'super_admin'"), nullable=False),
        _created_at(),
        sa.Column("totp_secret", sa.String(), nullable=True),
        sa.Column("recovery_codes_hash", sa.String(), nullable=True),
        sa.Column("admin_phone", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="admin_users_pkey"),
        sa.UniqueConstraint("username", name="admin_users_username_key"),
    )
    op.create_index("ix_admin_users_username", "admin_users", ["username"])

    op.create_table(
        "areas",
        _id(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="areas_pkey"),
        sa.UniqueConstraint("name", name="areas_name_key"),
    )
    op.create_index("ix_areas_is_active", "areas", ["is_active"])

    # Leftover table: 0 rows, nothing references it. Dropped in 0002.
    op.create_table(
        "food_courts",
        _id(),
        sa.Column("name", sa.String(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="food_courts_pkey"),
    )

    op.create_table(
        "sub_areas",
        _id(),
        sa.Column("area_id", UUID, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(["area_id"], ["areas.id"], name="sub_areas_area_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="sub_areas_pkey"),
    )
    op.create_index("ix_sub_areas_area_id", "sub_areas", ["area_id"])
    op.create_index("ix_sub_areas_is_active", "sub_areas", ["is_active"])

    op.create_table(
        "shops",
        _id(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("razorpay_account_id", sa.String(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.Column("is_accepting_orders", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sub_area_id", UUID, nullable=True),
        sa.ForeignKeyConstraint(["sub_area_id"], ["sub_areas.id"], name="fk_shops_sub_area_id"),
        sa.PrimaryKeyConstraint("id", name="shops_pkey"),
    )
    op.create_index("ix_shops_is_active", "shops", ["is_active"])
    op.create_index("ix_shops_sub_area_id", "shops", ["sub_area_id"])

    op.create_table(
        "categories",
        _id(),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("display_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="categories_shop_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="categories_pkey"),
    )
    op.create_index("ix_categories_is_active", "categories", ["is_active"])
    op.create_index("ix_categories_shop_id", "categories", ["shop_id"])

    op.create_table(
        "menu_items",
        _id(),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("current_price", sa.Numeric(10, 2), nullable=False),
        sa.Column("stock_qty", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("prep_time_minutes", sa.Integer(), nullable=True),
        _created_at(),
        sa.Column("updated_at", TSTZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("category_id", UUID, nullable=True),
        sa.Column("variant", sa.String(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("default_slot_capacity", sa.Integer(), nullable=True),
        sa.Column("refund_eligible_after_prep", sa.Boolean(), server_default=sa.text("true"), nullable=True),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="menu_items_shop_id_fkey", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], name="fk_menu_items_category_id"),
        sa.PrimaryKeyConstraint("id", name="menu_items_pkey"),
    )
    op.create_index("ix_menu_items_category_id", "menu_items", ["category_id"])
    op.create_index("ix_menu_items_is_active", "menu_items", ["is_active"])
    op.create_index("ix_menu_items_shop_id", "menu_items", ["shop_id"])

    op.create_table(
        "staff",
        _id(),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="staff_shop_id_fkey", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="staff_pkey"),
        sa.UniqueConstraint("username", name="staff_username_key"),
    )
    op.create_index("ix_staff_shop_id", "staff", ["shop_id"])

    op.create_table(
        "orders",
        _id(),
        sa.Column("student_reg_no", sa.String(), nullable=False),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("status", sa.String(50), server_default=sa.text("'pending_vendor'"), nullable=False),
        sa.Column("pickup_code", sa.String(), nullable=True),
        sa.Column("pickup_time", TSTZ, nullable=True),
        _created_at(),
        sa.Column("updated_at", TSTZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("phone_number", sa.String(), nullable=True),
        sa.Column("razorpay_payment_link_id", sa.String(), nullable=True),
        sa.Column("checkout_amount", sa.Numeric(10, 2), nullable=True),
        sa.Column("order_number", sa.Integer(), nullable=True),
        sa.Column("pickup_token", sa.String(255), nullable=True),
        sa.Column("scheduled_date", TSTZ, nullable=True),
        sa.Column("scheduled_slot_start", sa.String(10), nullable=True),
        sa.Column("scheduled_slot_end", sa.String(10), nullable=True),
        sa.Column("is_advance_scheduled", sa.Boolean(), server_default=sa.text("false"), nullable=True),
        sa.Column("reminder_sent", sa.Boolean(), server_default=sa.text("false"), nullable=True),
        sa.Column("refund_amount", sa.Numeric(10, 2), nullable=True),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="orders_shop_id_fkey", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="orders_pkey"),
    )
    op.create_index("ix_orders_pickup_token", "orders", ["pickup_token"])
    op.create_index("ix_orders_scheduled_date", "orders", ["scheduled_date"])
    op.create_index("ix_orders_scheduled_slot_start", "orders", ["scheduled_slot_start"])
    op.create_index("ix_orders_shop_id", "orders", ["shop_id"])
    op.create_index("ix_orders_status", "orders", ["status"])
    op.create_index("ix_orders_student_reg_no", "orders", ["student_reg_no"])

    op.create_table(
        "order_items",
        _id(),
        sa.Column("order_id", UUID, nullable=False),
        sa.Column("menu_item_id", UUID, nullable=False),
        sa.Column("qty", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("price_at_order_time", sa.Numeric(10, 2), nullable=False),
        sa.Column("variant_name", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="order_items_order_id_fkey", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["menu_item_id"], ["menu_items.id"], name="order_items_menu_item_id_fkey",
                                ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="order_items_pkey"),
    )
    op.create_index("ix_order_items_menu_item_id", "order_items", ["menu_item_id"])
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])

    op.create_table(
        "audit_log",
        _id(),
        sa.Column("order_id", UUID, nullable=True),
        sa.Column("staff_id", UUID, nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="audit_log_order_id_fkey", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["staff_id"], ["staff.id"], name="audit_log_staff_id_fkey", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="audit_log_pkey"),
    )
    op.create_index("ix_audit_log_order_id", "audit_log", ["order_id"])
    op.create_index("ix_audit_log_staff_id", "audit_log", ["staff_id"])

    op.create_table(
        "conversation_state",
        sa.Column("phone_number", sa.String(), nullable=False),
        sa.Column("current_step", sa.String(), nullable=False),
        sa.Column("selected_shop_id", UUID, nullable=True),
        sa.Column("cart_json", sa.JSON(), nullable=True),
        sa.Column("updated_at", TSTZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("selected_area_id", UUID, nullable=True),
        sa.Column("selected_sub_area_id", UUID, nullable=True),
        sa.Column("selected_category_id", UUID, nullable=True),
        sa.ForeignKeyConstraint(["selected_shop_id"], ["shops.id"], name="conversation_state_selected_shop_id_fkey",
                                ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["selected_area_id"], ["areas.id"], name="fk_conv_state_area_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["selected_sub_area_id"], ["sub_areas.id"], name="fk_conv_state_sub_area_id",
                                ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["selected_category_id"], ["categories.id"], name="fk_conv_state_category_id",
                                ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("phone_number", name="conversation_state_pkey"),
    )

    op.create_table(
        "item_slot_overrides",
        _id(),
        sa.Column("menu_item_id", UUID, nullable=False),
        sa.Column("slot_start_time", sa.String(10), nullable=False),
        sa.Column("override_capacity", sa.Integer(), nullable=False),
        _created_at(),
        sa.Column("updated_at", TSTZ, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["menu_item_id"], ["menu_items.id"], name="item_slot_overrides_menu_item_id_fkey",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="item_slot_overrides_pkey"),
        sa.UniqueConstraint("menu_item_id", "slot_start_time", name="uq_item_slot_override"),
    )
    op.create_index("ix_item_slot_overrides_menu_item_id", "item_slot_overrides", ["menu_item_id"])
    op.create_index("ix_item_slot_overrides_slot_start_time", "item_slot_overrides", ["slot_start_time"])

    op.create_table(
        "rate_limit_attempts",
        _id(),
        sa.Column("identifier", sa.String(), nullable=False),
        sa.Column("endpoint", sa.String(), nullable=False),
        sa.Column("action_name", sa.String(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="rate_limit_attempts_pkey"),
    )
    op.create_index("ix_rate_limit_attempts_created_at", "rate_limit_attempts", ["created_at"])
    op.create_index("ix_rate_limit_attempts_endpoint", "rate_limit_attempts", ["endpoint"])
    op.create_index("ix_rate_limit_attempts_identifier", "rate_limit_attempts", ["identifier"])


def downgrade() -> None:
    """Downgrade schema."""
    for table in (
        "rate_limit_attempts", "item_slot_overrides", "conversation_state", "audit_log", "order_items",
        "orders", "staff", "menu_items", "categories", "shops", "sub_areas", "food_courts", "areas",
        "admin_users",
    ):
        op.drop_table(table)
    op.execute("DROP TYPE order_status")
