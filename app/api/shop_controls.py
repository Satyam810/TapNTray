"""
Vendor one-tap controls (docs/plans/pickup-slots-v2.md, section 5.1). The shop is always the
staff member's own shop (staff.shop_id); there is no shop id in the request to tamper with.
"""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, StrictBool, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_staff
from app.core.database import get_db
from app.core.events import manager
from app.models import Shop, Staff
from app.shops import controls
from app.slots.availability import asap, shop_lead, slots_for_today

router = APIRouter(prefix="/shop/controls", tags=["Shop controls"])


class LimitTap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delta: Literal[-1, 1]


class AutoAcceptTap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class OnlineTap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open: StrictBool


class BusyTap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    add: Literal[5, 10] | None = None
    reset: Literal[True] | None = None

    @model_validator(mode="after")
    def exactly_one(self):
        if (self.add is None) == (self.reset is None):
            raise ValueError('send either {"add": 5 | 10} or {"reset": true}')
        return self


async def _view(db: AsyncSession, shop: Shop | None) -> dict:
    if shop is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found for the current staff")
    first = asap(await slots_for_today(db, shop, None, datetime.now(timezone.utc)))
    return {
        "online_open": shop.is_accepting_orders,
        "auto_accept": shop.auto_accept_enabled,
        "max_orders_per_slot": shop.max_orders_per_slot,
        "prep_lead_minutes": shop.prep_lead_minutes,
        "busy_extra_minutes": shop.busy_extra_minutes,
        "effective_lead_minutes": shop_lead(shop),
        "next_asap": first.slot.start.strftime("%H:%M") if first else None,
    }


async def _done(db: AsyncSession, shop: Shop | None) -> dict:
    await db.commit()
    if shop is not None:
        manager.notify(shop.id, "refresh")
    return await _view(db, shop)


@router.get("")
async def get_controls(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    return await _view(db, await db.get(Shop, staff.shop_id))


@router.post("/limit")
async def tap_limit(body: LimitTap, staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    return await _done(db, await controls.change_limit(db, staff.shop_id, body.delta))


@router.post("/auto-accept")
async def tap_auto_accept(body: AutoAcceptTap, staff: Staff = Depends(get_current_staff),
                          db: AsyncSession = Depends(get_db)):
    return await _done(db, await controls.set_auto_accept(db, staff.shop_id, body.enabled))


@router.post("/online")
async def tap_online(body: OnlineTap, staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    return await _done(db, await controls.set_online(db, staff.shop_id, body.open))


@router.post("/busy")
async def tap_busy(body: BusyTap, staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    if body.reset:
        shop = await controls.reset_busy(db, staff.shop_id)
    else:
        shop = await controls.add_busy_minutes(db, staff.shop_id, body.add)
    return await _done(db, shop)
