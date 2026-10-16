"""
Admin: vendor logins (docs/plans/admin-panel.md, "Vendor logins").

Passwords are generated here, returned once in the response and never logged or audited (the
audit row says only that a password was set). A disabled login (is_active = false) can't sign
in, and its existing tokens stop working on the next request (app/api/deps.get_current_staff).
"""
import re
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.api.admin import client_ip_of, verify_totp_or_recovery_code
from app.api.deps import get_current_super_admin
from app.core.database import get_db
from app.core.events import manager
from app.core.rate_limiter import clear_login_attempt, enforce_and_record_login_attempt
from app.core.security import get_password_hash_async, verify_password_async
from app.models import AdminUser, Shop, Staff

router = APIRouter(prefix="/admin", tags=["Admin vendors"])

USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")


def new_password() -> str:
    """16 URL-safe characters (96 bits)."""
    return secrets.token_urlsafe(12)


class StaffCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    shop_id: uuid.UUID

    @field_validator("username")
    @classmethod
    def plain_username(cls, value: str) -> str:
        value = value.strip().lower()
        if not USERNAME.match(value):
            raise ValueError("3-40 characters: letters, digits, dot, dash or underscore")
        return value


class ResetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    master_pin: str = Field(min_length=4, max_length=10)
    totp_code: str = Field(min_length=6, max_length=16)


class ActiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


def _out(staff: Staff, shop_name: str | None) -> dict:
    return {"id": str(staff.id), "username": staff.username, "shop_id": str(staff.shop_id), "shop_name": shop_name,
            "is_active": staff.is_active, "created_at": staff.created_at.isoformat() if staff.created_at else None}


async def _staff_or_404(db: AsyncSession, staff_id: uuid.UUID) -> Staff:
    staff = await db.get(Staff, staff_id)
    if staff is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor login not found")
    return staff


@router.get("/staff")
async def list_staff(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    rows = (await db.execute(
        select(Staff, Shop.name).join(Shop, Shop.id == Staff.shop_id).order_by(Shop.name, Staff.username)
    )).all()
    return [_out(staff, shop_name) for staff, shop_name in rows]


@router.post("/staff", status_code=status.HTTP_201_CREATED)
async def create_staff(payload: StaffCreate, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    shop = await db.get(Shop, payload.shop_id)
    if shop is None:
        raise HTTPException(status_code=404, detail="Shop not found")
    if await db.scalar(select(Staff.id).where(func.lower(Staff.username) == payload.username)):
        raise HTTPException(status_code=409, detail="That username is already used")
    password = new_password()
    staff = Staff(id=uuid.uuid4(), username=payload.username, shop_id=shop.id,
                  password_hash=await get_password_hash_async(password))
    db.add(staff)
    audit.record(db, admin, "staff_created", entity_type="staff", entity_id=staff.id, shop_id=shop.id,
                 new={"username": staff.username, "password": "set"})
    await db.commit()
    return {**_out(staff, shop.name), "password": password}


@router.post("/staff/{staff_id}/reset-password")
async def reset_staff_password(staff_id: uuid.UUID, payload: ResetIn, request: Request,
                               db: AsyncSession = Depends(get_db),
                               admin: AdminUser = Depends(get_current_super_admin)):
    """Needs the admin's master PIN and a current TOTP code; same lockout as /admin/verify-pin."""
    attempts = await enforce_and_record_login_attempt(
        db=db, client_ip=client_ip_of(request), username=admin.username, endpoint="/admin/verify-pin",
        action_name="Master PIN", max_attempts=5, window_minutes=15,
    )
    pin_ok = await verify_password_async(payload.master_pin, admin.master_pin_hash)
    if not pin_ok or not await verify_totp_or_recovery_code(admin, payload.totp_code):
        raise HTTPException(status_code=403, detail="Wrong master PIN or code")
    await clear_login_attempt(db, attempts)

    staff = await _staff_or_404(db, staff_id)
    password = new_password()
    staff.password_hash = await get_password_hash_async(password)
    audit.record(db, admin, "staff_password_reset", entity_type="staff", entity_id=staff.id, shop_id=staff.shop_id,
                 new={"password": "reset"})
    await db.commit()
    return {"id": str(staff.id), "username": staff.username, "password": password}


@router.post("/staff/{staff_id}/active")
async def set_staff_active(staff_id: uuid.UUID, payload: ActiveIn, db: AsyncSession = Depends(get_db),
                           admin: AdminUser = Depends(get_current_super_admin)):
    staff = await _staff_or_404(db, staff_id)
    if staff.is_active != payload.active:
        audit.record(db, admin, "staff_enabled" if payload.active else "staff_disabled", entity_type="staff",
                     entity_id=staff.id, shop_id=staff.shop_id, old={"is_active": staff.is_active},
                     new={"is_active": payload.active})
        staff.is_active = payload.active
        await db.commit()
        # Open dashboards of a disabled login reconnect and get 401
        manager.notify(staff.shop_id, "refresh")
    shop = await db.get(Shop, staff.shop_id)
    return _out(staff, shop.name if shop else None)
