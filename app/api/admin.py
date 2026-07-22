import uuid
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import verify_password, get_password_hash, create_access_token
from app.models import Shop, FoodCourt, Staff, Order, OrderStatus, OrderItem, AuditLog, AdminUser
from app.api.deps import get_current_super_admin
from app.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    VerifyPinRequest,
    CreateShopRequest,
    UpdateShopRequest,
    CreateStaffRequest,
    ResetStaffPasswordRequest,
    AdminShopResponse,
    AdminStaffResponse,
    PlatformAnalyticsResponse,
)

router = APIRouter(prefix="/admin", tags=["Admin"])
IST = ZoneInfo("Asia/Kolkata")

# ── Brute Force Rate Limiter ──────────────────────────────
FAILED_LOGIN_ATTEMPTS: dict[str, list[datetime]] = {}
FAILED_PIN_ATTEMPTS: dict[str, list[datetime]] = {}
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_WINDOW_MINUTES = 15

def check_rate_limit(ip_address: str, attempts_dict: dict[str, list[datetime]], action_name: str):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=LOCKOUT_WINDOW_MINUTES)
    recent_attempts = [t for t in attempts_dict.get(ip_address, []) if t > cutoff]
    attempts_dict[ip_address] = recent_attempts
    
    if len(recent_attempts) >= MAX_FAILED_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed {action_name} attempts. Access locked for 15 minutes."
        )

def record_failed_attempt(ip_address: str, attempts_dict: dict[str, list[datetime]]):
    now = datetime.now(timezone.utc)
    if ip_address not in attempts_dict:
        attempts_dict[ip_address] = []
    attempts_dict[ip_address].append(now)

def clear_failed_attempts(ip_address: str, attempts_dict: dict[str, list[datetime]]):
    attempts_dict.pop(ip_address, None)

# ── Auth & Security ───────────────────────────────────────

@router.post("/login", response_model=AdminTokenResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Super Admin login returning JWT with admin role claims.
    Includes 5-attempt brute-force lockout protection per IP.
    """
    client_ip = request.client.host if request.client else "unknown"
    check_rate_limit(client_ip, FAILED_LOGIN_ATTEMPTS, "login")

    stmt = select(AdminUser).where(AdminUser.username == payload.username)
    admin = (await db.execute(stmt)).scalar_one_or_none()

    if not admin or not verify_password(payload.password, admin.password_hash):
        record_failed_attempt(client_ip, FAILED_LOGIN_ATTEMPTS)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect admin username or password"
        )

    clear_failed_attempts(client_ip, FAILED_LOGIN_ATTEMPTS)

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
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Validates Master Security PIN for sensitive operations.
    Includes 5-attempt brute-force lockout protection per IP.
    """
    client_ip = request.client.host if request.client else "unknown"
    check_rate_limit(client_ip, FAILED_PIN_ATTEMPTS, "Master PIN")

    if not verify_password(payload.master_pin, admin.master_pin_hash):
        record_failed_attempt(client_ip, FAILED_PIN_ATTEMPTS)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Master Security PIN!"
        )

    clear_failed_attempts(client_ip, FAILED_PIN_ATTEMPTS)
    return {"status": "ok", "valid": True}

# ── Outlets & Food Courts Management ───────────────────────

