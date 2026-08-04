"""add_scheduled_orders_fields

Revision ID: f9a8d7e6c5b4
Revises: e8f9021a4d92
Create Date: 2026-08-04 20:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f9a8d7e6c5b4'
down_revision: Union[str, Sequence[str], None] = 'e8f9021a4d92'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Use raw SQL with IF NOT EXISTS so this migration is idempotent.
    # The columns may already exist if a previous partial deployment added them
    # before Alembic could record the migration as complete.
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_date TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_start VARCHAR(10)")
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_end VARCHAR(10)")
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS reminder_sent BOOLEAN NOT NULL DEFAULT false")
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS refund_amount NUMERIC(10,2)")

    # Indexes: CREATE INDEX IF NOT EXISTS is safe to run even if they already exist
    op.execute("CREATE INDEX IF NOT EXISTS ix_orders_scheduled_date ON orders (scheduled_date)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_orders_scheduled_slot_start ON orders (scheduled_slot_start)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_orders_scheduled_slot_start")
    op.execute("DROP INDEX IF EXISTS ix_orders_scheduled_date")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS refund_amount")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS reminder_sent")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS scheduled_slot_end")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS scheduled_slot_start")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS scheduled_date")
