import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.models.base import Base

LEAD_STATUSES = ("new", "contacted", "onboarded")


class VendorLead(Base):
    """A shop that asked to join from the website's vendor form (app/site/pages.py). Admin: Leads."""
    __tablename__ = "vendor_leads"
    __table_args__ = (
        CheckConstraint("status IN ('new', 'contacted', 'onboarded')", name="ck_vendor_leads_status"),
        Index("ix_vendor_leads_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    shop_name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str] = mapped_column(String(15), nullable=False)        # digits, 91 + 10
    area: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="new", server_default=text("'new'"))
    admin_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
