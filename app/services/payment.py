"""
Checkout amount maths and the older call-style helpers used by the current order flow.
All Razorpay traffic goes through app/services/razorpay_client.py (mock only with ENV=development).
"""
import uuid
import logging
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from app.core.config import settings
from app.services import razorpay_client

logger = logging.getLogger("app.services.payment")

def calculate_checkout_amount(item_total: Decimal) -> Decimal:
    """
    What the student pays: (item_total + PLATFORM_FEE_FLAT) / (1 - PAYMENT_GATEWAY_FEE_RATE),
    rounded UP to the paisa, so the gateway's cut never comes out of the shop's item total.
    The fee shown to the student is this minus item_total.
    """
    rate = Decimal(str(settings.PAYMENT_GATEWAY_FEE_RATE))
    factor = Decimal("1") - rate
    if factor <= Decimal("0"):
        raise ValueError("Invalid PAYMENT_GATEWAY_FEE_RATE: factor is zero or negative.")
    flat = Decimal(str(settings.PLATFORM_FEE_FLAT))
    if flat < 0:
        raise ValueError("Invalid PLATFORM_FEE_FLAT: negative.")
    checkout = (Decimal(item_total) + flat) / factor
    return checkout.quantize(Decimal("0.01"), rounding=ROUND_CEILING)


async def create_razorpay_payment_link(
    order_id: uuid.UUID,
    item_total: Decimal,
    checkout_amount: Decimal,
    phone_number: str | None,
    expire_by: datetime | None = None,
) -> tuple[str, str]:
    """Creates a Razorpay payment link for checkout_amount. Raises on failure."""
    client = razorpay_client.get_razorpay_client()
    return await client.create_payment_link(
        order_id=order_id, amount=checkout_amount, phone=phone_number, expire_by=expire_by,
    )


async def cancel_razorpay_payment_link(payment_link_id: str) -> None:
    """Best effort: a link that can't be cancelled is logged, never raised."""
    if payment_link_id.startswith("plink_mock_") and razorpay_client.is_development():
        logger.info(f"[Razorpay mock] cancelled payment link {payment_link_id}")
        return
    try:
        await razorpay_client.get_razorpay_client().cancel_payment_link(payment_link_id)
    except Exception as e:
        logger.warning(f"Failed to cancel Razorpay payment link {payment_link_id}: {e}")


async def create_razorpay_refund(payment_id_or_link: str, amount: Decimal, notes: dict | None = None) -> tuple[str, dict]:
    """
    Refunds a payment, given its payment id or (older orders) its payment link id.
    Returns (refund_id, {"id": refund_id}). Raises when Razorpay does not accept it.
    """
    is_mock_id = payment_id_or_link.startswith(("plink_mock_", "pay_mock_"))
    if is_mock_id and razorpay_client.is_development():
        refund_id = f"rfnd_mock_{uuid.uuid4().hex[:12]}"
        logger.info(f"[Razorpay mock] refund {refund_id} of Rs. {amount} for {payment_id_or_link}")
        return refund_id, {"id": refund_id}
    client = razorpay_client.get_razorpay_client()
    payment_id = payment_id_or_link
    if payment_id_or_link.startswith("plink_"):
        payment_id = await client.payment_id_for_link(payment_id_or_link) or payment_id_or_link
    refund_id = await client.create_refund(payment_id, amount, notes or {})
    return refund_id, {"id": refund_id}
