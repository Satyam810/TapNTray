from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Optional, Tuple

from app.core.database import get_db
from app.models import Shop, Staff, Order, OrderItem, OrderStatus
from app.api.deps import get_current_staff

router = APIRouter(prefix="/shop", tags=["Shop"])

IST = ZoneInfo("Asia/Kolkata")

def get_analytics_date_bounds(range_type: str) -> Tuple[Optional[datetime], Optional[datetime], Optional[datetime], Optional[datetime]]:
    """
    Returns UTC datetime boundaries (current_start, current_end, prev_start, prev_end)
    based on India Standard Time (IST, Asia/Kolkata).
    """
    if range_type == "all":
        return None, None, None, None

    now_ist = datetime.now(IST)
    today_start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)

    if range_type == "today":
        current_start_ist = today_start_ist
        current_end_ist = now_ist
        prev_start_ist = today_start_ist - timedelta(days=1)
        prev_end_ist = today_start_ist
    elif range_type == "week":
        # Monday of current week
        weekday = now_ist.weekday()
        week_start_ist = today_start_ist - timedelta(days=weekday)
        current_start_ist = week_start_ist
        current_end_ist = now_ist
        prev_start_ist = week_start_ist - timedelta(weeks=1)
        prev_end_ist = week_start_ist
    elif range_type == "month":
        month_start_ist = today_start_ist.replace(day=1)
        current_start_ist = month_start_ist
        current_end_ist = now_ist
        if month_start_ist.month == 1:
            prev_start_ist = month_start_ist.replace(year=month_start_ist.year - 1, month=12)
        else:
            prev_start_ist = month_start_ist.replace(month=month_start_ist.month - 1)
        prev_end_ist = month_start_ist
    else:
        return None, None, None, None

    return (
        current_start_ist.astimezone(timezone.utc),
        current_end_ist.astimezone(timezone.utc),
        prev_start_ist.astimezone(timezone.utc),
        prev_end_ist.astimezone(timezone.utc)
    )

@router.get("/status")
async def get_shop_status(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns the current shop status for the authenticated staff member.
    Used by the dashboard to display the shop name and accepting-orders toggle state.
    """
    shop = await db.get(Shop, staff.shop_id)
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found for the current staff"
        )
    return {
        "shop_id": str(shop.id),
        "name": shop.name,
        "is_accepting_orders": shop.is_accepting_orders
    }

@router.post("/toggle-accepting-orders")
async def toggle_accepting_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Flips the authenticated staff's own shop is_accepting_orders status.
    Returns the updated boolean status.
    """
    shop = await db.get(Shop, staff.shop_id)
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found for the current staff"
        )
        
    shop.is_accepting_orders = not shop.is_accepting_orders
    await db.commit()
    
    return {
        "shop_id": str(shop.id),
        "name": shop.name,
        "is_accepting_orders": shop.is_accepting_orders
    }

@router.get("/analytics")
async def get_shop_analytics(
    range_type: str = Query("today", alias="range", pattern="^(today|week|month|all)$"),
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns real-time analytics data scoped by time range (today, week, month, all)
    with IST timezone boundaries and period-over-period comparison deltas.
    """
    c_start, c_end, p_start, p_end = get_analytics_date_bounds(range_type)

    # 1. Fetch current status counts
    status_stmt = select(Order.status, func.count(Order.id)).where(Order.shop_id == staff.shop_id)
    if c_start:
        status_stmt = status_stmt.where(Order.created_at >= c_start)
    status_stmt = status_stmt.group_by(Order.status)

    status_res = await db.execute(status_stmt)
    status_counts = {status.value: count for status, count in status_res.all()}

    # Ensure all statuses have a count
    for os in OrderStatus:
        if os.value not in status_counts:
            status_counts[os.value] = 0

    total_orders = sum(status_counts.values())

    # 2. Fetch current total revenue
    paid_statuses = [
        OrderStatus.confirmed,
        OrderStatus.preparing,
        OrderStatus.ready,
        OrderStatus.picked_up,
        OrderStatus.abandoned
    ]
    rev_stmt = (
        select(func.sum(OrderItem.qty * OrderItem.price_at_order_time))
        .join(Order)
        .where(
            Order.shop_id == staff.shop_id,
            Order.status.in_(paid_statuses)
        )
    )
    if c_start:
        rev_stmt = rev_stmt.where(Order.created_at >= c_start)

    rev_res = await db.execute(rev_stmt)
    total_revenue = float(rev_res.scalar() or 0.0)

    # 3. Calculate comparison deltas vs previous period
    revenue_change: Optional[float] = None
    orders_change: Optional[int] = None

    if p_start and p_end:
        # Previous period orders
        p_orders_stmt = select(func.count(Order.id)).where(
            Order.shop_id == staff.shop_id,
            Order.created_at >= p_start,
            Order.created_at < p_end
        )
        prev_orders = (await db.execute(p_orders_stmt)).scalar() or 0
        orders_change = total_orders - prev_orders

        # Previous period revenue
        p_rev_stmt = (
            select(func.sum(OrderItem.qty * OrderItem.price_at_order_time))
            .join(Order)
            .where(
                Order.shop_id == staff.shop_id,
                Order.status.in_(paid_statuses),
                Order.created_at >= p_start,
                Order.created_at < p_end
            )
        )
        prev_revenue = float((await db.execute(p_rev_stmt)).scalar() or 0.0)
        revenue_change = round(total_revenue - prev_revenue, 2)

    # 4. Daily order volume for the last 7 days (rolling view, IST-aligned)
    seven_days_ago = datetime.utcnow() - timedelta(days=7)
    daily_stmt = (
        select(func.date(Order.created_at), func.count(Order.id))
        .where(
            Order.shop_id == staff.shop_id,
            Order.created_at >= seven_days_ago
        )
        .group_by(func.date(Order.created_at))
        .order_by(func.date(Order.created_at).asc())
    )
    daily_res = await db.execute(daily_stmt)
    daily_data = {str(dt): count for dt, count in daily_res.all()}

    daily_labels = []
    daily_counts = []
    for i in range(6, -1, -1):
        dt = (datetime.utcnow() - timedelta(days=i)).date()
        dt_str = str(dt)
        daily_labels.append(dt.strftime("%b %d"))
        daily_counts.append(daily_data.get(dt_str, 0))

    return {
        "range": range_type,
        "timezone": "Asia/Kolkata",
        "status_counts": status_counts,
        "total_revenue": total_revenue,
        "total_orders": total_orders,
        "revenue_change": revenue_change,
        "orders_change": orders_change,
        "daily_volume": {
            "labels": daily_labels,
            "counts": daily_counts
        }
    }
