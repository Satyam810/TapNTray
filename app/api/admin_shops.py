"""
Admin: shops and opening hours (docs/plans/admin-panel.md, "Shops" and "Hours").

- status: onboarded (everyone sees it in the bot), demo (only DEMO_TEST_PHONES), hidden (nobody).
  is_active is kept equal to status != 'hidden' so older filters keep working.
- trial_ends_on: last day of the shop's free trial (null = no trial); Overview lists trials ending soon.
  The plan, commission and subscription are set under Earnings (app/api/admin_billing.py).
- razorpay_account_id is only stored; Route payouts stay off while RAZORPAY_ROUTE_ENABLED is false.
- Hours: one template (ranges minus breaks, on the chosen weekdays) applied to many shops in one
  transaction. Days not chosen are left alone.
Every write adds an audit row (app/admin/audit.py).
"""
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import delete, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.api.deps import get_current_super_admin
from app.billing.plans import today_ist
from app.api.shop_reports import PAID_STATUSES
from app.api.shop_settings import _view as settings_view, _whole_minute
from app.core.database import get_db
from app.core.events import manager
from app.bot.messages import time_label
from app.models import AdminUser, Area, Order, OrderItem, Shop, ShopOpeningHours, Staff, SubArea
from app.slots.availability import open_shop_ids
from app.slots.engine import ist_now, windows_for_day

router = APIRouter(prefix="/admin", tags=["Admin shops"])

