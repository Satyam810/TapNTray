"""
Out of stock, with the vendor choosing when the item comes back. Two columns on menu_items:

- out_of_stock_manual: off until the vendor turns it on again.
- out_of_stock_until: off until this moment (UTC), then sold again by itself; no job runs.

An item can be ordered when it is active, not manual, and until is empty or has passed.
Every place that decides that (bot lists, cart re-price, book_order, public search) uses
`available` (SQL) or `is_available` (a loaded row), so a change shows on the next message.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MenuItem, ShopOpeningHours
from app.slots.engine import IST, ist_now, slot_datetime_utc

StockMode = Literal["1h", "tomorrow", "until", "manual", "in_stock"]
FALLBACK_OPENING = time(6)   # "tomorrow" for a shop without opening hours


def _now(now_utc: datetime | None) -> datetime:
    return (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite gives timestamps back without a zone; they are stored as UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def is_available(item: MenuItem, now_utc: datetime | None = None) -> bool:
    if not item.is_active or item.out_of_stock_manual:
        return False
    until = as_utc(item.out_of_stock_until)
    return until is None or until <= _now(now_utc)


def available(now_utc: datetime | None = None):
    """SQL condition matching is_available."""
    return and_(
        MenuItem.is_active.is_(True),
        MenuItem.out_of_stock_manual.is_(False),
        or_(MenuItem.out_of_stock_until.is_(None), MenuItem.out_of_stock_until <= _now(now_utc)),
    )


def in_stock(item: MenuItem, now_utc: datetime | None = None) -> bool:
    """Stock only, whether or not the item is active."""
    until = as_utc(item.out_of_stock_until)
    return not item.out_of_stock_manual and (until is None or until <= _now(now_utc))


def _clock(dt_ist: datetime) -> str:
    return f"{dt_ist.hour % 12 or 12}:{dt_ist.minute:02d} {'AM' if dt_ist.hour < 12 else 'PM'}"


def back_at(item: MenuItem, now_utc: datetime | None = None) -> datetime | None:
    if in_stock(item, now_utc) or item.out_of_stock_manual:
        return None
    return as_utc(item.out_of_stock_until)


def stock_label(item: MenuItem, now_utc: datetime | None = None) -> str | None:
    """For the dashboard: None when in stock."""
    if in_stock(item, now_utc):
        return None
    if item.out_of_stock_manual:
        return "Off until you turn on"
    back = as_utc(item.out_of_stock_until).astimezone(IST)
    today = ist_now(_now(now_utc)).date()
    if back.date() == today:
        return f"Back at {_clock(back)}"
    if back.date() == today + timedelta(days=1):
        return "Back tomorrow"
    return f"Back on {back.strftime('%a')} {back.day} {back.strftime('%b')}"


async def next_opening(db: AsyncSession, shop_id: uuid.UUID, now_utc: datetime | None = None) -> datetime:
    """The shop's first opening time on a later IST day; 06:00 IST tomorrow if it has no hours."""
    today = ist_now(_now(now_utc)).date()
    rows = (await db.execute(
        select(ShopOpeningHours.weekday, ShopOpeningHours.opens_at).where(ShopOpeningHours.shop_id == shop_id)
    )).all()
    for offset in range(1, 8):
        day = today + timedelta(days=offset)
        opens = sorted(t for weekday, t in rows if weekday == day.weekday())
        if opens:
            return slot_datetime_utc(day, opens[0])
    return slot_datetime_utc(today + timedelta(days=1), FALLBACK_OPENING)


@dataclass(frozen=True)
class StockState:
    until: datetime | None
    manual: bool


class BadStockTime(ValueError):
    """mode "until" without a time in the future."""


async def stock_state(db: AsyncSession, shop_id: uuid.UUID, mode: StockMode, until: datetime | None,
                      now_utc: datetime | None = None) -> StockState:
    now = _now(now_utc)
    if mode == "in_stock":
        return StockState(None, False)
    if mode == "manual":
        return StockState(None, True)
    if mode == "1h":
        return StockState(now + timedelta(hours=1), False)
    if mode == "tomorrow":
        return StockState(await next_opening(db, shop_id, now), False)
    if until is None:
        raise BadStockTime("send \"until\" with mode \"until\"")
    until = (until.replace(tzinfo=IST) if until.tzinfo is None else until).astimezone(timezone.utc)
    if until <= now:
        raise BadStockTime("\"until\" must be in the future")
    return StockState(until, False)


def describe(until: datetime | None, manual: bool) -> str:
    """History text for a stock state."""
    if manual:
        return "off until turned on"
    if until is None:
        return "in stock"
    return "off until " + as_utc(until).astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
