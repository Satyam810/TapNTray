"""
The only code that talks to Razorpay. Amounts are rupees (Decimal) here and paise on the wire.

get_razorpay_client() picks the client:
- real keys: HttpRazorpayClient (in any ENV);
- placeholder keys and ENV=development: DevMockRazorpayClient (mock links and refunds, no network);
- placeholder keys anywhere else: PaymentConfigError. Production never gets a mock link.
Tests replace get_razorpay_client with a fake (tests/fake_razorpay.py).
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import httpx

from app.core.config import settings

logger = logging.getLogger("app.services.razorpay_client")

API = "https://api.razorpay.com/v1"
PLACEHOLDER_KEY_ID = "rzp_test_placeholder"
PLACEHOLDER_KEY_SECRET = "rzp_secret_placeholder"


@dataclass(frozen=True)
class Transfer:
    """Razorpay Route: part of a payment that goes to a shop's linked account (amount in paise)."""
    account: str
    amount_paise: int


class RazorpayError(Exception):
    """Razorpay refused the request or could not be reached. Nothing can be assumed to have happened."""


class PaymentConfigError(RuntimeError):
    """Razorpay keys are missing outside development."""


def is_placeholder_credentials() -> bool:
    return (
        not settings.RAZORPAY_KEY_ID
        or settings.RAZORPAY_KEY_ID == PLACEHOLDER_KEY_ID
        or not settings.RAZORPAY_KEY_SECRET
        or settings.RAZORPAY_KEY_SECRET == PLACEHOLDER_KEY_SECRET
    )


def is_development() -> bool:
    return settings.ENV == "development"


def to_paise(amount: Decimal) -> int:
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


def _mock_link_id() -> tuple[str, str]:
    return f"plink_mock_{uuid.uuid4().hex[:12]}", f"https://rzp.io/i/mock_{uuid.uuid4().hex[:8]}"


class DevMockRazorpayClient:
    """Development only: behaves like Razorpay accepted everything."""

    async def create_payment_link(self, *, order_id: uuid.UUID, amount: Decimal, phone: str | None,
                                  expire_by: datetime | None, transfer: Transfer | None = None) -> tuple[str, str]:
        link_id, url = _mock_link_id()
        logger.info(f"[Razorpay mock] payment link {link_id} for order {order_id}, Rs. {amount}")
        return link_id, url

    async def create_billing_link(self, *, reference_id: str, amount: Decimal, description: str,
                                  notes: dict) -> tuple[str, str]:
        link_id, url = _mock_link_id()
        logger.info(f"[Razorpay mock] billing link {link_id} for {reference_id}, Rs. {amount}")
        return link_id, url

    async def cancel_payment_link(self, link_id: str) -> None:
        logger.info(f"[Razorpay mock] cancelled payment link {link_id}")

    async def create_refund(self, payment_id: str, amount: Decimal, notes: dict, reverse_all: bool = False) -> str:
        refund_id = f"rfnd_mock_{uuid.uuid4().hex[:12]}"
        logger.info(f"[Razorpay mock] refund {refund_id} of Rs. {amount} for {payment_id}")
        return refund_id

    async def find_refund(self, payment_id: str, refund_ref: str) -> str | None:
        return None

    async def payment_id_for_link(self, link_id: str) -> str | None:
        return None


