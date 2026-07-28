from __future__ import annotations
import uuid
from datetime import datetime
from typing import Any, Optional
from sqlalchemy import String, DateTime, ForeignKey, JSON
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

class ConversationState(Base):
    __tablename__ = "conversation_state"

    phone_number: Mapped[str] = mapped_column(String, primary_key=True)
    current_step: Mapped[str] = mapped_column(String, nullable=False)
    selected_food_court_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("food_courts.id", ondelete="SET NULL"),
        nullable=True
    )
    selected_area_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("areas.id", ondelete="SET NULL"),
        nullable=True
    )
    selected_sub_area_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sub_areas.id", ondelete="SET NULL"),
        nullable=True
    )
    selected_shop_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shops.id", ondelete="SET NULL"),
        nullable=True
    )
    selected_category_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("categories.id", ondelete="SET NULL"),
        nullable=True
    )
    cart_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now()
    )

    # Relationships
    selected_food_court: Mapped[Optional["FoodCourt"]] = relationship()
    selected_area: Mapped[Optional["Area"]] = relationship()
    selected_sub_area: Mapped[Optional["SubArea"]] = relationship()
    selected_shop: Mapped[Optional["Shop"]] = relationship()
    selected_category: Mapped[Optional["Category"]] = relationship()
