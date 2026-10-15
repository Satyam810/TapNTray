from __future__ import annotations
import uuid
from datetime import datetime
from typing import Optional, TYPE_CHECKING
from sqlalchemy import String, DateTime, ForeignKey, Boolean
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
