"""Free times to offer when a request is rejected or not answered in time."""
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Shop
from app.slots.availability import Cart, slots_for_today
from app.slots.engine import SlotTime, closest_slots


async def free_slots_near(db: AsyncSession, shop: Shop, near: SlotTime, cart: Cart, now_utc: datetime,
                          k: int = 2) -> list[SlotTime]:
    """
    Up to k of today's slots where this cart would be auto-accepted right now, nearest to `near`
    (earlier first on a tie). None while online orders are closed or auto-accept is paused,
    because every time at this shop would just be another request.
    """
    if not shop.is_accepting_orders or not shop.auto_accept_enabled:
        return []
    views = await slots_for_today(db, shop, cart, now_utc)
    return closest_slots(near.start, [v.slot for v in views if v.room_for_cart and v.slot != near], k)
