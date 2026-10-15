import uuid
from datetime import time

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, Time, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class ShopOpeningHours(Base):
    """One opening window of a shop on one weekday (0 = Monday), IST. Several rows = breaks."""
    __tablename__ = "shop_opening_hours"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_shop_opening_hours_weekday"),
        CheckConstraint("closes_at > opens_at", name="ck_shop_opening_hours_window"),
        UniqueConstraint("shop_id", "weekday", "opens_at", name="uq_shop_opening_hours_shop_day_open"),
        Index("ix_shop_opening_hours_shop_id", "shop_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), nullable=False
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    opens_at: Mapped[time] = mapped_column(Time, nullable=False)
    closes_at: Mapped[time] = mapped_column(Time, nullable=False)
