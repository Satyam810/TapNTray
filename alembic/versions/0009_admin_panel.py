"""admin panel: area order, shop status and commission, audit who/what/old -> new, platform switches

docs/plans/admin-panel.md, "Migration". Adds columns and one table; the only data change is the
backfill of shops.status from shops.is_active (inactive shops become "hidden").

- areas.display_order / sub_areas.display_order: the admin sets the order the bot lists them in.
- shops.status: onboarded (everyone), demo (only DEMO_TEST_PHONES), hidden (nobody). is_active stays
  and is kept equal to status != 'hidden', so every existing filter keeps working.
- shops.commission_percent: platform commission for Razorpay Route (Task 7b), 0-30, null = default.
- audit_log.admin_id / entity_type / entity_id / shop_id / old_value / new_value: who changed what.
- platform_settings: campus-wide switches such as ordering_paused.

Revision ID: 0009_admin_panel
Revises: 0008_payment_link_url
Create Date: 2026-10-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0009_admin_panel"
down_revision: Union[str, Sequence[str], None] = "0008_payment_link_url"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)

# Read by tests/test_models_match_migrated_schema.py. (name, table, columns)
NEW_INDEXES = (
    ("ix_audit_log_admin_id", "audit_log", ["admin_id"]),
    ("ix_audit_log_entity_created", "audit_log", ["entity_type", "created_at"]),
    ("ix_audit_log_shop_id", "audit_log", ["shop_id"]),
)


def upgrade() -> None:
    op.add_column("areas", sa.Column("display_order", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("sub_areas", sa.Column("display_order", sa.Integer(), server_default=sa.text("0"), nullable=False))

    op.add_column("shops", sa.Column("status", sa.String(12), server_default=sa.text("'onboarded'"), nullable=False))
    op.execute("UPDATE shops SET status = 'hidden' WHERE is_active = false")
    op.create_check_constraint("ck_shops_status", "shops", "status IN ('onboarded', 'demo', 'hidden')")
    op.add_column("shops", sa.Column("commission_percent", sa.Numeric(5, 2), nullable=True))
    op.create_check_constraint("ck_shops_commission_percent", "shops",
                               "commission_percent IS NULL OR (commission_percent >= 0 AND commission_percent <= 30)")

    op.add_column("audit_log", sa.Column("admin_id", UUID, nullable=True))
    op.add_column("audit_log", sa.Column("entity_type", sa.String(30), nullable=True))
    op.add_column("audit_log", sa.Column("entity_id", sa.String(64), nullable=True))
    op.add_column("audit_log", sa.Column("shop_id", UUID, nullable=True))
    op.add_column("audit_log", sa.Column("old_value", sa.Text(), nullable=True))
    op.add_column("audit_log", sa.Column("new_value", sa.Text(), nullable=True))
    op.create_foreign_key("audit_log_admin_id_fkey", "audit_log", "admin_users", ["admin_id"], ["id"],
                          ondelete="SET NULL")
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns)

    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(40), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_constraint("audit_log_admin_id_fkey", "audit_log", type_="foreignkey")
    for column in ("new_value", "old_value", "shop_id", "entity_id", "entity_type", "admin_id"):
        op.drop_column("audit_log", column)
    op.drop_constraint("ck_shops_commission_percent", "shops", type_="check")
    op.drop_column("shops", "commission_percent")
    op.drop_constraint("ck_shops_status", "shops", type_="check")
    op.drop_column("shops", "status")
    op.drop_column("sub_areas", "display_order")
    op.drop_column("areas", "display_order")
