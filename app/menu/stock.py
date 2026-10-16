"""
"Out of stock today" without a job. A stock day runs from 06:00 IST to the next 06:00 IST;
marking an item stores the current stock day in menu_items.out_of_stock_on, and the item is sold
again as soon as the stock day changes. Nothing has to run at 06:00, so a missed job can't leave
items hidden all day. Every place that decides whether an item can be ordered (bot lists, the
cart re-price, book_order) uses `sellable` / `is_sellable`, so a change shows on the next message.
"""
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, or_

from app.models import MenuItem
from app.slots.engine import ist_now

STOCK_RESETS_AT = time(6)


def stock_day(now_utc: datetime | None = None) -> date:
    """The IST date whose 06:00 most recently passed (02:00 on the 17th is still the 16th)."""
    now = ist_now(now_utc or datetime.now(timezone.utc))
    return (now - timedelta(hours=STOCK_RESETS_AT.hour, minutes=STOCK_RESETS_AT.minute)).date()


def out_of_stock_today(item: MenuItem, now_utc: datetime | None = None) -> bool:
    return item.out_of_stock_on is not None and item.out_of_stock_on == stock_day(now_utc)


def is_sellable(item: MenuItem, now_utc: datetime | None = None) -> bool:
    return bool(item.is_active) and not out_of_stock_today(item, now_utc)


def sellable(now_utc: datetime | None = None):
    """SQL condition: active and not marked out of stock for the current stock day."""
    return and_(
        MenuItem.is_active.is_(True),
        or_(MenuItem.out_of_stock_on.is_(None), MenuItem.out_of_stock_on != stock_day(now_utc)),
    )
