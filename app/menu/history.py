"""
Menu change history (menu_change_log): one row per changed field, added to the caller's
transaction so a change and its history row are saved together. No commit here.
"""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category, MenuChange, MenuItem


def as_text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def record(db: AsyncSession, *, shop_id: uuid.UUID, staff_id: uuid.UUID | None, field: str, old, new,
           item: MenuItem | None = None, category: Category | None = None, subject: str | None = None) -> bool:
    """Adds a history row if the value really changed. Returns whether it did."""
    old_text, new_text = as_text(old), as_text(new)
    if old_text == new_text:
        return False
    db.add(MenuChange(
        id=uuid.uuid4(),
        shop_id=shop_id,
        menu_item_id=item.id if item is not None else None,
        category_id=category.id if category is not None else None,
        staff_id=staff_id,
        subject=(subject or (item.name if item is not None else category.name))[:100],
        field=field,
        old_value=old_text,
        new_value=new_text,
    ))
    return True
