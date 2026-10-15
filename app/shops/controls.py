"""
One-tap vendor controls. Each is a single UPDATE ... RETURNING on the shop row, with the
bounds inside the SQL, so taps from two staff phones at the same moment both count and the
value can't leave its range (no read-modify-write in Python). No commit; the caller commits.
"""
import uuid

from sqlalchemy import case, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Shop

LIMIT_MIN, LIMIT_MAX = 1, 200
BUSY_MAX = 60


def _clamped(expr, low: int | None, high: int):
    whens = [(expr > high, high)]
    if low is not None:
        whens.append((expr < low, low))
    return case(*whens, else_=expr)


async def _update(db: AsyncSession, shop_id: uuid.UUID, **values) -> Shop | None:
    stmt = (
        update(Shop).where(Shop.id == shop_id).values(**values).returning(Shop)
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def change_limit(db: AsyncSession, shop_id: uuid.UUID, delta: int) -> Shop | None:
    """Limit - / + : one order per slot more or less, kept between 1 and 200."""
    return await _update(db, shop_id,
                         max_orders_per_slot=_clamped(Shop.max_orders_per_slot + delta, LIMIT_MIN, LIMIT_MAX))


async def set_auto_accept(db: AsyncSession, shop_id: uuid.UUID, enabled: bool) -> Shop | None:
    return await _update(db, shop_id, auto_accept_enabled=enabled)


async def set_online(db: AsyncSession, shop_id: uuid.UUID, open_: bool) -> Shop | None:
    return await _update(db, shop_id, is_accepting_orders=open_)


async def add_busy_minutes(db: AsyncSession, shop_id: uuid.UUID, add: int) -> Shop | None:
    """"+5 / +10 min busy": added to the prep lead time (so ASAP moves later), at most 60."""
    return await _update(db, shop_id, busy_extra_minutes=_clamped(Shop.busy_extra_minutes + add, None, BUSY_MAX))


async def reset_busy(db: AsyncSession, shop_id: uuid.UUID) -> Shop | None:
    return await _update(db, shop_id, busy_extra_minutes=0)
