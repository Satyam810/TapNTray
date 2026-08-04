"""add_scheduled_orders_fields

Revision ID: f9a8d7e6c5b4
Revises: 401ae43eb812
Create Date: 2026-08-04 20:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f9a8d7e6c5b4'
down_revision: Union[str, Sequence[str], None] = '401ae43eb812'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add new columns to orders
    op.add_column('orders', sa.Column('scheduled_date', sa.DateTime(timezone=True), nullable=True))
    op.add_column('orders', sa.Column('scheduled_slot_start', sa.String(length=10), nullable=True))
    op.add_column('orders', sa.Column('scheduled_slot_end', sa.String(length=10), nullable=True))
    op.add_column('orders', sa.Column('reminder_sent', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('orders', sa.Column('refund_amount', sa.Numeric(precision=10, scale=2), nullable=True))

    op.create_index(op.f('ix_orders_scheduled_date'), 'orders', ['scheduled_date'], unique=False)
    op.create_index(op.f('ix_orders_scheduled_slot_start'), 'orders', ['scheduled_slot_start'], unique=False)

    # 2. Add new ENUM values to order_status
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        # PostgreSQL 12+ supports ALTER TYPE ADD VALUE inside a transaction block
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled_awaiting_payment'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'abandoned'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'cancelled'")


def downgrade() -> None:
    # Drop columns
    op.drop_index(op.f('ix_orders_scheduled_slot_start'), table_name='orders')
    op.drop_index(op.f('ix_orders_scheduled_date'), table_name='orders')
    op.drop_column('orders', 'refund_amount')
    op.drop_column('orders', 'reminder_sent')
    op.drop_column('orders', 'scheduled_slot_end')
    op.drop_column('orders', 'scheduled_slot_start')
    op.drop_column('orders', 'scheduled_date')

    # Note: Downgrading PostgreSQL ENUMs is non-trivial and often avoided.
    # We will not remove the enum values in the downgrade to prevent breaking existing data.
