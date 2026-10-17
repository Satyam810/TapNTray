import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.models.base import Base

REFUND_REASONS_SQL = "'late_payment', 'duplicate_payment', 'student_cancelled', 'vendor_cancelled', 'admin_cancelled'"


class PaymentRefund(Base):
    """
    One full refund of one Razorpay payment (see app/orders/refunds.py). The unique payment id
    makes claiming a refund idempotent: a second claim for the same payment inserts nothing.
    status: pending (claimed, or Razorpay not reached yet / refused; retried), processed
    (Razorpay accepted it: razorpay_refund_id is set), failed (gave up; needs a person), manual (the
    admin paid it back outside Razorpay and noted how, in the audit log).
    """
    __tablename__ = "payment_refunds"
    __table_args__ = (
        UniqueConstraint("razorpay_payment_id", name="uq_payment_refunds_payment_id"),
        CheckConstraint("amount > 0", name="ck_payment_refunds_amount_pos"),
        CheckConstraint(f"reason IN ({REFUND_REASONS_SQL})", name="ck_payment_refunds_reason"),
        CheckConstraint("status IN ('pending', 'processed', 'failed', 'manual')", name="ck_payment_refunds_status"),
        Index("ix_payment_refunds_order_id", "order_id"),
        Index("ix_payment_refunds_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    razorpay_payment_id: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default=text("'pending'"))
    razorpay_refund_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # What the platform loses on this refund: Razorpay keeps its fee (migration 0013)
    gateway_fee_lost_paise: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
