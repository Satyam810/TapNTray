"""
Super admin sign-in and admin accounts. The admin panel's other routes are in app/api/admin_*.py
(docs/plans/admin-panel.md).
"""
import pyotp
import json
import logging
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.database import get_db
from app.core.security import verify_password_async, get_password_hash_async, create_access_token
from app.core.rate_limiter import enforce_and_record_login_attempt, clear_login_attempt, check_admin_login_anomaly_alert
from app.models import AuditLog, AdminUser
from app.api.deps import get_current_super_admin
from app.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    VerifyPinRequest,
    CreateAdminAccountRequest,
)

logger = logging.getLogger("app.api.admin")
router = APIRouter(prefix="/admin", tags=["Admin"])

async def verify_totp_or_recovery_code(admin: AdminUser, code: str) -> bool:
    """
    Validates a 6-digit TOTP code against admin.totp_secret using pyotp (with 1-window drift tolerance),
    or checks against single-use emergency recovery code hashes stored in recovery_codes_hash.
    """
    code_clean = code.strip()
    
    # 1. Check TOTP Code
    if admin.totp_secret:
        totp = pyotp.TOTP(admin.totp_secret)
        if totp.verify(code_clean, valid_window=1):
            return True

    # 2. Check Emergency Recovery Code
    if admin.recovery_codes_hash:
        try:
            hashes = json.loads(admin.recovery_codes_hash)
            matched_index = None
            for idx, h in enumerate(hashes):
                if await verify_password_async(code_clean, h):
                    matched_index = idx
                    break
            if matched_index is not None:
                # Consume single-use recovery code
                hashes.pop(matched_index)
                admin.recovery_codes_hash = json.dumps(hashes)
                logger.info(f"Consumed single-use recovery code for admin '{admin.username}'. Remaining: {len(hashes)}")
                return True
        except Exception as e:
            logger.error(f"Error checking recovery codes: {e}")

    return False

def client_ip_of(request: Request) -> str:
    return request.client.host if request.client else "unknown"

# ── Auth & Security ───────────────────────────────────────

@router.post("/login", response_model=AdminTokenResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Super Admin login returning JWT with admin role claims.
    Requires Super Admin Password AND valid 6-digit TOTP 2FA code (or emergency recovery code).
    Includes persistent DB-backed lockout protection per IP address and per username.
    """
    client_ip = client_ip_of(request)
    attempts = await enforce_and_record_login_attempt(
        db=db,
        client_ip=client_ip,
        username=payload.username,
        endpoint="/admin/login",
        action_name="admin login",
        max_attempts=settings.ADMIN_LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        window_minutes=settings.ADMIN_LOGIN_RATE_LIMIT_WINDOW_MINUTES
    )

    stmt = select(AdminUser).where(AdminUser.username == payload.username)
    admin = (await db.execute(stmt)).scalar_one_or_none()

    is_password_valid = bool(admin) and await verify_password_async(payload.password, admin.password_hash)
    is_totp_valid = is_password_valid and await verify_totp_or_recovery_code(admin, payload.totp_code)

    if not is_password_valid or not is_totp_valid:
        # Check anomaly alerting threshold (3+ failed logins in 1h)
        await check_admin_login_anomaly_alert(db, client_ip, payload.username)

        # Audit log for failed login attempt
        failed_audit = AuditLog(
            order_id=None,
            staff_id=None,
            action=f"admin_login_failed:{payload.username}:{client_ip}"
        )
        db.add(failed_audit)
        await db.commit()

        # One generic message: never reveal whether the password or the TOTP code was wrong
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )

    # Successful login: drop this attempt so only failures count toward the lockout
    await clear_login_attempt(db, attempts)

    # Log successful admin login (also saves any consumed recovery code state)
    success_audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"admin_login_success:{admin.username}:{client_ip}"
    )
    db.add(success_audit)
    await db.commit()

    token_data = {
        "admin_id": str(admin.id),
        "is_admin": True,
        "role": admin.role
    }
    
    token = create_access_token(token_data, expires_delta=timedelta(hours=12))
    return AdminTokenResponse(access_token=token, token_type="bearer")

@router.get("/me")
async def admin_me(admin: AdminUser = Depends(get_current_super_admin)):
    """Who is signed in: the admin sidebar's user row and the Overview greeting."""
    return {"username": admin.username}

@router.post("/verify-pin")
async def verify_admin_pin(
    payload: VerifyPinRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Validates Master Security PIN and TOTP code for sensitive operations. Both are required.
    Includes persistent DB-backed lockout protection per IP address and per admin username.
    """
    if not payload.totp_code or not payload.totp_code.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="TOTP code is required."
        )

    attempts = await enforce_and_record_login_attempt(
        db=db,
        client_ip=client_ip_of(request),
        username=admin.username,
        endpoint="/admin/verify-pin",
        action_name="Master PIN",
        max_attempts=5,
        window_minutes=15
    )

    is_pin_valid = await verify_password_async(payload.master_pin, admin.master_pin_hash)
    is_totp_valid = is_pin_valid and await verify_totp_or_recovery_code(admin, payload.totp_code)

    if not is_pin_valid or not is_totp_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Master Security PIN or TOTP code!"
        )

    # Persist any consumed recovery code, and drop this attempt so only failures count
    await clear_login_attempt(db, attempts)

    return {"status": "ok", "valid": True}

@router.post("/accounts", response_model=dict)
async def create_admin_account(
    payload: CreateAdminAccountRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Creates a new Super Admin account.
    Requires Master Security PIN + TOTP validation from the authenticated admin.
    """
    # 1. Validate authorizing admin's Master PIN + TOTP code
    if not await verify_password_async(payload.auth_master_pin, admin.master_pin_hash):
        raise HTTPException(status_code=403, detail="Invalid Master Security PIN!")

    if not await verify_totp_or_recovery_code(admin, payload.auth_totp_code):
        raise HTTPException(status_code=403, detail="Invalid 6-digit TOTP code!")

    # 2. Check if username exists
    existing = (await db.execute(select(AdminUser).where(AdminUser.username == payload.username))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Admin username already exists!")

    # 3. Generate TOTP secret & 3 emergency recovery codes for new admin
    new_totp_secret = pyotp.random_base32()
    import secrets
    raw_recovery_codes = [secrets.token_hex(4).upper() for _ in range(3)]
    hashed_recovery_codes = [await get_password_hash_async(c) for c in raw_recovery_codes]

    new_admin = AdminUser(
        username=payload.username,
        password_hash=await get_password_hash_async(payload.password),
        master_pin_hash=await get_password_hash_async(payload.master_pin),
        totp_secret=new_totp_secret,
        recovery_codes_hash=json.dumps(hashed_recovery_codes),
        admin_phone=payload.admin_phone,
        role="super_admin"
    )
    db.add(new_admin)

    # 4. Audit Log
    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"admin_account_created:{payload.username}"
    )
    db.add(audit)
    await db.commit()

    return {
        "status": "ok",
        "detail": f"Admin account '{payload.username}' created successfully.",
        "totp_secret": new_totp_secret,
        "emergency_recovery_codes": raw_recovery_codes
    }
