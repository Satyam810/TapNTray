"""
The website's shop list: onboarded shops with opening hours in visible areas, grouped by area,
open or closed right now (the same test the bot uses: online orders on and a pickup time left
today). A closed shop shows when it next opens ("Opens 8:00 AM", or "Opens Mon 8:00 AM" on
another day). Shops without hours are left out. Cached for 5 minutes per process.
"""
import time as clock
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.messages import time_label
from app.models import Area, Shop, ShopOpeningHours, SubArea
from app.slots.availability import open_shop_ids
from app.slots.engine import ist_now, windows_for_day

CACHE_SECONDS = 300
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_cache: dict = {"at": 0.0, "areas": None}


def clear_cache() -> None:
    _cache.update(at=0.0, areas=None)


def next_opening(rows: list[tuple[int, time, time]], now_ist: datetime) -> str | None:
    """"Opens 8:00 AM" (later today) or "Opens Mon 8:00 AM"; None without any hours."""
    for ahead in range(8):
        day = now_ist + timedelta(days=ahead)
        for opens, _closes in windows_for_day(rows, day.weekday()):
            if ahead or opens > now_ist.time():
                return f"Opens {time_label(opens)}" if ahead == 0 else f"Opens {DAYS[day.weekday()]} {time_label(opens)}"
    return None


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
    hours: dict = {}
    for shop_id, weekday, opens, closes in (await db.execute(
        select(ShopOpeningHours.shop_id, ShopOpeningHours.weekday, ShopOpeningHours.opens_at,
               ShopOpeningHours.closes_at).where(ShopOpeningHours.shop_id.in_([s.id for s, _ in rows]))
    )).all():
        hours.setdefault(shop_id, []).append((weekday, opens, closes))
    rows = [(shop, area_name) for shop, area_name in rows if shop.id in hours]   # "Hours not set": not listed
    now = datetime.now(timezone.utc)
    open_ids = await open_shop_ids(db, [shop for shop, _ in rows], now)
    areas: list[dict] = []
    for shop, area_name in rows:
        if not areas or areas[-1]["name"] != area_name:
            areas.append({"name": area_name, "shops": []})
        is_open = shop.id in open_ids
        # The shop's own switch off: no promise about when it opens
        opens = None if is_open or not shop.is_accepting_orders else next_opening(hours[shop.id], ist_now(now))
        areas[-1]["shops"].append({"name": shop.name, "open": is_open, "opens": opens})
    _cache.update(at=clock.monotonic(), areas=areas)
    return areas


def open_summary(areas: list[dict]) -> dict:
    """The live line and the "Open right now" strip: how many shops take orders now, and which."""
    shops = [{"name": shop["name"], "area": area["name"]} for area in areas for shop in area["shops"] if shop["open"]]
    return {"open": len(shops), "total": sum(len(area["shops"]) for area in areas), "shops": shops}
