"""Order helpers shared by the checkout and slot handlers."""
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order

IST = ZoneInfo("Asia/Kolkata")


async def get_next_order_number(db: AsyncSession, shop_id: uuid.UUID) -> int:
    """Per-shop order number that restarts at 1 every IST day."""
    now_ist = datetime.now(IST)
    start_of_today_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    start_of_today_utc = start_of_today_ist.astimezone(timezone.utc)

    stmt = (
        select(func.max(Order.order_number))
        .where(
            Order.shop_id == shop_id,
            Order.created_at >= start_of_today_utc
        )
    )
    max_num = (await db.execute(stmt)).scalar()
    return (max_num or 0) + 1