ShopStatus = Literal["onboarded", "demo", "hidden"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
LINKED_ACCOUNT = re.compile(r"^acc_[A-Za-z0-9]{14}$")
DAY_MINUTES = 24 * 60


def _linked_account(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not LINKED_ACCOUNT.match(value):
        raise ValueError("Razorpay linked account ids look like acc_ followed by 14 letters or digits")
    return value


class ShopCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    sub_area_id: uuid.UUID
    status: ShopStatus = "demo"
    razorpay_account_id: str | None = None
    trial_ends_on: date | None = None

    _account = field_validator("razorpay_account_id")(_linked_account)


class ShopPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    sub_area_id: uuid.UUID | None = None
    status: ShopStatus | None = None
    razorpay_account_id: str | None = None
    trial_ends_on: date | None = None
    is_accepting_orders: bool | None = None

    _account = field_validator("razorpay_account_id")(_linked_account)


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opens_at: time
    closes_at: time

    _minutes = field_validator("opens_at", "closes_at")(_whole_minute)

    @model_validator(mode="after")
    def closes_after_opening(self):
        if self.closes_at <= self.opens_at:
            raise ValueError("closing time must be after opening time")
        return self


class Break(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starts_at: time
    ends_at: time

    _minutes = field_validator("starts_at", "ends_at")(_whole_minute)

    @model_validator(mode="after")
    def ends_after_start(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("a break must end after it starts")
        return self


class HoursTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shop_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1, max_length=7)
    ranges: list[Window] = Field(default_factory=list, max_length=10)
    breaks: list[Break] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def no_overlapping_ranges(self):
        ranges = sorted(self.ranges, key=lambda r: r.opens_at)
        for before, after in zip(ranges, ranges[1:]):
            if after.opens_at < before.closes_at:
                raise ValueError("opening ranges overlap")
        if self.ranges and not windows(self):
            raise ValueError("the breaks cover all the opening hours")
        return self


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _time(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


def windows(template: HoursTemplate) -> list[tuple[time, time]]:
    """The opening ranges with the breaks cut out, sorted."""
    pieces = [(_minutes(r.opens_at), _minutes(r.closes_at)) for r in template.ranges]
    for b in template.breaks:
        start, end = _minutes(b.starts_at), _minutes(b.ends_at)
        cut = []
        for lo, hi in pieces:
            if end <= lo or start >= hi:
                cut.append((lo, hi))
                continue
            if lo < start:
                cut.append((lo, start))
            if end < hi:
                cut.append((end, hi))
        pieces = cut
    return [(_time(lo), _time(hi)) for lo, hi in sorted(pieces) if hi > lo]


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found")


def _hours_today(rows: list[tuple], weekday: int) -> str | None:
    """Today's IST opening windows as "7:00 AM – 10:00 PM" (several joined with ", "), "Closed today", or None without hours."""
    if not rows:
        return None
    windows = windows_for_day(rows, weekday)
    if not windows:
        return "Closed today"
    return ", ".join(f"{time_label(opens)} – {time_label(closes)}" for opens, closes in windows)


async def _shop_rows(db: AsyncSession, shop_ids: list[uuid.UUID] | None = None) -> list[dict]:
    """Shops with their area, staff count, hours flag and the last 30 days, in a fixed number of queries."""
    stmt = (
        select(Shop, SubArea.name, Area.name)
        .outerjoin(SubArea, SubArea.id == Shop.sub_area_id)
        .outerjoin(Area, Area.id == SubArea.area_id)
        .order_by(Shop.name)
    )
    if shop_ids is not None:
        stmt = stmt.where(Shop.id.in_(shop_ids))
    rows = (await db.execute(stmt)).all()
    ids = [shop.id for shop, _, _ in rows]
    if not ids:
        return []
    hours: dict[uuid.UUID, list[tuple]] = {}
    for shop_id, weekday, opens, closes in (await db.execute(
        select(ShopOpeningHours.shop_id, ShopOpeningHours.weekday, ShopOpeningHours.opens_at,
               ShopOpeningHours.closes_at).where(ShopOpeningHours.shop_id.in_(ids)))).all():
        hours.setdefault(shop_id, []).append((weekday, opens, closes))
    logins: dict[uuid.UUID, list[str]] = {}
    for shop_id, username in (await db.execute(
        select(Staff.shop_id, Staff.username).where(Staff.shop_id.in_(ids), Staff.is_active.is_(True))
        .order_by(Staff.username))).all():
        logins.setdefault(shop_id, []).append(username)
    now = datetime.now(timezone.utc)
    weekday = ist_now(now).weekday()
    # The same test as the bot and the website: online orders on and a pickup time left today
    open_ids = await open_shop_ids(db, [shop for shop, _, _ in rows if shop.status != "hidden"], now)
    since = datetime.now(timezone.utc) - timedelta(days=30)
    sales = {shop_id: (n, total) for shop_id, n, total in (await db.execute(
        select(Order.shop_id, func.count(distinct(Order.id)),
               func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(Order.shop_id.in_(ids), Order.status.in_(PAID_STATUSES), Order.created_at >= since)
        .group_by(Order.shop_id))).all()}
    out = []
    for shop, sub_name, area_name in rows:
        n, total = sales.get(shop.id, (0, 0))
        out.append({
            "id": str(shop.id),
            "name": shop.name,
            "status": shop.status,
            "sub_area_id": str(shop.sub_area_id) if shop.sub_area_id else None,
            "sub_area_name": sub_name,
            "area_name": area_name,
            "plan": shop.plan,
            "razorpay_account_id": shop.razorpay_account_id,
            "trial_ends_on": shop.trial_ends_on.isoformat() if shop.trial_ends_on else None,
            "is_accepting_orders": shop.is_accepting_orders,
            "hours_configured": shop.id in hours,
            "hours_today": _hours_today(hours.get(shop.id, []), weekday),
            "open_now": shop.id in open_ids,
            "staff_count": len(logins.get(shop.id, [])),
            "logins": logins.get(shop.id, []),
            "orders_30d": n,
            "revenue_30d": f"{Decimal(total):.2f}",
            "created_at": shop.created_at.isoformat() if shop.created_at else None,
        })
    return out


async def _one(db: AsyncSession, shop_id: uuid.UUID) -> dict:
    rows = await _shop_rows(db, [shop_id])
    if not rows:
        raise _not_found()
    return rows[0]


@router.get("/shops")
async def list_shops(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    return await _shop_rows(db)


@router.post("/shops", status_code=status.HTTP_201_CREATED)
async def create_shop(payload: ShopCreate, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    if await db.get(SubArea, payload.sub_area_id) is None:
        raise HTTPException(status_code=404, detail="Sub-area not found")
    shop = Shop(id=uuid.uuid4(), name=payload.name, sub_area_id=payload.sub_area_id, status=payload.status,
                is_active=payload.status != "hidden", plan_started_on=today_ist(),
                razorpay_account_id=payload.razorpay_account_id, trial_ends_on=payload.trial_ends_on)
    db.add(shop)
    audit.record(db, admin, "shop_created", entity_type="shop", entity_id=shop.id, shop_id=shop.id,
                 new=payload.model_dump(exclude_none=True))
    await db.commit()
    return await _one(db, shop.id)


@router.patch("/shops/{shop_id}")
async def update_shop(shop_id: uuid.UUID, payload: ShopPatch, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    shop = await db.get(Shop, shop_id)
    if shop is None:
        raise _not_found()
    values = payload.model_dump(exclude_unset=True)
    for required in ("name", "sub_area_id", "status", "is_accepting_orders"):
        if required in values and values[required] is None:
            raise HTTPException(status_code=422, detail=f"{required} can't be empty")
    if values.get("sub_area_id") and await db.get(SubArea, values["sub_area_id"]) is None:
        raise HTTPException(status_code=404, detail="Sub-area not found")
    if "status" in values:
        values["is_active"] = values["status"] != "hidden"
    old, new = audit.changes(shop, values)
    if new:
        for field, value in new.items():
            setattr(shop, field, value)
        audit.record(db, admin, "shop_updated", entity_type="shop", entity_id=shop.id, shop_id=shop.id,
                     old=old, new=new)
        await db.commit()
        manager.notify(shop.id, "refresh")
    return await _one(db, shop.id)


@router.get("/shops/{shop_id}/hours")
async def get_shop_hours(shop_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                         admin: AdminUser = Depends(get_current_super_admin)):
    shop = await db.get(Shop, shop_id)
    if shop is None:
        raise _not_found()
    return await settings_view(db, shop)


DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _hours_text(days: list[int], rows) -> dict:
    """{"Mon": "08:00-14:00, 15:00-20:00", "Sun": "closed"} for the audit trail."""
    by_day: dict[int, list[str]] = {d: [] for d in days}
    for weekday, opens_at, closes_at in rows:
        by_day[weekday].append(f"{opens_at:%H:%M}-{closes_at:%H:%M}")
    return {DAY_NAMES[d]: ", ".join(w) or "closed" for d, w in sorted(by_day.items())}


@router.post("/hours/apply")
async def apply_hours(payload: HoursTemplate, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    """All selected shops or none: an unknown shop id is a 404 and nothing changes."""
    ids = sorted(set(payload.shop_ids))
    days = sorted(set(payload.days))
    # Lock in id order, so two bulk applies over overlapping shops can't deadlock
    shops = (await db.execute(
        select(Shop).where(Shop.id.in_(ids)).order_by(Shop.id).with_for_update()
    )).scalars().all()
    if len(shops) != len(ids):
        await db.rollback()
        raise _not_found()
    new_windows = windows(payload)
    for shop in shops:
        before = (await db.execute(
            select(ShopOpeningHours.weekday, ShopOpeningHours.opens_at, ShopOpeningHours.closes_at)
            .where(ShopOpeningHours.shop_id == shop.id, ShopOpeningHours.weekday.in_(days))
            .order_by(ShopOpeningHours.weekday, ShopOpeningHours.opens_at))).all()
        await db.execute(delete(ShopOpeningHours).where(ShopOpeningHours.shop_id == shop.id,
                                                        ShopOpeningHours.weekday.in_(days)))
        db.add_all([ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=lo, closes_at=hi)
                    for d in days for lo, hi in new_windows])
        audit.record(db, admin, "hours_applied", entity_type="shop", entity_id=shop.id, shop_id=shop.id,
                     old=_hours_text(days, before),
                     new=_hours_text(days, [(d, lo, hi) for d in days for lo, hi in new_windows]))
    await db.commit()
    for shop in shops:
        manager.notify(shop.id, "refresh")
    return {"updated": len(shops), "days": days,
            "windows": [{"opens_at": f"{lo:%H:%M}", "closes_at": f"{hi:%H:%M}"} for lo, hi in new_windows]}
