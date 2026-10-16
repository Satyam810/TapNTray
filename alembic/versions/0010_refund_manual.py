"""payment_refunds.status 'manual': a failed refund the admin paid back outside Razorpay

docs/plans/admin-panel.md, "Failed refunds". Only widens one CHECK constraint.

Revision ID: 0010_refund_manual
Revises: 0009_admin_panel
Create Date: 2026-10-17
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010_refund_manual"
down_revision: Union[str, Sequence[str], None] = "0009_admin_panel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_payment_refunds_status", "payment_refunds", type_="check")
    op.create_check_constraint("ck_payment_refunds_status", "payment_refunds",
                               "status IN ('pending', 'processed', 'failed', 'manual')")


def downgrade() -> None:
    # A manual refund was really paid back; 'processed' is the nearest older status
    op.execute("UPDATE payment_refunds SET status = 'processed' WHERE status = 'manual'")
    op.drop_constraint("ck_payment_refunds_status", "payment_refunds", type_="check")
    op.create_check_constraint("ck_payment_refunds_status", "payment_refunds",
                               "status IN ('pending', 'processed', 'failed')")
