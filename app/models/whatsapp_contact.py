from datetime import datetime

from sqlalchemy import DateTime, PrimaryKeyConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WhatsAppContact(Base):
    """When a phone last wrote to the bot (migration 0012). Decides free text vs template."""
    __tablename__ = "whatsapp_contacts"
    __table_args__ = (PrimaryKeyConstraint("phone_number", name="pk_whatsapp_contacts"),)

    phone_number: Mapped[str] = mapped_column(String(20))   # normalize_phone() spelling
    last_inbound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
