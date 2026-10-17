import uuid
from datetime import date, datetime, time
from typing import Optional

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, Time, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.models.base import Base


class PickupSlot(Base):
    """
    One real slot of a shop on one IST day, created when first booked. Booking locks this row
    (SELECT ... FOR UPDATE) so auto-accepts for the same slot happen one at a time. How many
    orders it holds is always counted from orders, never stored here.
    """
    __tablename__ = "pickup_slots"
    __table_args__ = (
        CheckConstraint("capacity_override IS NULL OR capacity_override >= 0",
                        name="ck_pickup_slots_capacity_override"),
        CheckConstraint("ends_at > starts_at", name="ck_pickup_slots_window"),
        UniqueConstraint("shop_id", "slot_date", "starts_at", name="uq_pickup_slots_shop_date_start"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("shops.id"), nullable=False)
    slot_date: Mapped[date] = mapped_column(Date, nullable=False)
    starts_at: Mapped[time] = mapped_column(Time, nullable=False)
    ends_at: Mapped[time] = mapped_column(Time, nullable=False)
    # None = shop rules apply; 0 = vendor stopped online orders for this slot
    capacity_override: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
