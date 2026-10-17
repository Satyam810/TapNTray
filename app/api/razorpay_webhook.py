"""Razorpay payment webhook: POST /webhook/razorpay. Signature check here; what a payment does is in
app/orders/payment_events.py (confirm once, refund late or extra payments, dedup by event id), or
for a shop's subscription link in app/billing/subscriptions.py (marks the period paid once)."""
import hashlib
import hmac
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models import PaymentRefund
from app.billing.subscriptions import period_id_from_payment, record_link_payment
from app.orders.payment_events import PAID_EVENTS, handle_payment_event, parse_payment_event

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

    # A shop paying its subscription (app/billing/subscriptions.py), not a student's order
    period_id = period_id_from_payment(payload) if payload.get("event") in PAID_EVENTS else None
    if period_id is not None:
        outcome = await record_link_payment(db, payload, period_id)
        return {"status": "ok", "detail": f"Subscription payment: {outcome}"}

    notice = parse_payment_event(payload, request.headers.get("X-Razorpay-Event-Id"))
    if notice is None:
        event_type = payload.get("event")
        return {"status": "ignored", "reason": f"Event type {event_type} ignored"}

    result = await handle_payment_event(db, notice, datetime.now(timezone.utc))
    if result.kind == "confirmed":
        return {"status": "ok", "message": "Payment verified and order status updated"}
    status_value = result.status.value if result.status else "unknown"
    detail = {
        "duplicate_event": "Duplicate event ignored",
        "order_not_found": "Order not found",
        "already_paid": f"Order status is {status_value}, ignored",
        "already_handled": f"Order status is {status_value}, ignored",
        "ignored": f"Order status is {status_value}, ignored",
        "late_payment": "Late payment refunded",
        "extra_payment": "Extra payment refunded",
    }[result.kind]
    if result.kind in ("late_payment", "extra_payment") and result.refund_id is not None:
        refund = await db.get(PaymentRefund, result.refund_id)
        if refund is not None and refund.status != "processed":
            detail = detail.replace("refunded", "refund pending")
    return {"status": "ok", "detail": detail}
