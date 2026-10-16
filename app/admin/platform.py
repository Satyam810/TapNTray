"""
Campus-wide switches the admin sets (platform_settings). ordering_paused stops new orders on every
shop without touching each shop's own open/closed switch, so resuming restores exactly what was there.
"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PlatformSetting

ORDERING_PAUSED = "ordering_paused"


async def ordering_paused(db: AsyncSession) -> bool:
    return await db.scalar(select(PlatformSetting.value).where(PlatformSetting.key == ORDERING_PAUSED)) == "true"


async def set_ordering_paused(db: AsyncSession, paused: bool) -> None:
    """Upsert under a row lock. No commit."""
    row = (await db.execute(
        select(PlatformSetting).where(PlatformSetting.key == ORDERING_PAUSED).with_for_update()
    )).scalar_one_or_none()
    value = "true" if paused else "false"
    if row is None:
        db.add(PlatformSetting(key=ORDERING_PAUSED, value=value, updated_at=datetime.now(timezone.utc)))
    else:
        row.value, row.updated_at = value, datetime.now(timezone.utc)
