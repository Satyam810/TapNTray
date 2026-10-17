"""No-shows (orders not collected in time), tracked per phone number. Nobody is blocked yet."""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderStatus


async def count_no_shows(db: AsyncSession, phone_number: str, since: datetime) -> int:
    return await db.scalar(
        select(func.count(Order.id)).where(
            Order.phone_number == phone_number,
            Order.status == OrderStatus.abandoned,
            Order.updated_at >= since,
        )
    )
