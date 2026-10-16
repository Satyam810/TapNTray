"""
WhatsApp's 24-hour customer service window (docs/whatsapp-templates.md).

Free-form text reaches a student only within 24 hours of their last message to the bot; after
that Meta accepts only an approved template, which is billed per message. Every incoming
message records its time in whatsapp_contacts (one row per normalised phone), and
send_order_whatsapp asks in_service_window before choosing text or template.

WINDOW is a few minutes short of 24 hours, so a message queued just before the window closes
doesn't arrive just after it.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.logging_utils import mask_phone
from app.core.phone import normalize_phone
from app.models import WhatsAppContact

logger = logging.getLogger("app.services.whatsapp_window")

WINDOW = timedelta(hours=24) - timedelta(minutes=10)


async def record_inbound(db: AsyncSession, phone_number: str, at: datetime) -> None:
    """Upserts the time of the student's latest message. Doesn't commit."""
    phone = normalize_phone(phone_number)
    if not phone:
        return
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(WhatsAppContact).values(phone_number=phone, last_inbound_at=at)
    stmt = stmt.on_conflict_do_update(index_elements=[WhatsAppContact.phone_number],
                                      set_={"last_inbound_at": stmt.excluded.last_inbound_at})
    await db.execute(stmt)


async def in_service_window(phone_number: str, now: datetime | None = None) -> bool:
    """
    True when free-form text may be sent. If the lookup itself fails the answer is True: free
    text outside the window is refused by Meta at no cost, while a template would be billed.
    """
    phone = normalize_phone(phone_number)
    now = now or datetime.now(timezone.utc)
    try:
        async with AsyncSessionLocal() as db:
            last = await db.scalar(select(WhatsAppContact.last_inbound_at)
                                   .where(WhatsAppContact.phone_number == phone))
    except Exception as err:
        logger.error(f"24-hour window lookup for {mask_phone(phone_number)} failed, sending text: {err}")
        return True
    if last is None:
        return False
    if last.tzinfo is None:          # SQLite returns naive datetimes
        last = last.replace(tzinfo=timezone.utc)
    return now - last < WINDOW
