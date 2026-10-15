from datetime import datetime

from sqlalchemy import DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.models.base import Base


class ProcessedWhatsAppMessage(Base):
    """Incoming WhatsApp message ids already handled (dedup that survives restarts)."""
    __tablename__ = "processed_whatsapp_messages"

    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
