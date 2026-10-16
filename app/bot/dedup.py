"""
Incoming WhatsApp messages are handled once (bug #13). Meta can deliver the same message more
than once (a retry, two app instances behind the load balancer, a restart in between). The
message id is claimed in processed_whatsapp_messages with INSERT ... ON CONFLICT DO NOTHING
before the bot does anything, so exactly one delivery wins, on any instance and across
restarts. Old ids are deleted by the cleanup job after 2 days.
"""
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ProcessedWhatsAppMessage


async def claim_message(db: AsyncSession, message_id: str) -> bool:
    """True for the first delivery of this message id, False for a repeat. Doesn't commit."""
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(ProcessedWhatsAppMessage)
        .values(message_id=message_id, received_at=datetime.now(timezone.utc))
        .on_conflict_do_nothing(index_elements=[ProcessedWhatsAppMessage.message_id])
        .returning(ProcessedWhatsAppMessage.message_id)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None
