"""
Payment links exist only for accepted orders (accept first, then pay): status awaiting_payment,
accepted_at set, pay window still open, and no link yet. Requests waiting for the vendor and
paid or expired orders never get one.

Razorpay rejects expire_by less than 15 minutes ahead ("timestamp must be atleast 15 minutes
in future"), so the link's own expiry is the later of the pay window and now + 16 min. The pay
window itself is enforced by our expiry job, which cancels the link; a payment that still gets
through is refunded in full by the webhook (late payment).

Route (Task 7b, RAZORPAY_ROUTE_ENABLED): the link carries one transfer of item total minus
commission to the shop's linked account; the fee stays with the platform. A shop without a
linked account gets no transfer (the money stays with the platform until paid out by hand),
an audit row route_skipped_no_account, and an item on the admin's "Needs attention" list.
The split is stored on the order either way (app/orders/split.py).
"""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key

from app.core.config import settings
from app.models import AuditLog, Order, OrderItem, OrderStatus, Shop
from app.orders.split import commission_percent, split_payment
from app.services import razorpay_client
from app.services.payment import calculate_checkout_amount, cancel_razorpay_payment_link

logger = logging.getLogger("app.orders.payment_links")

RAZORPAY_MIN_EXPIRY = timedelta(minutes=16)


class PaymentLinkNotAllowed(Exception):
    """The order is not an accepted, unpaid order inside its pay window (or already has a link)."""


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def issue_payment_link(db: AsyncSession, order_id, *, now_utc: datetime) -> str:
    """
    Creates the Razorpay link for an accepted order, stores its id, URL and checkout amount, and
    returns the short URL. Does not commit. Raises PaymentLinkNotAllowed, or RazorpayError /
    PaymentConfigError when Razorpay can't make the link (nothing is saved then).
    """
    order = (await db.execute(
        select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if (order is None or order.status != OrderStatus.awaiting_payment or order.accepted_at is None
            or order.payment_expires_at is None or order.razorpay_payment_link_id is not None):
        raise PaymentLinkNotAllowed(f"order {order_id} is not an accepted, unpaid order without a link")
    pay_by = _utc(order.payment_expires_at)
    if now_utc >= pay_by:
        raise PaymentLinkNotAllowed(f"the pay window of order {order_id} has closed")

    lines = (await db.execute(
        select(OrderItem.price_at_order_time, OrderItem.qty).where(OrderItem.order_id == order_id)
    )).all()
    item_total = sum((price * qty for price, qty in lines), Decimal(0))
    checkout = calculate_checkout_amount(item_total)
    shop = await db.get(Shop, order.shop_id)
    split = split_payment(item_total, checkout, commission_percent(shop))
    transfer = None
    if settings.RAZORPAY_ROUTE_ENABLED:
        if shop.razorpay_account_id and split.vendor_paise > 0:
            transfer = razorpay_client.Transfer(shop.razorpay_account_id, split.vendor_paise)
        elif not shop.razorpay_account_id:
            logger.error(f"Route is on but shop {shop.id} has no linked account; order {order_id} is paid "
                         "to the platform without a transfer.")
            db.add(AuditLog(order_id=order_id, staff_id=None, action="route_skipped_no_account"))

    link_id, short_url = await razorpay_client.get_razorpay_client().create_payment_link(
        order_id=order.id, amount=checkout, phone=order.phone_number,
        expire_by=max(pay_by, now_utc + RAZORPAY_MIN_EXPIRY), transfer=transfer,
    )
    split_values = {"vendor_transfer_paise": split.vendor_paise, "commission_paise": split.commission_paise,
                    "route_account_id": transfer.account if transfer else None}

    saved = (await db.execute(
        update(Order)
        .where(Order.id == order_id, Order.status == OrderStatus.awaiting_payment,
               Order.razorpay_payment_link_id.is_(None))
        .values(razorpay_payment_link_id=link_id, payment_link_url=short_url, checkout_amount=checkout,
                **split_values)
        .returning(Order.id)
        .execution_options(synchronize_session=False)
    )).scalar_one_or_none()
    if saved is None:
        # Another request made a link (or the order moved on) while we called Razorpay.
        await cancel_razorpay_payment_link(link_id)
        raise PaymentLinkNotAllowed(f"order {order_id} changed while its payment link was being created")

    loaded = db.sync_session.identity_map.get(identity_key(Order, order_id))
    if loaded is not None:
        set_committed_value(loaded, "razorpay_payment_link_id", link_id)
        set_committed_value(loaded, "checkout_amount", checkout)
        set_committed_value(loaded, "payment_link_url", short_url)
        for field, value in split_values.items():
            set_committed_value(loaded, field, value)
    db.add(AuditLog(order_id=order_id, staff_id=None, action="payment_link_created"))
    return short_url
