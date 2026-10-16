"""
Who gets what from one payment (business model in docs/runbooks/launch.md, Task 7b).

- The student pays checkout = item total + fee (app/services/payment.py, calculate_checkout_amount).
- The shop gets the item total minus the platform commission (0 during the trial).
- The platform keeps the fee (it pays the gateway out of it) plus the commission.

Everything is in paise. commission = round_half_up(item_paise * percent / 100) and
vendor = item_paise - commission, so the two always add up to the item total.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.core.config import settings
from app.services.razorpay_client import to_paise


@dataclass(frozen=True)
class Split:
    item_paise: int
    vendor_paise: int
    commission_paise: int
    fee_paise: int          # checkout - item total


def commission_percent(shop) -> Decimal:
    """The shop's own commission, else PLATFORM_COMMISSION_PERCENT."""
    if shop.commission_percent is not None:
        return Decimal(shop.commission_percent)
    return Decimal(str(settings.PLATFORM_COMMISSION_PERCENT))


def split_payment(item_total: Decimal, checkout: Decimal, percent: Decimal) -> Split:
    if not Decimal(0) <= percent <= Decimal(100):
        raise ValueError(f"commission percent {percent} is outside 0-100")
    item_paise = to_paise(item_total)
    checkout_paise = to_paise(checkout)
    if checkout_paise < item_paise:
        raise ValueError("checkout amount is below the item total")
    commission = int((Decimal(item_paise) * percent / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return Split(item_paise, item_paise - commission, commission, checkout_paise - item_paise)
