import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.models.base import Base

PERIOD_STATUSES = ("due", "paid", "overdue")


class SubscriptionPeriod(Base):
    """
    One month a SUBSCRIPTION shop owes (app/billing/subscriptions.py, migration 0013). The amount is
    the shop's monthly price when the period was created; changing the price affects later periods.
    status: due (from period_start), overdue (unpaid after due_on + grace days), paid.
    """
    __tablename__ = "subscription_periods"
    __table_args__ = (
        UniqueConstraint("shop_id", "period_start", name="uq_subscription_periods_shop_start"),
        CheckConstraint("status IN ('due', 'paid', 'overdue')", name="ck_subscription_periods_status"),
        CheckConstraint("amount_paise >= 0", name="ck_subscription_periods_amount"),
        CheckConstraint("paid_via IS NULL OR paid_via IN ('link', 'manual')", name="ck_subscription_periods_paid_via"),
        Index("ix_subscription_periods_status", "status", "due_on"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    shop_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"),
                                               nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="due", server_default=text("'due'"))
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_via: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    razorpay_payment_link_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payment_link_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    razorpay_payment_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsAppMessageLog(Base):
    """
    Every message Meta accepted from us (app/billing/wa_costs.py). kind: service (free-form, inside
    the 24-hour window) or utility_template (outside it). cost_paise is the admin's rate for that
    kind when it was sent, so a rate change only affects later messages.
    """
    __tablename__ = "whatsapp_message_log"
    __table_args__ = (
        CheckConstraint("kind IN ('service', 'utility_template')", name="ck_whatsapp_message_log_kind"),
        CheckConstraint("cost_paise >= 0", name="ck_whatsapp_message_log_cost"),
        Index("ix_whatsapp_message_log_month_shop", "month", "shop_id"),
        Index("ix_whatsapp_message_log_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    shop_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shops.id", ondelete="SET NULL"), nullable=True)
    phone_masked: Mapped[str] = mapped_column(String(24), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    billable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    cost_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    month: Mapped[str] = mapped_column(String(7), nullable=False)        # YYYY-MM, IST
