from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime, timedelta

from app.core.database import get_db
from app.models import Shop, Staff, Order, OrderItem, OrderStatus
from app.api.deps import get_current_staff

router = APIRouter(prefix="/shop", tags=["Shop"])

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
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns real-time analytics data including revenue, order volume,
    and status distributions for the authenticated staff's shop.
    """
    # 1. Fetch counts by status
    status_stmt = (
        select(Order.status, func.count(Order.id))
        .where(Order.shop_id == staff.shop_id)
        .group_by(Order.status)
    )
    status_res = await db.execute(status_stmt)
    status_counts = {status.value: count for status, count in status_res.all()}

    # Ensure all statuses have a count
    for os in OrderStatus:
        if os.value not in status_counts:
            status_counts[os.value] = 0

    # 2. Fetch total revenue (sum of item_total for paid/completed/fulfilled orders)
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
    rev_res = await db.execute(rev_stmt)
    total_revenue = float(rev_res.scalar() or 0.0)

    # 3. Daily order volume for the last 7 days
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
        "status_counts": status_counts,
        "total_revenue": total_revenue,
        "total_orders": sum(status_counts.values()),
        "daily_volume": {
            "labels": daily_labels,
            "counts": daily_counts
        }
    }
