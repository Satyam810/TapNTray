from typing import TYPE_CHECKING
import uuid
from datetime import datetime
from sqlalchemy import String, DateTime, ForeignKey, Boolean, Integer
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text, func
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.area import Area
    from app.models.shop import Shop

class SubArea(Base):
    __tablename__ = "sub_areas"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    area_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("areas.id"),  # Soft-delete pattern: NO CASCADE DELETE
        nullable=False,
        index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
        index=True
    )
    # The order the bot lists sub-areas in, within their area (admin panel)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    # Relationships
    area: Mapped["Area"] = relationship(back_populates="sub_areas")
    shops: Mapped[list["Shop"]] = relationship(back_populates="sub_area")
