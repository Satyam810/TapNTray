"""
Prices an order for its shop and stores the result on the order (the money snapshot).

The snapshot is taken when the order is created (app/slots/booking.py). From then on the payment
link, the Route transfer, refunds and reports read the order's own numbers, so changing a price,
a plan or the gateway percent later only affects new orders. An order without a snapshot (made
by the old flow) gets one when its payment link is issued.
"""
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.config import effective, load_costs, load_defaults
from app.billing.pricing import Quote, quote
from app.core.config import settings
from app.services.razorpay_client import to_paise


def routes_to(shop) -> str | None:
    """The linked account an order's money is transferred to, or None (Route off or no account)."""
    return shop.razorpay_account_id if settings.RAZORPAY_ROUTE_ENABLED and shop.razorpay_account_id else None


async def quote_for_shop(db: AsyncSession, shop, items_total: Decimal) -> Quote:
    defaults = await load_defaults(db)
    costs = await load_costs(db)
    transfer_fee = costs.route_transfer_fee_paise if routes_to(shop) else 0
    return quote(to_paise(items_total), effective(defaults, shop.pricing_override), plan=shop.plan,
                 gateway_percent=costs.gateway_fee_percent, transfer_fee_paise=transfer_fee)


def checkout_amount(q: Quote) -> Decimal:
    return Decimal(q.total_paise) / 100


def snapshot_values(q: Quote) -> dict:
    """Order column values for this quote."""
    return {
        "pricing_plan": q.plan,
        "items_total_paise": q.items_total_paise,
        "student_fee_paise": q.student_fee_paise,
        "gateway_fee_estimate_paise": q.gateway_fee_estimate_paise,
        "transfer_fee_estimate_paise": q.transfer_fee_estimate_paise,
        "vendor_commission_paise": q.vendor_commission_paise,
        "overall_cut_paise": q.overall_cut_paise,
        "shop_payout_paise": q.shop_payout_paise,
        "platform_net_paise": q.platform_net_paise,
        "checkout_amount": checkout_amount(q),
    }


def apply_snapshot(order, q: Quote) -> None:
    for field, value in snapshot_values(q).items():
        setattr(order, field, value)
