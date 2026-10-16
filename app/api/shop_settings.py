"""
Vendor shop settings (docs/plans/vendor-dashboard-api.md section 3): slot length, prep time,
pickup instructions, opening hours and peak-hour limits. Several ranges on one weekday are
breaks; the slot engine builds slots inside each range only (app/slots/engine.generate_slots).
Hours and rules are replaced as a whole. Always the staff member's own shop.
"""
from datetime import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_staff
from app.bot.messages import PICKUP_INSTRUCTIONS_MAX
from app.core.database import get_db
from app.core.events import manager
from app.models import Shop, ShopCapacityRule, ShopOpeningHours, Staff

router = APIRouter(prefix="/shop/settings", tags=["Shop settings"])

Weekday = Annotated[int, Field(ge=0, le=6)]   # 0 = Monday


def _whole_minute(value: time) -> time:
    if value.second or value.microsecond or value.tzinfo:
        raise ValueError("use HH:MM")
    return value


class OpeningRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weekday: Weekday
    opens_at: time
    closes_at: time

    _minutes = field_validator("opens_at", "closes_at")(_whole_minute)

    @model_validator(mode="after")
    def closes_after_opening(self):
        if self.closes_at <= self.opens_at:
            raise ValueError("closes_at must be after opens_at")
        return self


class CapacityRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weekday: Weekday | None = None   # None = every day
    starts_at: time
    ends_at: time
    max_orders: int = Field(ge=0, le=200)

    _minutes = field_validator("starts_at", "ends_at")(_whole_minute)

    @model_validator(mode="after")
    def ends_after_start(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class ShopSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_length_minutes: Literal[10, 15, 20, 30]
    prep_lead_minutes: int = Field(ge=0, le=120)
    # One line under "Paid ✓" in WhatsApp (app/bot/messages.py)
    pickup_instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=PICKUP_INSTRUCTIONS_MAX)
    ] | None = None
    opening_hours: list[OpeningRange] = Field(max_length=70)
    capacity_rules: list[CapacityRuleIn] = Field(default_factory=list, max_length=50)

    @field_validator("pickup_instructions")
    @classmethod
    def one_line(cls, value):
        return " ".join(value.split()) if value else None

    @model_validator(mode="after")
    def no_overlapping_hours(self):
        by_day: dict[int, list[OpeningRange]] = {}
        for r in self.opening_hours:
            by_day.setdefault(r.weekday, []).append(r)
        for day, ranges in by_day.items():
            ranges.sort(key=lambda r: r.opens_at)
            for before, after in zip(ranges, ranges[1:]):
                if after.opens_at < before.closes_at:
                    raise ValueError(f"opening hours overlap on weekday {day}")
        return self


def _hhmm(t: time) -> str:
    return t.strftime("%H:%M")


async def _view(db: AsyncSession, shop: Shop) -> dict:
    hours = (await db.execute(
        select(ShopOpeningHours).where(ShopOpeningHours.shop_id == shop.id)
        .order_by(ShopOpeningHours.weekday, ShopOpeningHours.opens_at)
    )).scalars().all()
    rules = (await db.execute(
        select(ShopCapacityRule).where(ShopCapacityRule.shop_id == shop.id)
        .order_by(ShopCapacityRule.weekday, ShopCapacityRule.starts_at)
    )).scalars().all()
    return {
        "hours_configured": bool(hours),
        "slot_length_minutes": shop.slot_length_minutes,
        "prep_lead_minutes": shop.prep_lead_minutes,
        "pickup_instructions": shop.pickup_instructions,
        "opening_hours": [{"weekday": h.weekday, "opens_at": _hhmm(h.opens_at), "closes_at": _hhmm(h.closes_at)}
                          for h in hours],
        "capacity_rules": [{"id": str(r.id), "weekday": r.weekday, "starts_at": _hhmm(r.starts_at),
                            "ends_at": _hhmm(r.ends_at), "max_orders": r.max_orders} for r in rules],
    }


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found for the current staff")


@router.get("")
async def get_settings(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    shop = await db.get(Shop, staff.shop_id)
    if shop is None:
        raise _not_found()
    return await _view(db, shop)


@router.put("")
async def put_settings(body: ShopSettings, staff: Staff = Depends(get_current_staff),
                       db: AsyncSession = Depends(get_db)):
    """
    Saves everything at once. A weekday without ranges is closed; an empty `opening_hours` list
    closes the shop for online orders (hours_configured false).
    """
    # Lock the shop row so two saves at the same moment replace the hours one after the other
    shop = (await db.execute(
        select(Shop).where(Shop.id == staff.shop_id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if shop is None:
        raise _not_found()
    shop.slot_length_minutes = body.slot_length_minutes
    shop.prep_lead_minutes = body.prep_lead_minutes
    shop.pickup_instructions = body.pickup_instructions

    await db.execute(delete(ShopOpeningHours).where(ShopOpeningHours.shop_id == shop.id))
    await db.execute(delete(ShopCapacityRule).where(ShopCapacityRule.shop_id == shop.id))
    db.add_all([ShopOpeningHours(shop_id=shop.id, weekday=r.weekday, opens_at=r.opens_at, closes_at=r.closes_at)
                for r in body.opening_hours])
    db.add_all([ShopCapacityRule(shop_id=shop.id, weekday=r.weekday, starts_at=r.starts_at, ends_at=r.ends_at,
                                 max_orders=r.max_orders) for r in body.capacity_rules])
    await db.commit()
    manager.notify(shop.id, "refresh")
    return await _view(db, shop)
