"""
The website's shop list: onboarded shops in visible areas, grouped by area, open or closed right
now (the same test the bot uses: online orders on and a pickup time left today). Cached for 5
minutes per process, so the home page costs no queries most of the time.
"""
import time as clock
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Area, Shop, SubArea
from app.slots.availability import open_shop_ids

CACHE_SECONDS = 300
_cache: dict = {"at": 0.0, "areas": None}


def clear_cache() -> None:
    _cache.update(at=0.0, areas=None)


async def shops_by_area(db: AsyncSession) -> list[dict]:
    if _cache["areas"] is not None and clock.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["areas"]
    rows = (await db.execute(
        select(Shop, Area.name)
        .join(SubArea, SubArea.id == Shop.sub_area_id)
        .join(Area, Area.id == SubArea.area_id)
        .where(Shop.status == "onboarded", Shop.is_active.is_(True), SubArea.is_active.is_(True),
               Area.is_active.is_(True))
        .order_by(Area.display_order, Area.name, Shop.name)
    )).all()
    open_ids = await open_shop_ids(db, [shop for shop, _ in rows], datetime.now(timezone.utc))
    areas: list[dict] = []
    for shop, area_name in rows:
        if not areas or areas[-1]["name"] != area_name:
            areas.append({"name": area_name, "shops": []})
        areas[-1]["shops"].append({"name": shop.name, "open": shop.id in open_ids})
    _cache.update(at=clock.monotonic(), areas=areas)
    return areas
