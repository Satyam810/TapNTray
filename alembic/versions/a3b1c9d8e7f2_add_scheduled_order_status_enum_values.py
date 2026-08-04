"""add_scheduled_order_status_enum_values

Revision ID: a3b1c9d8e7f2
Revises: f9a8d7e6c5b4
Create Date: 2026-08-04 21:43:00.000000

Adds new values to the order_status PostgreSQL ENUM.
Must run OUTSIDE a transaction (uses autocommit_block) because PostgreSQL
does not allow ALTER TYPE ... ADD VALUE inside a transaction block.

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a3b1c9d8e7f2'
down_revision: Union[str, Sequence[str], None] = 'f9a8d7e6c5b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # PostgreSQL does NOT allow ALTER TYPE ... ADD VALUE inside a transaction block.
    # autocommit_block() commits the current transaction, runs DDL in autocommit mode,
    # then starts a new transaction. This is the ONLY correct approach.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled_awaiting_payment'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'abandoned'")
        op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'cancelled'")


def downgrade() -> None:
    # PostgreSQL ENUM values cannot be removed without recreating the type.
    # Skipping downgrade for safety.
    pass
