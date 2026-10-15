from typing import TYPE_CHECKING
import uuid
from datetime import datetime
from decimal import Decimal
from sqlalchemy import String, DateTime, ForeignKey, Enum, Numeric, Integer, Boolean, CheckConstraint, Index
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.audit_log import AuditLog
    from app.models.order_item import OrderItem
    from app.models.shop import Shop
from app.models.order_status import OrderStatus

ORDER_STATUS_SQL = ", ".join(f"'{s.value}'" for s in OrderStatus)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(f"status IN ({ORDER_STATUS_SQL})", name="ck_orders_status"),
        CheckConstraint("checkout_amount >= 0", name="ck_orders_checkout_amount_nonneg"),
        CheckConstraint("refund_amount >= 0", name="ck_orders_refund_amount_nonneg"),
        CheckConstraint("refund_amount <= checkout_amount", name="ck_orders_refund_le_checkout"),
        Index("ix_orders_shop_status_created", "shop_id", "status", "created_at"),
        Index("ix_orders_status_updated", "status", "updated_at"),
        Index("ix_orders_phone_status_created", "phone_number", "status", "created_at"),
        Index(
            "uq_orders_pickup_token", "pickup_token", unique=True,
            postgresql_where=text("pickup_token IS NOT NULL"), sqlite_where=text("pickup_token IS NOT NULL"),
        ),
        Index(
            "uq_orders_razorpay_payment_link_id", "razorpay_payment_link_id", unique=True,
            postgresql_where=text("razorpay_payment_link_id IS NOT NULL"),
            sqlite_where=text("razorpay_payment_link_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    student_reg_no: Mapped[str] = mapped_column(String, nullable=False, index=True)
    phone_number: Mapped[str | None] = mapped_column(String, nullable=True)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shops.id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, native_enum=False, length=50),
        nullable=False,
        server_default=text("'pending_vendor'"),
        index=True
    )
    pickup_code: Mapped[str | None] = mapped_column(String, nullable=True)
    pickup_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    razorpay_payment_link_id: Mapped[str | None] = mapped_column(String, nullable=True)
    checkout_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now()
    )

    order_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pickup_token: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Advanced Scheduling & Refunds fields
    scheduled_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    scheduled_slot_start: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    scheduled_slot_end: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    # Relationships
    shop: Mapped["Shop"] = relationship(back_populates="orders")
    order_items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    audit_logs: Mapped[list["AuditLog"]] = relationship(back_populates="order", cascade="all, delete-orphan")
