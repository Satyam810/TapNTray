"""Razorpay payment webhook: POST /webhook/razorpay marks paid orders as confirmed or scheduled."""
import hashlib
import hmac
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot import messages
from app.core.config import settings
from app.core.database import get_db
from app.core.events import manager
from app.models import Order, OrderItem, OrderStatus
from app.orders.transitions import transition_order
from app.services.whatsapp import send_order_whatsapp

logger = logging.getLogger("app.api.razorpay_webhook")

router = APIRouter(prefix="/webhook", tags=["Webhook"])


@router.post("/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Receives, validates HMAC SHA256 signatures against RAZORPAY_WEBHOOK_SECRET,
    and verifies payment link completions.
    """
    signature = request.headers.get("X-Razorpay-Signature")
    if not signature:
        logger.warning("Missing X-Razorpay-Signature header in webhook")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing signature header"
        )

    body_bytes = await request.body()

    computed_signature = hmac.new(
        settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
        body_bytes,
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(computed_signature, signature):
        logger.warning("Invalid Razorpay webhook signature detected")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature"
        )

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload"
        )

    event_type = payload.get("event")
    if event_type not in ("payment_link.paid", "payment.captured"):
        return {"status": "ignored", "reason": f"Event type {event_type} ignored"}

    plink_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("id")
    ref_id = payload.get("payload", {}).get("payment_link", {}).get("entity", {}).get("reference_id")
    pay_order_id = payload.get("payload", {}).get("payment", {}).get("entity", {}).get("notes", {}).get("order_id")

    order = None
    if ref_id:
        try:
            order_uuid = uuid.UUID(ref_id)
            stmt = (
                select(Order)
                .where(Order.id == order_uuid)
                .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
            )
            order = (await db.execute(stmt)).scalar_one_or_none()
        except ValueError:
            pass

    if not order and pay_order_id:
        try:
            order_uuid = uuid.UUID(pay_order_id)
            stmt = (
                select(Order)
                .where(Order.id == order_uuid)
                .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
            )
            order = (await db.execute(stmt)).scalar_one_or_none()
        except ValueError:
            pass

    if not order and plink_id:
        stmt = (
            select(Order)
            .where(Order.razorpay_payment_link_id == plink_id)
            .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
        )
        order = (await db.execute(stmt)).scalar_one_or_none()

    if not order:
        logger.warning(f"No matching order found for Razorpay webhook: plink_id={plink_id}, ref_id={ref_id}")
        return {"status": "ok", "detail": "Order not found"}

    if order.status not in (OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment):
        return {"status": "ok", "detail": f"Order status is {order.status.value}, ignored"}

    is_scheduled = (order.status == OrderStatus.scheduled_awaiting_payment)
    moved = await transition_order(
        db, order.id, OrderStatus.scheduled if is_scheduled else OrderStatus.confirmed,
        expected={order.status}, action="payment_confirmed",
    )
    if moved is None:
        # A duplicate delivery (or the expiry job) changed it first: handled once already.
        current = await db.scalar(select(Order.status).where(Order.id == order.id))
        return {"status": "ok", "detail": f"Order status is {current.value}, ignored"}
    await db.commit()

    # Notify live vendor dashboard
    manager.notify(order.shop_id, "refresh")

    order_ref = order.order_number or str(order.id)[-6:].upper()
    if is_scheduled:
        msg = messages.payment_confirmed_scheduled(order_ref, order.scheduled_slot_start, order.scheduled_slot_end)
    else:
        msg = messages.payment_confirmed_instant(order_ref)
    await send_order_whatsapp(order, msg)

    return {"status": "ok", "message": "Payment verified and order status updated"}
