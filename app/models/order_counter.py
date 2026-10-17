import uuid
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ShopOrderCounter(Base):
    """Last order number handed out per shop per IST day (see app/orders/numbers.py)."""
    __tablename__ = "shop_order_counters"
    __table_args__ = (
        CheckConstraint("last_number > 0", name="ck_shop_order_counters_last_number_pos"),
    )

    shop_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shops.id", ondelete="CASCADE"),
        primary_key=True,
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False)