class HttpRazorpayClient:
    def __init__(self, key_id: str, key_secret: str, transport: httpx.AsyncBaseTransport | None = None):
        self._auth = (key_id.strip(), key_secret.strip())
        self._transport = transport

    async def _request(self, method: str, path: str, json: dict | None = None) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
                return await client.request(method, f"{API}{path}", json=json, auth=self._auth)
        except httpx.HTTPError as e:
            raise RazorpayError(f"Razorpay unreachable: {e}") from e

    @staticmethod
    def _fail(what: str, resp: httpx.Response) -> RazorpayError:
        logger.error(f"Razorpay {what} failed: {resp.status_code} - {resp.text[:500]}")
        return RazorpayError(f"Razorpay {what} failed with HTTP {resp.status_code}")

    async def create_payment_link(self, *, order_id: uuid.UUID, amount: Decimal, phone: str | None,
                                  expire_by: datetime | None, transfer: Transfer | None = None) -> tuple[str, str]:
        payload = {
            "amount": to_paise(amount),
            "currency": "INR",
            "accept_partial": False,
            "reference_id": str(order_id),
            "description": f"Payment for Order #{str(order_id)[-6:].upper()}",
            "notify": {"sms": False, "email": False},
            "reminder_enable": False,
            "notes": {"order_id": str(order_id)},
        }
        if expire_by is not None:
            payload["expire_by"] = int(expire_by.timestamp())
        if phone:
            payload["customer"] = {"contact": phone}
        if transfer is not None:
            # Route: Razorpay moves this part to the shop's linked account once the link is paid
            payload["options"] = {"order": {"transfers": [{
                "account": transfer.account,
                "amount": transfer.amount_paise,
                "currency": "INR",
                "notes": {"order_id": str(order_id)},
                "on_hold": False,
            }]}}
        resp = await self._request("POST", "/payment_links", payload)
        if resp.status_code in (200, 201):
            data = resp.json()
            return data["id"], data["short_url"]
        if resp.status_code == 429 and "payment_link" in resp.text and is_development():
            # Razorpay test mode caps payment links; keep local testing going with a mock link.
            logger.critical("[Razorpay] test-mode payment link limit reached; using a mock link (development only).")
            return _mock_link_id()
        raise self._fail("payment link creation", resp)

    async def create_billing_link(self, *, reference_id: str, amount: Decimal, description: str,
                                  notes: dict) -> tuple[str, str]:
        """A link the platform sends a shop (subscription), no customer and no expiry."""
        payload = {"amount": to_paise(amount), "currency": "INR", "accept_partial": False,
                   "reference_id": reference_id, "description": description,
                   "notify": {"sms": False, "email": False}, "reminder_enable": False, "notes": notes}
        resp = await self._request("POST", "/payment_links", payload)
        if resp.status_code in (200, 201):
            data = resp.json()
            return data["id"], data["short_url"]
        raise self._fail("billing link creation", resp)

    async def cancel_payment_link(self, link_id: str) -> None:
        resp = await self._request("POST", f"/payment_links/{link_id}/cancel")
        if resp.status_code not in (200, 201):
            raise self._fail(f"cancelling payment link {link_id}", resp)

    async def create_refund(self, payment_id: str, amount: Decimal, notes: dict, reverse_all: bool = False) -> str:
        """reverse_all: take a Route transfer back from the linked account first (full refunds only)."""
        body = {"amount": to_paise(amount), "speed": "normal", "notes": notes}
        if reverse_all:
            body["reverse_all"] = True
        resp = await self._request("POST", f"/payments/{payment_id}/refund", body)
        if resp.status_code not in (200, 201):
            raise self._fail(f"refund of {payment_id}", resp)
        return resp.json()["id"]

    async def find_refund(self, payment_id: str, refund_ref: str) -> str | None:
        """A refund Razorpay already has for this payment with notes.refund_ref == refund_ref."""
        resp = await self._request("GET", f"/payments/{payment_id}/refunds")
        if resp.status_code != 200:
            raise self._fail(f"listing refunds of {payment_id}", resp)
        for item in resp.json().get("items", []):
            notes = item.get("notes")
            if isinstance(notes, dict) and notes.get("refund_ref") == refund_ref:
                return item["id"]
        return None

    async def payment_id_for_link(self, link_id: str) -> str | None:
        resp = await self._request("GET", f"/payment_links/{link_id}")
        if resp.status_code != 200:
            raise self._fail(f"reading payment link {link_id}", resp)
        payments = resp.json().get("payments") or []
        return payments[0].get("payment_id") if payments else None


def get_razorpay_client():
    if is_placeholder_credentials():
        if is_development():
            return DevMockRazorpayClient()
        raise PaymentConfigError("Razorpay keys are not set; mock payments are only allowed with ENV=development")
    return HttpRazorpayClient(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
