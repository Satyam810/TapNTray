"""Per-shop order numbers that restart at 1 every IST day, handed out atomically."""
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order
from app.models.order_counter import ShopOrderCounter

IST = timezone(timedelta(hours=5, minutes=30))


async def next_order_number(db: AsyncSession, shop_id: uuid.UUID, day: date | None = None) -> int:
    """
    One upsert: the first call for a (shop, day) starts after any order already numbered that
    day (orders placed before this counter existed), later calls add 1. Concurrent callers
    serialize on the counter row, so two orders never get the same number. Does not commit;
    call it in the same transaction as the order insert.
    """
    if day is None:
        day = datetime.now(IST).date()
    day_start = datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)
    day_end = day_start + timedelta(days=1)

    numbered_already = (
        select(func.coalesce(func.max(Order.order_number), 0) + 1)
        .where(Order.shop_id == shop_id, Order.created_at >= day_start, Order.created_at < day_end)
        .scalar_subquery()
    )
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(ShopOrderCounter).values(shop_id=shop_id, day=day, last_number=numbered_already)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ShopOrderCounter.shop_id, ShopOrderCounter.day],
        set_={"last_number": ShopOrderCounter.last_number + 1},
    ).returning(ShopOrderCounter.last_number)
    return (await db.execute(stmt)).scalar_one()
