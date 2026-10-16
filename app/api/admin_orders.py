"""
Admin: order support (docs/plans/admin-panel.md, "Orders"). Find an order by number (+ IST date)
or phone, see its timeline, cancel it, or refund it. Phones are always masked.

Failed refunds (status failed, after 5 attempts) can be retried, which moves the row back to
pending and runs the same execute_refund (it first asks Razorpay for a refund with our reference,
so it can't pay twice), or marked as paid back by hand with a note (status manual).

Cancel goes through cancel_by_vendor (transition_order, full refund for a paid order). Refund uses
start_refund: one claim per Razorpay payment, so a second click finds the existing claim and never
calls Razorpay again. Only the request that made the claim runs it.
"""
import logging
import uuid
from typing import Annotated
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.admin import audit
from app.api.deps import get_current_super_admin
from app.bot import messages, templates
from app.core.database import get_db
from app.core.logging_utils import mask_phone
from app.core.phone import phone_variants
from app.models import AdminUser, AuditLog, MenuItem, Order, OrderItem, OrderStatus, PaymentRefund, Shop, Staff
from app.orders.refunds import execute_refund, refund_loss_paise, start_refund
from app.orders.vendor_actions import after_vendor_cancel, cancel_by_vendor, order_ref
from app.services.whatsapp import send_order_whatsapp
from app.slots.engine import IST

logger = logging.getLogger("app.api.admin_orders")
router = APIRouter(prefix="/admin/orders", tags=["Admin orders"])
refunds_router = APIRouter(prefix="/admin/refunds", tags=["Admin orders"])

PAID = {OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up,
        OrderStatus.abandoned, OrderStatus.scheduled}
REFUNDABLE = {OrderStatus.cancelled, OrderStatus.abandoned}


def _total(order: Order) -> str:
    total = sum((i.price_at_order_time * i.qty for i in order.order_items), 0)
    return f"{order.checkout_amount if order.checkout_amount is not None else total:.2f}"


def _row(order: Order, shop_name: str | None) -> dict:
    return {
        "id": str(order.id),
        "order_number": order.order_number,
        "shop_id": str(order.shop_id),
        "shop_name": shop_name,
        "status": order.status.value,
        "is_paid": order.paid_at is not None or order.status in PAID,
        "total_amount": _total(order),
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "pickup_time": (order.ready_by or order.pickup_time).isoformat() if (order.ready_by or order.pickup_time) else None,
        "phone_masked": mask_phone(order.phone_number),
    }


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


