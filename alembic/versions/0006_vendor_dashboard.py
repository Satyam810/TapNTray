"""vendor dashboard: out of stock today, pickup instructions, menu change history

docs/plans/vendor-dashboard-api.md, section 5. Only adds things.

- menu_items.out_of_stock_until / out_of_stock_manual: an item is off until a time the vendor
  chose (sold again from then, without any job), or until the vendor turns it on (app/menu/stock.py).
- shops.pickup_instructions: one line the vendor sets, at most 60 characters, sent under "Paid ✓".
- menu_change_log: who changed which menu field, when, old and new value.

Revision ID: 0006_vendor_dashboard
Revises: 0005_pickup_slots_v2
Create Date: 2026-10-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006_vendor_dashboard"
down_revision: Union[str, Sequence[str], None] = "0005_pickup_slots_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)

# Read by tests/test_models_match_migrated_schema.py. (name, table, columns)
NEW_INDEXES = (
    ("ix_menu_change_log_shop_created", "menu_change_log", ["shop_id", "created_at"]),
)


def upgrade() -> None:
    op.add_column("menu_items", sa.Column("out_of_stock_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("menu_items", sa.Column("out_of_stock_manual", sa.Boolean(), server_default=sa.text("false"),
                                          nullable=False))
    op.add_column("shops", sa.Column("pickup_instructions", sa.String(60), nullable=True))

    op.create_table(
        "menu_change_log",
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("shop_id", UUID, nullable=False),
        sa.Column("menu_item_id", UUID, nullable=True),
        sa.Column("category_id", UUID, nullable=True),
        sa.Column("staff_id", UUID, nullable=True),
        sa.Column("subject", sa.String(100), nullable=False),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["menu_item_id"], ["menu_items.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["staff_id"], ["staff.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_table("menu_change_log")
    op.drop_column("shops", "pickup_instructions")
    op.drop_column("menu_items", "out_of_stock_manual")
    op.drop_column("menu_items", "out_of_stock_until")
