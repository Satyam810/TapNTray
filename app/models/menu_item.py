from __future__ import annotations
import uuid
from decimal import Decimal
from datetime import datetime
from typing import Optional, TYPE_CHECKING
from sqlalchemy import String, DateTime, ForeignKey, Boolean, Numeric, Integer, Text, CheckConstraint, Index
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.item_slot_override import ItemSlotOverride
    from app.models.order_item import OrderItem
    from app.models.shop import Shop

class MenuItem(Base):
    __tablename__ = "menu_items"
    __table_args__ = (
        CheckConstraint("current_price >= 0", name="ck_menu_items_price_nonneg"),
        CheckConstraint("default_slot_capacity > 0", name="ck_menu_items_slot_capacity_pos"),
        # Bot search (migration 0007): pg_trgm word similarity on Postgres
        Index("ix_menu_items_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"}),
        Index("ix_menu_items_display_name_trgm", "display_name", postgresql_using="gin",
              postgresql_ops={"display_name": "gin_trgm_ops"}),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shops.id", ondelete="RESTRICT"),  # Soft-delete pattern: NO CASCADE DELETE
        nullable=False,
        index=True
    )
    category_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("categories.id"),  # Soft-delete pattern: NO CASCADE DELETE
        nullable=True,
        index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    # Short name for WhatsApp list rows (24 chars max); the bot uses it when set, else name
    display_name: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    variant: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    current_price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stock_qty: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
        index=True
    )
    # Out of stock until this time, or (manual) until the vendor turns it on; see app/menu/stock.py
    out_of_stock_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    out_of_stock_manual: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    prep_time_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    default_slot_capacity: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    refund_eligible_after_prep: Mapped[bool] = mapped_column(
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
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now()
    )

    # Relationships (Soft-delete pattern: NO cascade delete)
    shop: Mapped["Shop"] = relationship(back_populates="menu_items")
    category: Mapped[Optional["Category"]] = relationship(back_populates="menu_items")
    order_items: Mapped[list["OrderItem"]] = relationship(back_populates="menu_item")
    slot_overrides: Mapped[list["ItemSlotOverride"]] = relationship(back_populates="menu_item", cascade="all, delete-orphan")
