import uuid
from datetime import time
from typing import Optional

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, SmallInteger, Time
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class ShopCapacityRule(Base):
    """Peak-hour override of a shop's order limit per slot, from starts_at to ends_at (IST)."""
    __tablename__ = "shop_capacity_rules"
    __table_args__ = (
        CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_shop_capacity_rules_weekday"),
        CheckConstraint("ends_at > starts_at", name="ck_shop_capacity_rules_window"),
        CheckConstraint("max_orders >= 0", name="ck_shop_capacity_rules_max_orders"),
        Index("ix_shop_capacity_rules_shop_id", "shop_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), nullable=False
    )
    weekday: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)  # None = every day
    starts_at: Mapped[time] = mapped_column(Time, nullable=False)
    ends_at: Mapped[time] = mapped_column(Time, nullable=False)
    max_orders: Mapped[int] = mapped_column(Integer, nullable=False)
