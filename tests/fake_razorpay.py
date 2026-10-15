"""
In-memory stand-in for Razorpay used by the money tests (fixture `fake_razorpay` in conftest.py).
It records every call so tests can assert what we sent, and can be told to fail.
"""
import itertools
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.services.razorpay_client import RazorpayError


@dataclass
class FakeRazorpay:
    links: list[dict] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    refunds: list[dict] = field(default_factory=list)
    # payment_id -> refunds Razorpay already has (e.g. created before we crashed)
    existing_refunds: dict[str, list[dict]] = field(default_factory=dict)
    fail_links: bool = False
    fail_refunds: int = 0   # the next N create_refund calls fail
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    async def create_payment_link(self, *, order_id: uuid.UUID, amount: Decimal, phone: str | None,
                                  expire_by: datetime | None) -> tuple[str, str]:
        if self.fail_links:
            raise RazorpayError("payment link creation failed (fake)")
        n = next(self._ids)
        link = {"id": f"plink_fake_{n}", "url": f"https://rzp.io/i/fake{n}", "order_id": order_id,
                "amount": amount, "phone": phone, "expire_by": expire_by}
        self.links.append(link)
        return link["id"], link["url"]

    async def cancel_payment_link(self, link_id: str) -> None:
        self.cancelled.append(link_id)

    async def create_refund(self, payment_id: str, amount: Decimal, notes: dict) -> str:
        if self.fail_refunds > 0:
            self.fail_refunds -= 1
            raise RazorpayError("refund failed (fake)")
        refund = {"id": f"rfnd_fake_{next(self._ids)}", "payment_id": payment_id, "amount": amount, "notes": notes}
        self.refunds.append(refund)
        return refund["id"]

    async def find_refund(self, payment_id: str, refund_ref: str) -> str | None:
        for r in self.existing_refunds.get(payment_id, []) + [r for r in self.refunds if r["payment_id"] == payment_id]:
            if r["notes"].get("refund_ref") == refund_ref:
                return r["id"]
        return None
