"""
In-memory stand-in for Razorpay used by the money tests (fixture `fake_razorpay` in conftest.py).
It records every call so tests can assert what we sent, and can be told to fail.
"""
import itertools
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.services.razorpay_client import RazorpayError, Transfer


@dataclass
class FakeRazorpay:
    links: list[dict] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    refunds: list[dict] = field(default_factory=list)
    # payment_id -> refunds Razorpay already has (e.g. created before we crashed)
    existing_refunds: dict[str, list[dict]] = field(default_factory=dict)
    fail_links: bool = False
    fail_refunds: int = 0   # the next N create_refund calls fail
    fail_reversals: int = 0  # the next N refunds with reverse_all fail (linked account short of money)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    async def create_payment_link(self, *, order_id: uuid.UUID, amount: Decimal, phone: str | None,
                                  expire_by: datetime | None, transfer: Transfer | None = None) -> tuple[str, str]:
        if self.fail_links:
            raise RazorpayError("payment link creation failed (fake)")
        n = next(self._ids)
        link = {"id": f"plink_fake_{n}", "url": f"https://rzp.io/i/fake{n}", "order_id": order_id,
                "amount": amount, "phone": phone, "expire_by": expire_by,
                "transfer": transfer}
        self.links.append(link)
        return link["id"], link["url"]

    async def create_billing_link(self, *, reference_id: str, amount: Decimal, description: str,
                                  notes: dict) -> tuple[str, str]:
        if self.fail_links:
            raise RazorpayError("billing link creation failed (fake)")
        n = next(self._ids)
        link = {"id": f"plink_fake_{n}", "url": f"https://rzp.io/i/fake{n}", "reference_id": reference_id,
                "amount": amount, "description": description, "notes": notes}
        self.links.append(link)
        return link["id"], link["url"]

    async def cancel_payment_link(self, link_id: str) -> None:
        self.cancelled.append(link_id)

    async def create_refund(self, payment_id: str, amount: Decimal, notes: dict, reverse_all: bool = False) -> str:
        if self.fail_refunds > 0:
            self.fail_refunds -= 1
            raise RazorpayError("refund failed (fake)")
        if reverse_all and self.fail_reversals > 0:
            self.fail_reversals -= 1
            raise RazorpayError("transfer reversal failed: insufficient balance in linked account (fake)")
        refund = {"id": f"rfnd_fake_{next(self._ids)}", "payment_id": payment_id, "amount": amount, "notes": notes,
                  "reverse_all": reverse_all}
        self.refunds.append(refund)
        return refund["id"]

    async def find_refund(self, payment_id: str, refund_ref: str) -> str | None:
        for r in self.existing_refunds.get(payment_id, []) + [r for r in self.refunds if r["payment_id"] == payment_id]:
            if r["notes"].get("refund_ref") == refund_ref:
                return r["id"]
        return None
