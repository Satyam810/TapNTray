"""
Campus-wide switches the admin sets (platform_settings). ordering_paused stops new orders on every
shop without touching each shop's own open/closed switch, so resuming restores exactly what was there.
"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PlatformSetting

ORDERING_PAUSED = "ordering_paused"


async def ordering_paused(db: AsyncSession) -> bool:
    return await db.scalar(select(PlatformSetting.value).where(PlatformSetting.key == ORDERING_PAUSED)) == "true"


async def set_ordering_paused(db: AsyncSession, paused: bool) -> None:
    """One upsert, so two first-ever clicks at the same moment can't collide on the key. No commit."""
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    values = {"key": ORDERING_PAUSED, "value": "true" if paused else "false", "updated_at": datetime.now(timezone.utc)}
    stmt = insert(PlatformSetting).values(**values)
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[PlatformSetting.key], set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at}))
