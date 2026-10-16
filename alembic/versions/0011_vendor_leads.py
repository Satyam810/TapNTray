"""vendor_leads: shops that asked to join from the website's vendor form

Only adds a table. Admin panel: Leads (new / contacted / onboarded).

Revision ID: 0011_vendor_leads
Revises: 0010_refund_manual
Create Date: 2026-10-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0011_vendor_leads"
down_revision: Union[str, Sequence[str], None] = "0010_refund_manual"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Read by tests/test_models_match_migrated_schema.py. (name, table, columns)
NEW_INDEXES = (
    ("ix_vendor_leads_status_created", "vendor_leads", ["status", "created_at"]),
)


def upgrade() -> None:
    op.create_table(
        "vendor_leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("shop_name", sa.String(100), nullable=False),
        sa.Column("phone", sa.String(15), nullable=False),
        sa.Column("area", sa.String(80), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(12), server_default=sa.text("'new'"), nullable=False),
        sa.Column("admin_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('new', 'contacted', 'onboarded')", name="ck_vendor_leads_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_table("vendor_leads")
