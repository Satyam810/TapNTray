from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.models import AuditLog, Order, Staff, OrderItem
from app.api.deps import get_current_staff
from pydantic import BaseModel
from datetime import datetime
from uuid import UUID

router = APIRouter(prefix="/audit-log", tags=["Audit Log"])

class AuditLogResponse(BaseModel):
    id: UUID
    order_id: UUID
    order_ref: str
    staff_username: str | None
    action: str
    created_at: datetime
    amount: float
    items_summary: str

    class Config:
        from_attributes = True

@router.get("", response_model=list[AuditLogResponse])
async def get_audit_log(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns audit log entries for orders belonging to the authenticated staff's shop.
    Ordered most recent first, with total amount and items summary.
    """
    stmt = (
        select(AuditLog)
        .join(Order, AuditLog.order_id == Order.id)
        .where(Order.shop_id == staff.shop_id)
        .options(
            selectinload(AuditLog.staff),
            selectinload(AuditLog.order).selectinload(Order.order_items).selectinload(OrderItem.menu_item)
        )
        .order_by(AuditLog.created_at.desc())
        .limit(100)
    )
    res = await db.execute(stmt)
    logs = res.scalars().all()

    return [
        AuditLogResponse(
            id=log.id,
            order_id=log.order_id,
            order_ref=str(log.order_id)[-6:].upper(),
            staff_username=log.staff.username if log.staff else None,
            action=log.action,
            created_at=log.created_at,
            amount=sum(float(item.price_at_order_time) * item.qty for item in log.order.order_items) if log.order else 0.0,
            items_summary=", ".join(f"{item.qty}x {item.menu_item.name}" for item in log.order.order_items) if log.order else ""
        )
        for log in logs
    ]

