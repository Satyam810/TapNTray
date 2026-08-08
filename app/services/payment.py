import asyncio
import httpx
import uuid
import logging
from decimal import Decimal
from app.core.config import settings

logger = logging.getLogger("app.services.payment")

def is_placeholder_credentials() -> bool:
    """
    Checks if Razorpay credentials are unset or remain as placeholder values.
    """
    return (
        not settings.RAZORPAY_KEY_ID
        or settings.RAZORPAY_KEY_ID == "rzp_test_placeholder"
        or not settings.RAZORPAY_KEY_SECRET
        or settings.RAZORPAY_KEY_SECRET == "rzp_secret_placeholder"
    )

def calculate_checkout_amount(item_total: Decimal) -> Decimal:
    """
    Calculates checkout_amount = item_total / (1 - PAYMENT_GATEWAY_FEE_RATE),
    rounded to 2 decimal places.
    """
    rate = Decimal(str(settings.PAYMENT_GATEWAY_FEE_RATE))
    factor = Decimal("1") - rate
    if factor <= Decimal("0"):
        raise ValueError("Invalid PAYMENT_GATEWAY_FEE_RATE: factor is zero or negative.")
    checkout = item_total / factor
    return round(checkout, 2)

async def create_razorpay_payment_link(
    order_id: uuid.UUID,
    item_total: Decimal,
    checkout_amount: Decimal,
    phone_number: str,
    razorpay_account_id: str | None = None
) -> tuple[str, str]:
    """
    Calls Razorpay's Payment Links API to create a payment link.
    If credentials are placeholders, falls back to a mock generated link.
    """
    if is_placeholder_credentials():
        mock_id = f"plink_mock_{uuid.uuid4().hex[:12]}"
        mock_url = f"https://rzp.io/i/mock_{uuid.uuid4().hex[:8]}"
        logger.info(f"[Razorpay Mock Fallback] Created mock payment link {mock_id} for order {order_id}")
        return mock_id, mock_url

    url = "https://api.razorpay.com/v1/payment_links"
    checkout_amount_paise = int(round(checkout_amount * Decimal("100")))
    
    payload = {
        "amount": checkout_amount_paise,
        "currency": "INR",
        "accept_partial": False,
        "reference_id": str(order_id),
        "description": f"Payment for Order #{str(order_id)[-6:].upper()}",
        "customer": {
            "contact": phone_number
        },
        "notify": {
            "sms": False,
            "email": False
        },
        "reminder_enable": False,
        "notes": {
            "order_id": str(order_id)
        }
    }
    
    # Injects Route transfer array if Linked Account details are onboarding complete
    if razorpay_account_id:
        transfer_amount_paise = int(round(item_total * Decimal("100")))
        payload["options"] = {
            "order": {
                "transfers": [
                    {
                        "account": razorpay_account_id,
                        "amount": transfer_amount_paise,
                        "currency": "INR",
                        "on_hold": False
                    }
                ]
            }
        }
        
    auth = (settings.RAZORPAY_KEY_ID.strip() if settings.RAZORPAY_KEY_ID else "", 
            settings.RAZORPAY_KEY_SECRET.strip() if settings.RAZORPAY_KEY_SECRET else "")
    
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, auth=auth, timeout=10.0)
        if resp.status_code not in (200, 201):
            error_body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            error_code = error_body.get("error", {}).get("code", "")
            error_desc = error_body.get("error", {}).get("description", "")
            
            # Razorpay TEST mode: 30 payment link limit reached.
            # Automatically fall back to a mock link so the order flow still works.
            if resp.status_code == 429 and "payment_link" in error_desc:
                mock_id = f"plink_mock_{uuid.uuid4().hex[:12]}"
                mock_url = f"https://rzp.io/i/mock_{uuid.uuid4().hex[:8]}"
                logger.critical(
                    f"[Razorpay RATE LIMIT] Test mode payment_link limit reached (30). "
                    f"Falling back to mock link. Contact Razorpay support to reset limit or upgrade to live mode."
                )
                return mock_id, mock_url

            logger.error(f"Razorpay Payment Link creation failed: {resp.status_code} - {resp.text}")
            resp.raise_for_status()
            
        data = resp.json()
        return data["id"], data["short_url"]

async def cancel_razorpay_payment_link(payment_link_id: str) -> None:
    """
    Cancels the payment link on Razorpay.
    """
    if is_placeholder_credentials() or payment_link_id.startswith("plink_mock_"):
        logger.info(f"[Razorpay Mock Fallback] Cancelled mock payment link {payment_link_id}")
        return

    url = f"https://api.razorpay.com/v1/payment_links/{payment_link_id}/cancel"
    auth = (settings.RAZORPAY_KEY_ID.strip() if settings.RAZORPAY_KEY_ID else "", 
            settings.RAZORPAY_KEY_SECRET.strip() if settings.RAZORPAY_KEY_SECRET else "")
    
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, auth=auth, timeout=10.0)
        if resp.status_code not in (200, 201):
            logger.warning(f"Failed to cancel Razorpay payment link {payment_link_id}: {resp.status_code} - {resp.text}")

async def create_razorpay_refund(payment_id_or_link: str, amount: Decimal, notes: dict | None = None) -> tuple[str, dict]:
    """
    Creates an automatic refund via Razorpay Refunds API for a paid transaction.
    Returns (refund_id, raw_response_dict).
    """
    amount_paise = int(round(amount * Decimal("100")))
    mock_id = f"rfnd_mock_{uuid.uuid4().hex[:12]}"

    if is_placeholder_credentials() or payment_id_or_link.startswith("plink_mock_") or payment_id_or_link.startswith("pay_mock_"):
        raw_mock = {
            "id": mock_id,
            "entity": "refund",
            "amount": amount_paise,
            "currency": "INR",
            "payment_id": payment_id_or_link if payment_id_or_link.startswith("pay_") else "pay_mock_888999",
            "notes": notes or {},
            "receipt": None,
            "acquirer_data": {"arn": "10000000000000"},
            "created_at": 1785590400,
            "batch_id": None,
            "status": "processed"
        }
        logger.info(f"[Razorpay Mock Fallback] Created mock refund {mock_id} for amount Rs. {amount}")
        return mock_id, raw_mock

    auth = (settings.RAZORPAY_KEY_ID.strip() if settings.RAZORPAY_KEY_ID else "", 
            settings.RAZORPAY_KEY_SECRET.strip() if settings.RAZORPAY_KEY_SECRET else "")

    async with httpx.AsyncClient() as client:
        payment_id = payment_id_or_link
        if payment_id_or_link.startswith("plink_"):
            # Resolve actual payment_id from payment link
            plink_url = f"https://api.razorpay.com/v1/payment_links/{payment_id_or_link}"
            plink_resp = await client.get(plink_url, auth=auth, timeout=10.0)
            if plink_resp.status_code in (200, 201):
                plink_data = plink_resp.json()
                payments = plink_data.get("payments") or []
                if payments and isinstance(payments, list):
                    payment_id = payments[0].get("payment_id", payment_id_or_link)

        url = f"https://api.razorpay.com/v1/payments/{payment_id}/refund"
        payload = {"amount": amount_paise, "notes": notes or {}}

        resp = await client.post(url, json=payload, auth=auth, timeout=10.0)
        if resp.status_code not in (200, 201):
            logger.error(f"Razorpay Refund failed: {resp.status_code} - {resp.text}")
            resp.raise_for_status()
        data = resp.json()
        return data.get("id", mock_id), data
