"""orders.payment_link_url: the Razorpay short URL, so the bot can repeat it

The main menu's status line for an unpaid order repeats the pay link ("Order #12 · Pay ₹120
within 2 min: {link}"). Until now only the link id was stored. Only adds a nullable column.

Revision ID: 0008_payment_link_url
Revises: 0007_search_trgm
Create Date: 2026-10-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008_payment_link_url"
down_revision: Union[str, Sequence[str], None] = "0007_search_trgm"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("payment_link_url", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "payment_link_url")
