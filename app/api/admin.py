import uuid
import pyotp
import json
import logging
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, status, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.security import verify_password_async, get_password_hash_async, create_access_token
from app.core.rate_limiter import enforce_and_record_login_attempt, clear_login_attempt, check_admin_login_anomaly_alert
from app.models import Shop, SubArea, Staff, Order, OrderStatus, OrderItem, AuditLog, AdminUser, MenuItem, ShopOpeningHours
from app.api.deps import get_current_super_admin
from app.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    VerifyPinRequest,
    CreateShopRequest,
    UpdateShopRequest,
    CreateStaffRequest,
    ResetStaffPasswordRequest,
    CreateAdminAccountRequest,
    AdminShopResponse,
    AdminStaffResponse,
    PlatformAnalyticsResponse,
    ToggleAllShopsRequest,
)

logger = logging.getLogger("app.api.admin")
router = APIRouter(prefix="/admin", tags=["Admin"])
IST = ZoneInfo("Asia/Kolkata")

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

# ── Outlets & Food Courts Management ───────────────────────

async def shops_with_hours(db: AsyncSession, shop_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Shops that have opening hours; the others are closed for online orders."""
    if not shop_ids:
        return set()
    rows = await db.execute(
        select(ShopOpeningHours.shop_id).where(ShopOpeningHours.shop_id.in_(shop_ids)).distinct()
    )
    return set(rows.scalars())


@router.get("/shops", response_model=list[AdminShopResponse])
async def list_admin_shops(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    List all outlets on campus with status, order count, and revenue metrics.
    """
    stmt = select(Shop).options(selectinload(Shop.sub_area))
    shops = (await db.execute(stmt)).scalars().all()
    with_hours = await shops_with_hours(db, [shop.id for shop in shops])

    result = []
    PAID_STATUSES = [OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up, OrderStatus.abandoned]

    for shop in shops:
        # Calculate total orders
        count_stmt = select(func.count(Order.id)).where(Order.shop_id == shop.id)
        order_count = (await db.execute(count_stmt)).scalar() or 0

        # Calculate total revenue
        rev_stmt = (
            select(func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
            .select_from(Order)
            .join(OrderItem, OrderItem.order_id == Order.id)
            .where(Order.shop_id == shop.id, Order.status.in_(PAID_STATUSES))
        )
        total_rev = Decimal(str((await db.execute(rev_stmt)).scalar() or "0.00"))

        result.append(AdminShopResponse(
            id=shop.id,
            name=shop.name,
            sub_area_id=shop.sub_area_id,
            sub_area_name=shop.sub_area.name if shop.sub_area else "Unassigned",
            razorpay_account_id=shop.razorpay_account_id,
            is_active=shop.is_active,
            is_accepting_orders=shop.is_accepting_orders,
            hours_configured=shop.id in with_hours,
            total_orders_count=order_count,
            total_revenue=total_rev,
            created_at=shop.created_at
        ))

    return result

@router.post("/shops", response_model=AdminShopResponse)
async def create_admin_shop(
    payload: CreateShopRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Create a new shop/outlet assigned to a Sub-Area.
    """
    sub_area = await db.get(SubArea, payload.sub_area_id) if payload.sub_area_id else None

    new_shop = Shop(
        name=payload.name,
        sub_area_id=payload.sub_area_id,
        razorpay_account_id=payload.razorpay_account_id,
        is_active=True,
        is_accepting_orders=True
    )
    db.add(new_shop)

    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"shop_created:{payload.name}"
    )
    db.add(audit)

    await db.commit()
    await db.refresh(new_shop)

    return AdminShopResponse(
        id=new_shop.id,
        name=new_shop.name,
        sub_area_id=new_shop.sub_area_id,
        sub_area_name=sub_area.name if sub_area else "Unassigned",
        razorpay_account_id=new_shop.razorpay_account_id,
        is_active=new_shop.is_active,
        is_accepting_orders=new_shop.is_accepting_orders,
        total_orders_count=0,
        total_revenue=Decimal("0.00"),
        created_at=new_shop.created_at
    )

@router.post("/shops/{shop_id}/toggle-status")
async def toggle_admin_shop_status(
    shop_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Master Emergency Toggle: Open/Pause order acceptance across any outlet.
    """
    shop = await db.get(Shop, shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    shop.is_accepting_orders = not shop.is_accepting_orders

    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"shop_toggled:{shop.name}:{shop.is_accepting_orders}"
    )
    db.add(audit)

    await db.commit()
    return {"status": "ok", "is_accepting_orders": shop.is_accepting_orders}

@router.post("/shops/toggle-all-status")
async def toggle_all_shops_status(
    payload: ToggleAllShopsRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Global Emergency Circuit Breaker (Kill Switch).
    Pauses or enables order acceptance across ALL campus outlets simultaneously.
    """
    shops = (await db.execute(select(Shop))).scalars().all()
    for s in shops:
        s.is_accepting_orders = payload.is_accepting_orders

    status_str = "ENABLED_ALL" if payload.is_accepting_orders else "EMERGENCY_PAUSED_ALL"
    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"global_circuit_breaker:{status_str}:{admin.username}"
    )
    db.add(audit)
    await db.commit()

    return {
        "status": "ok",
        "is_accepting_orders": payload.is_accepting_orders,
        "detail": f"All campus outlets set to {'ACCEPTING ORDERS' if payload.is_accepting_orders else 'EMERGENCY PAUSED'}"
    }

@router.put("/shops/{shop_id}", response_model=AdminShopResponse)
async def update_admin_shop(
    shop_id: uuid.UUID,
    payload: UpdateShopRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Update shop details (name, sub-area, Razorpay merchant account ID).
    """
    shop = (await db.execute(select(Shop).where(Shop.id == shop_id).options(selectinload(Shop.sub_area)))).scalar_one_or_none()
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    if payload.name is not None:
        shop.name = payload.name
    if payload.sub_area_id is not None:
        shop.sub_area_id = payload.sub_area_id
    if payload.razorpay_account_id is not None:
        shop.razorpay_account_id = payload.razorpay_account_id
    if payload.is_active is not None:
        shop.is_active = payload.is_active
    if payload.is_accepting_orders is not None:
        shop.is_accepting_orders = payload.is_accepting_orders

    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"shop_updated:{shop.name}"
    )
    db.add(audit)

    await db.commit()
    await db.refresh(shop)

    with_hours = await shops_with_hours(db, [shop.id])
    return AdminShopResponse(
        id=shop.id,
        name=shop.name,
        sub_area_id=shop.sub_area_id,
        sub_area_name=shop.sub_area.name if shop.sub_area else "Unassigned",
        razorpay_account_id=shop.razorpay_account_id,
        is_active=shop.is_active,
        is_accepting_orders=shop.is_accepting_orders,
        hours_configured=shop.id in with_hours,
        total_orders_count=0,
        total_revenue=Decimal("0.00"),
        created_at=shop.created_at
    )

# ── Staff Accounts Management ─────────────────────────────

@router.get("/staff", response_model=list[AdminStaffResponse])
async def list_admin_staff(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    List all vendor staff accounts mapped to their outlets.
    """
    stmt = select(Staff).options(selectinload(Staff.shop))
    staff_list = (await db.execute(stmt)).scalars().all()

    return [
        AdminStaffResponse(
            id=s.id,
            username=s.username,
            shop_id=s.shop_id,
            shop_name=s.shop.name if s.shop else "Unassigned",
            created_at=s.created_at
        )
        for s in staff_list
    ]

@router.post("/staff", response_model=AdminStaffResponse)
async def create_admin_staff(
    payload: CreateStaffRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Create a new vendor staff login linked to a shop.
    """
    shop = await db.get(Shop, payload.shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    existing = (await db.execute(select(Staff).where(Staff.username == payload.username))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Username already exists")

    new_staff = Staff(
        username=payload.username,
        password_hash=await get_password_hash_async(payload.password),
        shop_id=payload.shop_id
    )
    db.add(new_staff)

    audit = AuditLog(
        order_id=None,
        staff_id=None,
        action=f"staff_created:{payload.username}:{shop.name}"
    )
    db.add(audit)

    await db.commit()

    return AdminStaffResponse(
        id=new_staff.id,
        username=new_staff.username,
        shop_id=new_staff.shop_id,
        shop_name=shop.name,
        created_at=new_staff.created_at
    )

@router.post("/staff/{staff_id}/reset-password")
async def reset_staff_password(
    staff_id: uuid.UUID,
    payload: ResetStaffPasswordRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Reset vendor staff password (requires Master Security PIN + TOTP 2FA validation).
    """
    if not await verify_password_async(payload.master_pin, admin.master_pin_hash):
        raise HTTPException(status_code=403, detail="Invalid Master Security PIN!")

    if not await verify_totp_or_recovery_code(admin, payload.totp_code):
        raise HTTPException(status_code=403, detail="Invalid 6-digit TOTP code!")

    staff = await db.get(Staff, staff_id)
    if not staff:
        raise HTTPException(status_code=404, detail="Staff account not found")

    staff.password_hash = await get_password_hash_async(payload.new_password)

    audit = AuditLog(
        order_id=None,
        staff_id=staff.id,
        action=f"staff_password_reset:{staff.username}"
    )
    db.add(audit)

    await db.commit()
    return {"status": "ok", "detail": f"Password for staff '{staff.username}' reset successfully"}

# ── Platform Master Analytics & Audit ─────────────────────

@router.get("/analytics", response_model=PlatformAnalyticsResponse)
async def get_platform_analytics(
    time_range: str = "all",
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    System-wide platform analytics across all campus outlets.
    Supports time_range filtering in IST (today, week, month, all).
    """
    PAID_STATUSES = [OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up, OrderStatus.abandoned]
    now_ist = datetime.now(IST)

    # Determine date filter
    start_filter = None
    if time_range == "today":
        start_filter = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    elif time_range == "week":
        start_filter = (now_ist - timedelta(days=now_ist.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    elif time_range == "month":
        start_filter = now_ist.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # Base order filter
    order_conditions = [Order.status.in_(PAID_STATUSES)]
    if start_filter:
        order_conditions.append(Order.created_at >= start_filter)

    # Total revenue
    rev_stmt = (
        select(func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
        .select_from(Order)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(*order_conditions)
    )
    total_revenue = Decimal(str((await db.execute(rev_stmt)).scalar() or "0.00"))

    # Total orders count
    count_conds = [Order.created_at >= start_filter] if start_filter else []
    orders_count_stmt = select(func.count(Order.id)).where(*count_conds) if count_conds else select(func.count(Order.id))
    total_orders = (await db.execute(orders_count_stmt)).scalar() or 0

    # Active & Total shops
    active_shops_stmt = select(func.count(Shop.id)).where(Shop.is_active == True)
    active_shops = (await db.execute(active_shops_stmt)).scalar() or 0

    total_shops_stmt = select(func.count(Shop.id))
    total_shops = (await db.execute(total_shops_stmt)).scalar() or 0

    # Revenue by shop
    shops = (await db.execute(select(Shop))).scalars().all()
    rev_by_shop = []
    for s in shops:
        shop_conds = [Order.shop_id == s.id, Order.status.in_(PAID_STATUSES)]
        if start_filter:
            shop_conds.append(Order.created_at >= start_filter)

        s_rev_stmt = (
            select(func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
            .select_from(Order)
            .join(OrderItem, OrderItem.order_id == Order.id)
            .where(*shop_conds)
        )
        s_rev = Decimal(str((await db.execute(s_rev_stmt)).scalar() or "0.00"))
        rev_by_shop.append({
            "shop_id": str(s.id),
            "shop_name": s.name,
            "revenue": float(s_rev)
        })

    # Orders by status breakdown
    status_stmt = select(Order.status, func.count(Order.id)).where(*count_conds).group_by(Order.status) if count_conds else select(Order.status, func.count(Order.id)).group_by(Order.status)
    status_rows = (await db.execute(status_stmt)).all()
    status_dict = {row[0].value: row[1] for row in status_rows}

    # Average Order Value (AOV)
    aov = (total_revenue / Decimal(str(total_orders))) if total_orders > 0 else Decimal("0.00")

    # Order Velocity (orders placed in last 15 minutes)
    fifteen_mins_ago = datetime.now(timezone.utc) - timedelta(minutes=15)
    velocity_stmt = select(func.count(Order.id)).where(Order.created_at >= fifteen_mins_ago)
    recent_velocity = (await db.execute(velocity_stmt)).scalar() or 0

    return PlatformAnalyticsResponse(
        total_platform_revenue=total_revenue,
        total_orders_placed=total_orders,
        active_shops_count=active_shops,
        total_shops_count=total_shops,
        average_order_value=aov,
        recent_orders_velocity=recent_velocity,
        revenue_by_shop=rev_by_shop,
        orders_by_status=status_dict
    )

@router.get("/analytics/export")
async def export_analytics_csv(
    time_range: str = "all",
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Export platform analytics report as CSV.
    """
    analytics = await get_platform_analytics(time_range=time_range, db=db, admin=admin)
    
    csv_lines = ["Shop Name,Revenue (INR)\n"]
    for item in analytics.revenue_by_shop:
        csv_lines.append(f'"{item["shop_name"]}",{item["revenue"]:.2f}\n')
    
    csv_lines.append("\nOrder Status,Count\n")
    for status_name, count in analytics.orders_by_status.items():
        csv_lines.append(f'"{status_name}",{count}\n')

    csv_data = "".join(csv_lines)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=tapntray_analytics_{time_range}.csv"}
    )

@router.get("/menu-items")
async def list_all_menu_items(
    search: str | None = None,
    shop_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Cross-outlet menu inspector.
    Allows Super Admin to inspect item stock status across all food court shops, or filter by specific shop_id.
    """
    stmt = select(MenuItem).options(selectinload(MenuItem.shop))
    if shop_id:
        stmt = stmt.where(MenuItem.shop_id == shop_id)
    if search:
        stmt = stmt.where(MenuItem.name.ilike(f"%{search}%"))
    
    items = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(item.id),
            "name": item.name,
            "description": f"Prep time: {item.prep_time_minutes or 10} mins",
            "price": float(item.current_price),
            "is_available": item.is_active,
            "category_name": "Menu Item",
            "shop_name": item.shop.name if item.shop else "Unassigned",
            "shop_id": str(item.shop_id) if item.shop_id else None
        }
        for item in items
    ]

@router.post("/menu-items/{item_id}/toggle-availability")
async def toggle_menu_item_availability(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Super Admin stock override to toggle a menu item available / sold out.
    """
    item = await db.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found")
    
    item.is_active = not item.is_active
    await db.commit()
    return {"status": "ok", "is_available": item.is_active, "name": item.name}

@router.get("/audit-logs")
async def list_admin_audit_logs(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    List recent administrative & outlet audit logs.
    """
    stmt = (
        select(AuditLog)
        .options(selectinload(AuditLog.staff), selectinload(AuditLog.order))
        .order_by(AuditLog.created_at.desc())
        .limit(100)
    )
    logs = (await db.execute(stmt)).scalars().all()

    return [
        {
            "id": str(entry.id),
            "action": entry.action,
            "staff_username": entry.staff.username if entry.staff else "System/Admin",
            "order_id": str(entry.order_id) if entry.order_id else None,
            "created_at": entry.created_at.isoformat()
        }
        for entry in logs
    ]

@router.get("/audit-logs/export")
async def export_audit_logs_csv(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Export system audit logs as CSV.
    """
    logs = await list_admin_audit_logs(db=db, admin=admin)
    
    csv_lines = ["Log ID,Action,Actor,Order ID,Timestamp (UTC)\n"]
    for row in logs:
        csv_lines.append(f'"{row["id"]}","{row["action"]}","{row["staff_username"]}","{row["order_id"] or ""}","{row["created_at"]}"\n')

    csv_data = "".join(csv_lines)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=tapntray_audit_logs.csv"}
    )
