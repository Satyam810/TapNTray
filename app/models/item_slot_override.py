from typing import TYPE_CHECKING
import uuid
from datetime import datetime
from sqlalchemy import String, DateTime, ForeignKey, Integer, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.menu_item import MenuItem

class ItemSlotOverride(Base):
    __tablename__ = "item_slot_overrides"
    __table_args__ = (
        UniqueConstraint("menu_item_id", "slot_start_time", name="uq_item_slot_override"),
        CheckConstraint("override_capacity > 0", name="ck_item_slot_overrides_capacity_pos"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("menu_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    slot_start_time: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        index=True
    )  # e.g., "13:00"
    override_capacity: Mapped[int] = mapped_column(
        Integer,
        nullable=False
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

    # Relationship
    menu_item: Mapped["MenuItem"] = relationship(back_populates="slot_overrides")
