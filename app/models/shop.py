from __future__ import annotations
import uuid
from datetime import date, datetime
from typing import Optional, TYPE_CHECKING
from sqlalchemy import JSON, Date, String, DateTime, ForeignKey, Boolean, CheckConstraint, Index, Integer
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.menu_item import MenuItem
    from app.models.order import Order
    from app.models.staff import Staff
    from app.models.sub_area import SubArea

class Shop(Base):
    __tablename__ = "shops"
    __table_args__ = (
        CheckConstraint("slot_length_minutes IN (10, 15, 20, 30)", name="ck_shops_slot_length_minutes"),
        CheckConstraint("max_orders_per_slot BETWEEN 1 AND 200", name="ck_shops_max_orders_per_slot"),
        CheckConstraint("prep_lead_minutes BETWEEN 0 AND 120", name="ck_shops_prep_lead_minutes"),
        CheckConstraint("busy_extra_minutes BETWEEN 0 AND 60", name="ck_shops_busy_extra_minutes"),
        CheckConstraint("status IN ('onboarded', 'demo', 'hidden')", name="ck_shops_status"),
        CheckConstraint("plan IN ('trial', 'commission', 'subscription')", name="ck_shops_plan"),
        CheckConstraint("next_plan IS NULL OR next_plan IN ('commission', 'subscription')", name="ck_shops_next_plan"),
        CheckConstraint("subscription_monthly_paise IS NULL OR subscription_monthly_paise >= 0",
                        name="ck_shops_subscription_monthly_paise"),
        # Bot search (migration 0007): pg_trgm word similarity on Postgres
        Index("ix_shops_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"}),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    sub_area_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sub_areas.id"),  # Soft-delete pattern: NO CASCADE DELETE
        nullable=True,
        index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    razorpay_account_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
        index=True
    )
    is_accepting_orders: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )
    # Pickup slots v2 (docs/plans/pickup-slots-v2.md). is_accepting_orders is the
    # "online orders OPEN / CLOSED" switch.
    slot_length_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default=text("15"))
    max_orders_per_slot: Mapped[int] = mapped_column(Integer, nullable=False, default=10, server_default=text("10"))
    auto_accept_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    prep_lead_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=10, server_default=text("10"))
    # Vendor's "+5 / +10 min busy" taps, added to prep_lead_minutes until reset
    busy_extra_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    # One line sent under "Paid ✓" (vendor settings), at most 60 characters
    pickup_instructions: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    # Who sees the shop in the bot: onboarded = everyone, demo = DEMO_TEST_PHONES only, hidden = nobody.
    # is_active is kept equal to status != 'hidden' (app/admin/shops.py), so older filters still work.
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="onboarded",
                                        server_default=text("'onboarded'"))
    # Last day of the shop's free trial (migration 0012); admin "Needs attention" a week before
    trial_ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    # Earning plan (migration 0013, docs/earning-plans.md). After trial_ends_on the trial switches to
    # next_plan by itself (app/billing/plans.py). plan_started_on anchors the subscription months.
    plan: Mapped[str] = mapped_column(String(12), nullable=False, default="trial", server_default=text("'trial'"))
    next_plan: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    plan_started_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    # The shop's own fee/commission/cut values; keys left out use the defaults (app/billing/config.py)
    pricing_override: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    subscription_monthly_paise: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    # Relationships (Soft-delete pattern: NO cascade delete)
    sub_area: Mapped[Optional["SubArea"]] = relationship(back_populates="shops")
    categories: Mapped[list["Category"]] = relationship(back_populates="shop")
    menu_items: Mapped[list["MenuItem"]] = relationship(back_populates="shop")
    staff: Mapped[list["Staff"]] = relationship(back_populates="shop")
    orders: Mapped[list["Order"]] = relationship(back_populates="shop")