@router.get("/shops", response_model=list[AdminShopResponse])
async def list_admin_shops(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    List all outlets on campus with status, order count, and revenue metrics.
    """
    stmt = select(Shop).options(selectinload(Shop.food_court))
    shops = (await db.execute(stmt)).scalars().all()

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
            food_court_id=shop.food_court_id,
            food_court_name=shop.food_court.name if shop.food_court else "Unassigned",
            razorpay_account_id=shop.razorpay_account_id,
            is_active=shop.is_active,
            is_accepting_orders=shop.is_accepting_orders,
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
    Create a new shop/outlet assigned to a Food Court.
    """
    food_court = await db.get(FoodCourt, payload.food_court_id)
    if not food_court:
        raise HTTPException(status_code=404, detail="Food Court not found")

    new_shop = Shop(
        name=payload.name,
        food_court_id=payload.food_court_id,
        razorpay_account_id=payload.razorpay_account_id,
        is_active=True,
        is_accepting_orders=True
    )
    db.add(new_shop)
    await db.commit()
    await db.refresh(new_shop)

    return AdminShopResponse(
        id=new_shop.id,
        name=new_shop.name,
        food_court_id=new_shop.food_court_id,
        food_court_name=food_court.name,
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
    await db.commit()
    return {"status": "ok", "is_accepting_orders": shop.is_accepting_orders}

@router.put("/shops/{shop_id}", response_model=AdminShopResponse)
async def update_admin_shop(
    shop_id: uuid.UUID,
    payload: UpdateShopRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    Update shop details (name, food court, Razorpay merchant account ID).
    """
    shop = (await db.execute(select(Shop).where(Shop.id == shop_id).options(selectinload(Shop.food_court)))).scalar_one_or_none()
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    if payload.name is not None:
        shop.name = payload.name
    if payload.food_court_id is not None:
        shop.food_court_id = payload.food_court_id
    if payload.razorpay_account_id is not None:
        shop.razorpay_account_id = payload.razorpay_account_id
    if payload.is_active is not None:
        shop.is_active = payload.is_active
    if payload.is_accepting_orders is not None:
        shop.is_accepting_orders = payload.is_accepting_orders

    await db.commit()
    await db.refresh(shop)

    return AdminShopResponse(
        id=shop.id,
        name=shop.name,
        food_court_id=shop.food_court_id,
        food_court_name=shop.food_court.name if shop.food_court else "Unassigned",
        razorpay_account_id=shop.razorpay_account_id,
        is_active=shop.is_active,
        is_accepting_orders=shop.is_accepting_orders,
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
        password_hash=get_password_hash(payload.password),
        shop_id=payload.shop_id
    )
    db.add(new_staff)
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
    Reset vendor staff password (requires Master Security PIN).
    """
    if not verify_password(payload.master_pin, admin.master_pin_hash):
        raise HTTPException(status_code=403, detail="Invalid Master Security PIN!")

    staff = await db.get(Staff, staff_id)
    if not staff:
        raise HTTPException(status_code=404, detail="Staff account not found")

    staff.password_hash = get_password_hash(payload.new_password)
    await db.commit()
    return {"status": "ok", "detail": f"Password for staff '{staff.username}' reset successfully"}

# ── Platform Master Analytics & Audit ─────────────────────

@router.get("/analytics", response_model=PlatformAnalyticsResponse)
async def get_platform_analytics(
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_super_admin)
):
    """
    System-wide platform analytics across all campus outlets.
    """
    PAID_STATUSES = [OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up, OrderStatus.abandoned]

    # Total revenue
    rev_stmt = (
        select(func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
        .select_from(Order)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(Order.status.in_(PAID_STATUSES))
    )
    total_revenue = Decimal(str((await db.execute(rev_stmt)).scalar() or "0.00"))

    # Total orders count
    orders_count_stmt = select(func.count(Order.id))
    total_orders = (await db.execute(orders_count_stmt)).scalar() or 0

    # Active shops
    active_shops_stmt = select(func.count(Shop.id)).where(Shop.is_active == True)
    active_shops = (await db.execute(active_shops_stmt)).scalar() or 0

    total_shops_stmt = select(func.count(Shop.id))
    total_shops = (await db.execute(total_shops_stmt)).scalar() or 0

    # Revenue by shop
    shops = (await db.execute(select(Shop))).scalars().all()
    rev_by_shop = []
    for s in shops:
        s_rev_stmt = (
            select(func.coalesce(func.sum(OrderItem.qty * OrderItem.price_at_order_time), 0))
            .select_from(Order)
            .join(OrderItem, OrderItem.order_id == Order.id)
            .where(Order.shop_id == s.id, Order.status.in_(PAID_STATUSES))
        )
        s_rev = Decimal(str((await db.execute(s_rev_stmt)).scalar() or "0.00"))
        rev_by_shop.append({
            "shop_id": str(s.id),
            "shop_name": s.name,
            "revenue": float(s_rev)
        })

    # Orders by status breakdown
    status_stmt = select(Order.status, func.count(Order.id)).group_by(Order.status)
    status_rows = (await db.execute(status_stmt)).all()
    status_dict = {row[0].value: row[1] for row in status_rows}

    return PlatformAnalyticsResponse(
        total_platform_revenue=total_revenue,
        total_orders_placed=total_orders,
        active_shops_count=active_shops,
        total_shops_count=total_shops,
        revenue_by_shop=rev_by_shop,
        orders_by_status=status_dict
    )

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
            "id": str(l.id),
            "action": l.action,
            "staff_username": l.staff.username if l.staff else "System/Admin",
            "order_id": str(l.order_id) if l.order_id else None,
            "created_at": l.created_at.isoformat()
        }
        for l in logs
    ]
