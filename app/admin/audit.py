"""
The admin audit trail: every admin write adds one audit_log row saying who (admin_id), what
(action, entity_type, entity_id, shop_id) and the changed fields before and after, as JSON.
Added to the caller's transaction, so a change and its audit row are saved together. No commit.
Never pass a password or token in old/new.
"""
import json
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AdminUser, AuditLog


def _plain(value):
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, (uuid.UUID, Enum)):
        return str(value.value if isinstance(value, Enum) else value)
    return str(value)


def as_json(values: dict | None) -> str | None:
    return None if values is None else json.dumps(values, default=_plain, ensure_ascii=False, sort_keys=True)


def changes(obj, values: dict) -> tuple[dict, dict]:
    """(old, new) for the fields of `values` that differ from obj's current attributes."""
    old, new = {}, {}
    for field, value in values.items():
        current = getattr(obj, field)
        if (None if current is None else _plain(current)) != (None if value is None else _plain(value)):
            old[field], new[field] = current, value
    return old, new


def record(db: AsyncSession, admin: AdminUser | None, action: str, *, entity_type: str, entity_id=None,
           shop_id: uuid.UUID | None = None, old: dict | None = None, new: dict | None = None,
           order_id: uuid.UUID | None = None) -> AuditLog:
    row = AuditLog(
        id=uuid.uuid4(),
        order_id=order_id,
        staff_id=None,
        admin_id=admin.id if admin is not None else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        shop_id=shop_id,
        old_value=as_json(old),
        new_value=as_json(new),
        # Microseconds, so two changes in the same second keep their order in the viewer
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row
