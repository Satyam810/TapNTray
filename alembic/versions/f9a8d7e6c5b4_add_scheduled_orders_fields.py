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
down_revision: Union[str, Sequence[str], None] = 'e8f9021a4d92'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add new columns to orders.
    # Enum values are added in the next migration (a3b1c9d8e7f2) using autocommit_block.
    op.add_column('orders', sa.Column('scheduled_date', sa.DateTime(timezone=True), nullable=True))
    op.add_column('orders', sa.Column('scheduled_slot_start', sa.String(length=10), nullable=True))
    op.add_column('orders', sa.Column('scheduled_slot_end', sa.String(length=10), nullable=True))
    op.add_column('orders', sa.Column('reminder_sent', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('orders', sa.Column('refund_amount', sa.Numeric(precision=10, scale=2), nullable=True))

    op.create_index(op.f('ix_orders_scheduled_date'), 'orders', ['scheduled_date'], unique=False)
    op.create_index(op.f('ix_orders_scheduled_slot_start'), 'orders', ['scheduled_slot_start'], unique=False)


def downgrade() -> None:
    # Drop columns
    op.drop_index(op.f('ix_orders_scheduled_slot_start'), table_name='orders')
    op.drop_index(op.f('ix_orders_scheduled_date'), table_name='orders')
    op.drop_column('orders', 'refund_amount')
    op.drop_column('orders', 'reminder_sent')
    op.drop_column('orders', 'scheduled_slot_end')
    op.drop_column('orders', 'scheduled_slot_start')
    op.drop_column('orders', 'scheduled_date')
    # Note: PostgreSQL ENUM values cannot be removed easily. Skipping downgrade for enum values.
