"""
The website's shop list: onboarded shops with opening hours in visible areas, grouped by area,
open or closed right now (the same test the bot uses: online orders on and a pickup time left
today). A closed shop shows when it next opens ("Opens 8:00 AM", or "Opens Mon 8:00 AM" on
another day). Shops without hours are left out.

An open shop also shows its next pickup time (the slot the bot would offer as ASAP, from the slot
engine) and how full that slot is (orders holding it / its limit), and every shop names up to
three dishes from its live menu. Cached for a minute per process.

load_areas() is what the pages call: None when the database can't be read, so a page hides its
shop sections instead of showing made-up shops.
"""
import logging
import math
import re
import time as clock
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.messages import time_label
from app.models import Area, MenuItem, Shop, ShopOpeningHours, SubArea
from app.slots.availability import asap, open_shop_ids, slots_for_today
from app.slots.engine import ist_now, windows_for_day

logger = logging.getLogger("app.site")

CACHE_SECONDS = 60
DISHES_SHOWN = 3
FILLING_FAST = 0.85          # this full or more: "Filling fast"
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


def dish_label(name: str) -> str:
    """A menu name as a short label: "GUD WALI CHAI (100ML)" -> "Gud Wali Chai"."""
    name = re.sub(r"\s*\([^)]*\)", "", name).strip() or name.strip()
    return name.title() if name.isupper() else name


def slot_status(slot: str | None, fill: float | None) -> str:
    if slot is None:
        return "No pickup time left today"
    if fill is not None and fill >= 1:
        return f"Full · ask for {slot}"
    if fill is not None and fill >= FILLING_FAST:
        return f"Filling fast · {slot}"
    return f"Next slot · {slot}"


async def _dishes(db: AsyncSession, shop_ids: list) -> dict:
    out: dict = {}
    for shop_id, name, display in (await db.execute(
        select(MenuItem.shop_id, MenuItem.name, MenuItem.display_name)
        .where(MenuItem.shop_id.in_(shop_ids), MenuItem.is_active.is_(True), MenuItem.variant.is_(None),
               MenuItem.current_price > 0)
        .order_by(MenuItem.shop_id, MenuItem.created_at, MenuItem.name)
    )).all():
        names = out.setdefault(shop_id, [])
        label = dish_label(display or name)
        if len(names) < DISHES_SHOWN and label.lower() not in (n.lower() for n in names):
            names.append(label)
    return out


async def _next_slot(db: AsyncSession, shop: Shop, now: datetime) -> tuple[str | None, float | None]:
    """The ASAP slot the bot would offer and how full it is (0..1); (None, None) without one."""
    view = asap(await slots_for_today(db, shop, None, now))
    if view is None:
        return None, None
    fill = min(1.0, view.used / view.limit) if view.limit > 0 else 1.0
    return time_label(view.slot.start), fill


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
    dishes = await _dishes(db, [shop.id for shop, _ in rows])
    areas: list[dict] = []
    for shop, area_name in rows:
        area_name = area_name.strip()
        if not areas or areas[-1]["name"] != area_name:
            areas.append({"name": area_name, "shops": []})
        is_open = shop.id in open_ids
        # The shop's own switch off: no promise about when it opens
        opens = None if is_open or not shop.is_accepting_orders else next_opening(hours[shop.id], ist_now(now))
        slot, fill = await _next_slot(db, shop, now) if is_open else (None, None)
        areas[-1]["shops"].append({
            "name": shop.name.replace("_", " "), "area": area_name, "open": is_open, "opens": opens,
            "dishes": dishes.get(shop.id, []), "slot": slot, "fill": fill,
            "status": slot_status(slot, fill) if is_open else (opens or "Closed"),
        })
    _cache.update(at=clock.monotonic(), areas=areas)
    return areas


async def load_areas(db: AsyncSession) -> list[dict] | None:
    """shops_by_area, or None when the database can't be read (the page then hides its shop sections)."""
    try:
        return await shops_by_area(db)
    except (SQLAlchemyError, OSError):
        logger.exception("Website: shop list unavailable")
        return None


def open_summary(areas: list[dict]) -> dict:
    """How many shops take orders now, and which (those with a pickup time left first)."""
    shops = [shop for area in areas for shop in area["shops"] if shop["open"]]
    shops.sort(key=lambda s: s.get("slot") is None)
    return {"open": len(shops), "total": sum(len(area["shops"]) for area in areas), "shops": shops}


def ring(fill: float | None, radius: float = 30) -> str:
    """stroke-dasharray for the slot-fill ring: the filled length, then the whole circumference."""
    whole = 2 * math.pi * radius
    return f"{whole * (fill or 0):.1f} {whole:.1f}"

