"""pickup slots v2: per-shop daily order counters

First part of docs/plans/pickup-slots-v2.md (Task 1). Adds shop_order_counters, which hands out
per-shop order numbers atomically (INSERT ... ON CONFLICT DO UPDATE ... RETURNING) instead of
MAX(order_number) + 1, which gave two concurrent orders the same number. Only adds a table.

Later tasks of the plan extend this revision until it is first deployed.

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


def upgrade() -> None:
    op.create_table(
        "shop_order_counters",
        sa.Column("shop_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("last_number", sa.Integer(), nullable=False),
        sa.CheckConstraint("last_number > 0", name="ck_shop_order_counters_last_number_pos"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("shop_id", "day"),
    )


def downgrade() -> None:
    op.drop_table("shop_order_counters")
