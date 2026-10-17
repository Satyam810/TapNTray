import uuid
from datetime import datetime
from sqlalchemy import String, DateTime, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text, func
from app.models.base import Base

class AdminUser(Base):
    __tablename__ = "admin_users"
    # Matches production: a unique constraint plus a separate non-unique index
    # (unique=True + index=True would declare a single unique index instead).
    __table_args__ = (
        UniqueConstraint("username", name="admin_users_username_key"),
        Index("ix_admin_users_username", "username"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()")
    )
    username: Mapped[str] = mapped_column(String, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    master_pin_hash: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False, default="super_admin", server_default=text("'super_admin'"))
    totp_secret: Mapped[str | None] = mapped_column(String, nullable=True)
    recovery_codes_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    admin_phone: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
