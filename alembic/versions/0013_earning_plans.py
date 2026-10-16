"""Earning plans: shop plans, order money snapshots, subscription periods, WhatsApp cost log

- shops: plan (trial | commission | subscription, existing shops -> trial, keeping trial_ends_on),
  next_plan, plan_started_on, pricing_override (JSON), subscription_monthly_paise. A shop's old
  commission_percent (if not 0) moves into its pricing_override (commission switched on, used once
  the shop is on the commission plan) and the column is dropped.
- orders: the money snapshot (app/billing/snapshot.py). 0012's vendor_transfer_paise and
  commission_paise are renamed shop_payout_paise and vendor_commission_paise. Orders that already
  have a checkout amount get a snapshot from what they paid (plan trial, no commission or cut,
  gateway estimate at 2.36%), so reports read snapshots only.
- payment_refunds.gateway_fee_lost_paise: what a refund cost the platform (Razorpay keeps its fee);
  filled for refunds already paid back.
- subscription_periods, whatsapp_message_log: new tables.

Revision ID: 0013_earning_plans
Revises: 0012_launch_ready
Create Date: 2026-10-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0013_earning_plans"
down_revision: Union[str, Sequence[str], None] = "0012_launch_ready"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BACKFILL_GATEWAY_RATE = "0.0236"
NEW_UNIQUE_CONSTRAINTS = (("uq_subscription_periods_shop_start", "subscription_periods", ("shop_id", "period_start")),)
NEW_INDEXES = (
    ("ix_subscription_periods_status", "subscription_periods", ("status", "due_on")),
    ("ix_whatsapp_message_log_month_shop", "whatsapp_message_log", ("month", "shop_id")),
    ("ix_whatsapp_message_log_created", "whatsapp_message_log", ("created_at",)),
)


def upgrade() -> None:
    # ── shops ──
    op.add_column("shops", sa.Column("plan", sa.String(12), nullable=False, server_default=sa.text("'trial'")))
    op.add_column("shops", sa.Column("next_plan", sa.String(12), nullable=True))
    op.add_column("shops", sa.Column("plan_started_on", sa.Date(), nullable=True))
    op.add_column("shops", sa.Column("pricing_override", sa.JSON(), nullable=True))
    op.add_column("shops", sa.Column("subscription_monthly_paise", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_shops_plan", "shops", "plan IN ('trial', 'commission', 'subscription')")
    op.create_check_constraint("ck_shops_next_plan", "shops",
                               "next_plan IS NULL OR next_plan IN ('commission', 'subscription')")
    op.create_check_constraint("ck_shops_subscription_monthly_paise", "shops",
                               "subscription_monthly_paise IS NULL OR subscription_monthly_paise >= 0")
    op.execute("UPDATE shops SET plan = 'trial', plan_started_on = CURRENT_DATE")
    op.execute("""
        UPDATE shops SET pricing_override = json_build_object('commission_enabled', true,
                                                              'commission_percent', commission_percent::text)
        WHERE commission_percent IS NOT NULL AND commission_percent <> 0
    """)
    op.drop_constraint("ck_shops_commission_percent", "shops", type_="check")
    op.drop_column("shops", "commission_percent")

    # ── orders: snapshot ──
    op.alter_column("orders", "vendor_transfer_paise", new_column_name="shop_payout_paise")
    op.alter_column("orders", "commission_paise", new_column_name="vendor_commission_paise")
    op.execute("ALTER TABLE orders RENAME CONSTRAINT ck_orders_vendor_transfer_paise_nonneg "
               "TO ck_orders_shop_payout_paise_nonneg")
    op.execute("ALTER TABLE orders RENAME CONSTRAINT ck_orders_commission_paise_nonneg "
               "TO ck_orders_vendor_commission_paise_nonneg")
    for name in ("items_total_paise", "student_fee_paise", "gateway_fee_estimate_paise",
                 "transfer_fee_estimate_paise", "overall_cut_paise", "platform_net_paise"):
        op.add_column("orders", sa.Column(name, sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("pricing_plan", sa.String(12), nullable=True))
    op.create_check_constraint("ck_orders_pricing_plan", "orders",
                               "pricing_plan IS NULL OR pricing_plan IN ('trial', 'commission', 'subscription')")
    op.execute(f"""
        UPDATE orders AS o SET
            pricing_plan = 'trial',
            items_total_paise = s.items,
            student_fee_paise = GREATEST(round(o.checkout_amount * 100)::int - s.items, 0),
            gateway_fee_estimate_paise = round(o.checkout_amount * 100 * {BACKFILL_GATEWAY_RATE})::int,
            transfer_fee_estimate_paise = 0,
            vendor_commission_paise = LEAST(COALESCE(o.vendor_commission_paise, 0), s.items),
            overall_cut_paise = 0,
            shop_payout_paise = s.items - LEAST(COALESCE(o.vendor_commission_paise, 0), s.items),
            platform_net_paise = GREATEST(round(o.checkout_amount * 100)::int - s.items, 0)
                                 + LEAST(COALESCE(o.vendor_commission_paise, 0), s.items)
                                 - round(o.checkout_amount * 100 * {BACKFILL_GATEWAY_RATE})::int
        FROM (SELECT order_id, round(sum(price_at_order_time * qty) * 100)::int AS items
              FROM order_items GROUP BY order_id) AS s
        WHERE s.order_id = o.id AND o.checkout_amount IS NOT NULL AND o.items_total_paise IS NULL
    """)

    # ── refunds: what each one cost ──
    op.add_column("payment_refunds", sa.Column("gateway_fee_lost_paise", sa.Integer(), nullable=True))
    op.execute(f"""
        UPDATE payment_refunds SET gateway_fee_lost_paise = round(amount * 100 * {BACKFILL_GATEWAY_RATE})::int
        WHERE status IN ('processed', 'manual')
    """)

    # ── new tables ──
    op.create_table(
        "subscription_periods",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("shop_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(10), server_default=sa.text("'due'"), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_via", sa.String(10), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("razorpay_payment_link_id", sa.Text(), nullable=True),
        sa.Column("payment_link_url", sa.Text(), nullable=True),
        sa.Column("razorpay_payment_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="fk_subscription_periods_shop_id_shops",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_subscription_periods"),
        *[sa.UniqueConstraint(*columns, name=name) for name, table, columns in NEW_UNIQUE_CONSTRAINTS
          if table == "subscription_periods"],
        sa.CheckConstraint("status IN ('due', 'paid', 'overdue')", name="ck_subscription_periods_status"),
        sa.CheckConstraint("amount_paise >= 0", name="ck_subscription_periods_amount"),
        sa.CheckConstraint("paid_via IS NULL OR paid_via IN ('link', 'manual')",
                           name="ck_subscription_periods_paid_via"),
    )
    op.create_table(
        "whatsapp_message_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("shop_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("phone_masked", sa.String(24), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("billable", sa.Boolean(), nullable=False),
        sa.Column("cost_paise", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("month", sa.String(7), nullable=False),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name="fk_whatsapp_message_log_shop_id_shops",
                                ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_whatsapp_message_log"),
        sa.CheckConstraint("kind IN ('service', 'utility_template')", name="ck_whatsapp_message_log_kind"),
        sa.CheckConstraint("cost_paise >= 0", name="ck_whatsapp_message_log_cost"),
    )
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, list(columns))


def downgrade() -> None:
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_table("whatsapp_message_log")
    op.drop_table("subscription_periods")

    op.drop_column("payment_refunds", "gateway_fee_lost_paise")

    op.drop_constraint("ck_orders_pricing_plan", "orders", type_="check")
    op.drop_column("orders", "pricing_plan")
    for name in ("platform_net_paise", "overall_cut_paise", "transfer_fee_estimate_paise",
                 "gateway_fee_estimate_paise", "student_fee_paise", "items_total_paise"):
        op.drop_column("orders", name)
    op.execute("ALTER TABLE orders RENAME CONSTRAINT ck_orders_vendor_commission_paise_nonneg "
               "TO ck_orders_commission_paise_nonneg")
    op.execute("ALTER TABLE orders RENAME CONSTRAINT ck_orders_shop_payout_paise_nonneg "
               "TO ck_orders_vendor_transfer_paise_nonneg")
    op.alter_column("orders", "vendor_commission_paise", new_column_name="commission_paise")
    op.alter_column("orders", "shop_payout_paise", new_column_name="vendor_transfer_paise")

    # The commission override comes back as commission_percent (capped at the old 30% limit)
    op.add_column("shops", sa.Column("commission_percent", sa.Numeric(5, 2), nullable=True))
    op.execute("""
        UPDATE shops SET commission_percent = LEAST((pricing_override ->> 'commission_percent')::numeric, 30)
        WHERE pricing_override IS NOT NULL AND pricing_override ->> 'commission_percent' IS NOT NULL
    """)
    op.create_check_constraint("ck_shops_commission_percent", "shops",
                               "commission_percent IS NULL OR (commission_percent >= 0 AND commission_percent <= 30)")
    op.drop_constraint("ck_shops_subscription_monthly_paise", "shops", type_="check")
    op.drop_constraint("ck_shops_next_plan", "shops", type_="check")
    op.drop_constraint("ck_shops_plan", "shops", type_="check")
    for name in ("subscription_monthly_paise", "pricing_override", "plan_started_on", "next_plan", "plan"):
        op.drop_column("shops", name)
