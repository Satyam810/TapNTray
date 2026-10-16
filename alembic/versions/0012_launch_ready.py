"""Launch: shop trial end date, Route split on orders, WhatsApp 24-hour window, commission 0

- shops.trial_ends_on: last day of the shop's free trial (admin-editable, nullable).
- orders.vendor_transfer_paise / commission_paise: the split worked out when the payment link was
  made (item total = vendor + commission; the fee stays with the platform). Stored even with
  Route off, so reports and refunds use the same numbers.
- orders.route_account_id: the linked account a Route transfer went to; set means the refund
  must reverse the transfer (reverse_all).
- whatsapp_contacts: when each phone last wrote to the bot. Inside 24 hours we may send free
  text; outside it only an approved template (docs/whatsapp-templates.md).
- Every shop's commission is set to 0 for the trial (docs/runbooks/launch.md).

Revision ID: 0012_launch_ready
Revises: 0011_vendor_leads
Create Date: 2026-10-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012_launch_ready"
down_revision: Union[str, Sequence[str], None] = "0011_vendor_leads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("shops", sa.Column("trial_ends_on", sa.Date(), nullable=True))
    op.add_column("orders", sa.Column("vendor_transfer_paise", sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("commission_paise", sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("route_account_id", sa.String(32), nullable=True))
    op.create_check_constraint("ck_orders_vendor_transfer_paise_nonneg", "orders",
                               "vendor_transfer_paise IS NULL OR vendor_transfer_paise >= 0")
    op.create_check_constraint("ck_orders_commission_paise_nonneg", "orders",
                               "commission_paise IS NULL OR commission_paise >= 0")
    op.create_table(
        "whatsapp_contacts",
        sa.Column("phone_number", sa.String(20), nullable=False),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("phone_number", name="pk_whatsapp_contacts"),
    )
    op.execute("UPDATE shops SET commission_percent = 0")


def downgrade() -> None:
    # The commission values from before the trial are not restored (they were not kept)
    op.drop_table("whatsapp_contacts")
    op.drop_constraint("ck_orders_commission_paise_nonneg", "orders", type_="check")
    op.drop_constraint("ck_orders_vendor_transfer_paise_nonneg", "orders", type_="check")
    op.drop_column("orders", "route_account_id")
    op.drop_column("orders", "commission_paise")
    op.drop_column("orders", "vendor_transfer_paise")
    op.drop_column("shops", "trial_ends_on")