@router.get("")
async def find_orders(q: str = Query("", max_length=20), date_: date | None = Query(None, alias="date"),
                      shop_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    """q of up to 5 digits = order number on `date` (IST, default today); 6+ digits = phone."""
    digits = "".join(ch for ch in q if ch.isdigit())
    stmt = select(Order, Shop.name).join(Shop, Shop.id == Order.shop_id).options(selectinload(Order.order_items))
    if shop_id:
        stmt = stmt.where(Order.shop_id == shop_id)
    if digits and len(digits) <= 5:
        start, end = _day_bounds(date_ or datetime.now(IST).date())
        stmt = stmt.where(Order.order_number == int(digits), Order.created_at >= start, Order.created_at < end)
    elif len(digits) >= 10:
        stmt = stmt.where(Order.phone_number.in_(phone_variants(digits[-10:])))
    elif len(digits) >= 6:
        stmt = stmt.where(Order.phone_number.like(f"%{digits}"))
    else:
        start, end = _day_bounds(date_ or datetime.now(IST).date())
        stmt = stmt.where(Order.created_at >= start, Order.created_at < end)
    rows = (await db.execute(stmt.order_by(Order.created_at.desc()).limit(50))).all()
    return [_row(order, shop_name) for order, shop_name in rows]


async def _order_or_404(db: AsyncSession, order_id: uuid.UUID) -> Order:
    order = (await db.execute(
        select(Order).where(Order.id == order_id).options(selectinload(Order.order_items))
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.get("/{order_id}")
async def order_detail(order_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    order = await _order_or_404(db, order_id)
    shop = await db.get(Shop, order.shop_id)
    items = (await db.execute(
        select(OrderItem, MenuItem.name).outerjoin(MenuItem, MenuItem.id == OrderItem.menu_item_id)
        .where(OrderItem.order_id == order.id))).all()
    timeline = (await db.execute(
        select(AuditLog, Staff.username, AdminUser.username)
        .outerjoin(Staff, Staff.id == AuditLog.staff_id).outerjoin(AdminUser, AdminUser.id == AuditLog.admin_id)
        .where(AuditLog.order_id == order.id).order_by(AuditLog.created_at, AuditLog.id))).all()
    refunds = (await db.execute(
        select(PaymentRefund).where(PaymentRefund.order_id == order.id).order_by(PaymentRefund.created_at)
    )).scalars().all()
    return {
        "order": _row(order, shop.name if shop else None),
        "phone_masked": mask_phone(order.phone_number),
        "items": [{"name": name or "Item", "variant": i.variant_name, "qty": i.qty,
                   "price": f"{i.price_at_order_time:.2f}"} for i, name in items],
        "timeline": [{"created_at": log.created_at.isoformat() if log.created_at else None, "action": log.action,
                      "staff_username": staff_name, "admin_username": admin_name,
                      "old_value": log.old_value, "new_value": log.new_value}
                     for log, staff_name, admin_name in timeline],
        "refunds": [{"amount": f"{r.amount:.2f}", "status": r.status, "reason": r.reason,
                     "razorpay_refund_id": r.razorpay_refund_id,
                     "created_at": r.created_at.isoformat() if r.created_at else None} for r in refunds],
    }


@router.post("/{order_id}/cancel")
async def cancel_order(order_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    order = await _order_or_404(db, order_id)
    old_status = order.status.value
    result = await cancel_by_vendor(db, order.id, staff_id=None, now_utc=datetime.now(timezone.utc), by_admin=True)
    if result is None:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This order can't be cancelled now")
    audit.record(db, admin, "order_cancelled", entity_type="order", entity_id=order.id, shop_id=order.shop_id,
                 order_id=order.id, old={"status": old_status},
                 new={"status": "cancelled", "refund": "full" if result.was_paid else "none"})
    await db.commit()
    await after_vendor_cancel(db, result)
    return {"status": "cancelled", "was_paid": result.was_paid, "refund_status": result.refund_status}


@router.post("/{order_id}/refund")
async def refund_order(order_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    """Full refund of a cancelled or not-collected order's payment. A second call returns the same refund."""
    order = await _order_or_404(db, order_id)
    if order.status not in REFUNDABLE:
        raise HTTPException(status_code=409, detail="Only a cancelled or not-collected order can be refunded")
    if not order.razorpay_payment_id or not order.checkout_amount:
        raise HTTPException(status_code=409, detail="This order has no payment to refund")
    payment_id = order.razorpay_payment_id
    claim = await start_refund(db, order_id=order.id, payment_id=payment_id,
                               amount=order.checkout_amount, reason="admin_cancelled")
    if claim is None:
        await db.rollback()
        existing = (await db.execute(select(PaymentRefund).where(
            PaymentRefund.razorpay_payment_id == payment_id))).scalar_one()
        return {"status": existing.status, "already_refunded": True, "amount": f"{existing.amount:.2f}"}
    audit.record(db, admin, "refund_started", entity_type="refund", entity_id=claim.id, shop_id=order.shop_id,
                 order_id=order.id, new={"amount": order.checkout_amount, "status": order.status.value})
    await db.commit()
    outcome = await execute_refund(db, claim.id)
    if outcome.became_processed:
        order = await _order_or_404(db, order_id)
        try:
            await send_order_whatsapp(order, messages.refund_started(order_ref(order), outcome.amount,
                                                                     outcome.razorpay_refund_id),
                                      templates.refund(order_ref(order), outcome.amount, outcome.razorpay_refund_id))
        except Exception as err:   # the refund went through; only the message failed
            logger.error(f"Refund {claim.id} processed but the student message failed: {err}")
    return {"status": outcome.status, "already_refunded": False, "amount": f"{outcome.amount:.2f}"}


# ── failed refunds ──

class ManualIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


async def _refund_or_404(db: AsyncSession, refund_id: uuid.UUID) -> PaymentRefund:
    row = (await db.execute(select(PaymentRefund).where(PaymentRefund.id == refund_id)
                            .execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Refund not found")
    return row


async def _from_failed(db: AsyncSession, refund_id: uuid.UUID, **values) -> bool:
    """Moves a failed refund on, only if it is still failed (two clicks: one wins)."""
    moved = (await db.execute(
        update(PaymentRefund).where(PaymentRefund.id == refund_id, PaymentRefund.status == "failed")
        .values(updated_at=datetime.now(timezone.utc), **values).returning(PaymentRefund.id)
    )).scalar_one_or_none()
    return moved is not None


@refunds_router.post("/{refund_id}/retry")
async def retry_refund(refund_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    row = await _refund_or_404(db, refund_id)
    if not await _from_failed(db, refund_id, status="pending", attempts=0, last_error=None):
        await db.rollback()
        row = await _refund_or_404(db, refund_id)
        return {"status": row.status, "retried": False}
    order = await db.get(Order, row.order_id)
    audit.record(db, admin, "refund_retried", entity_type="refund", entity_id=refund_id, shop_id=order.shop_id,
                 order_id=row.order_id, old={"status": "failed"}, new={"status": "pending"})
    await db.commit()
    outcome = await execute_refund(db, refund_id)
    if outcome.became_processed:
        order = await _order_or_404(db, outcome.order_id)
        try:
            await send_order_whatsapp(order, messages.refund_started(order_ref(order), outcome.amount,
                                                                     outcome.razorpay_refund_id),
                                      templates.refund(order_ref(order), outcome.amount, outcome.razorpay_refund_id))
        except Exception as err:   # the refund went through; only the message failed
            logger.error(f"Refund {refund_id} processed but the student message failed: {err}")
    return {"status": outcome.status, "retried": True}


@refunds_router.post("/{refund_id}/manual")
async def mark_refund_manual(refund_id: uuid.UUID, payload: ManualIn, db: AsyncSession = Depends(get_db),
                             admin: AdminUser = Depends(get_current_super_admin)):
    """Only a failed refund: a pending one may still go through at Razorpay, which would pay twice."""
    row = await _refund_or_404(db, refund_id)
    order = await db.get(Order, row.order_id)
    lost = await refund_loss_paise(db, row.amount, order)
    if not await _from_failed(db, refund_id, status="manual", last_error=None, gateway_fee_lost_paise=lost):
        await db.rollback()
        raise HTTPException(status_code=409, detail="Only a failed refund can be marked as paid by hand")
    audit.record(db, admin, "refund_marked_manual", entity_type="refund", entity_id=refund_id, shop_id=order.shop_id,
                 order_id=row.order_id, old={"status": "failed"},
                 new={"status": "manual", "amount": row.amount, "note": payload.note})
    await db.commit()
    return {"status": "manual"}
