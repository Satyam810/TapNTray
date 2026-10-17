"""
Vendor actions on accept-first orders (docs/plans/pickup-slots-v2.md, sections 3.1 to 3.4).

- accept_request: a request (pending_vendor) becomes an accepted order (awaiting_payment) with a
  payment link and the pay window starting now. No slot-limit check: going over is the
  vendor's call. Refused once the 2 minutes for answering have passed, even before the job ran.
- decline_request: reject (vendor) or time out (job). Nothing was charged; app/bot/notify.py
  offers the student the nearest free times, or other shops.
- cancel_by_vendor / after_vendor_cancel: a paid order is cancelled with a full refund through
  app/orders/refunds.py; an unpaid accepted order just has its payment link closed.
Every status change is a transition_order, so two actions racing on one order can't both win.
None of these commit; the caller commits, then sends messages.
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import messages, templates
from app.core.config import settings
from app.models import Order, OrderStatus, Shop
from app.orders.payment_links import issue_payment_link
from app.orders.refunds import execute_refund, start_refund
from app.orders.transitions import transition_order
from app.services.payment import cancel_razorpay_payment_link
from app.services.whatsapp import send_order_whatsapp

logger = logging.getLogger("app.orders.vendor_actions")

PAID = {OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready}
UNPAID = {OrderStatus.pending_vendor, OrderStatus.awaiting_payment}


class NotARequest(Exception):
    """The order is not (or no longer) a request waiting for the vendor."""


class RequestExpired(Exception):
    """The vendor answered after the time for answering ran out."""


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def order_ref(order: Order) -> str:
    return str(order.order_number or str(order.id)[-6:].upper())


async def _order(db: AsyncSession, order_id: uuid.UUID) -> Order | None:
    stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def accept_request(db: AsyncSession, order_id: uuid.UUID, *, staff_id: uuid.UUID | None,
                         now_utc: datetime) -> str:
    """Returns the payment link URL. Raises NotARequest, RequestExpired, or a Razorpay error."""
    order = await _order(db, order_id)
    if order is None or order.status != OrderStatus.pending_vendor:
        raise NotARequest(order_id)
    if order.request_expires_at is not None and now_utc >= _utc(order.request_expires_at):
        raise RequestExpired(order_id)
    moved = await transition_order(
        db, order_id, OrderStatus.awaiting_payment, expected={OrderStatus.pending_vendor},
        staff_id=staff_id, action="accepted", accept_mode="manual", accepted_at=now_utc,
        payment_expires_at=now_utc + timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES),
    )
    if moved is None:
        raise NotARequest(order_id)
    return await issue_payment_link(db, order_id, now_utc=now_utc)


async def decline_request(db: AsyncSession, order_id: uuid.UUID, *, timed_out: bool,
                          staff_id: uuid.UUID | None, now_utc: datetime) -> Order | None:
    """
    Rejects (or expires) a request. Returns the order, or None if it was no longer a request.
    Nothing was charged. The caller commits, then tells the student (app/bot/notify.py).
    """
    to = OrderStatus.vendor_expired if timed_out else OrderStatus.rejected
    return await transition_order(db, order_id, to, expected={OrderStatus.pending_vendor}, staff_id=staff_id,
                                  action="auto_expired" if timed_out else "rejected")


@dataclass
class VendorCancel:
    order_id: uuid.UUID
    was_paid: bool
    refund_id: uuid.UUID | None = None
    link_to_close: str | None = None
    refund_status: str | None = None          # set by after_vendor_cancel
    razorpay_refund_id: str | None = None     # set by after_vendor_cancel


async def cancel_by_vendor(db: AsyncSession, order_id: uuid.UUID, *, staff_id: uuid.UUID | None,
                           now_utc: datetime, by_admin: bool = False) -> VendorCancel | None:
    """
    Cancels an unpaid or paid order; a paid one gets a full refund claimed. None if it can't be
    cancelled. by_admin: the super admin cancelled it (admin panel), recorded as admin_cancelled.
    """
    reason = "admin_cancelled" if by_admin else "vendor_cancelled"
    order = await _order(db, order_id)
    if order is None or order.status not in PAID | UNPAID:
        return None
    was_paid = order.status in PAID
    link = order.razorpay_payment_link_id if order.status == OrderStatus.awaiting_payment else None
    moved = await transition_order(db, order_id, OrderStatus.cancelled, expected={order.status}, staff_id=staff_id,
                                   action="cancelled_by_admin" if by_admin else "cancelled_by_vendor",
                                   cancel_reason=reason)
    if moved is None:
        return None
    result = VendorCancel(order_id, was_paid, link_to_close=link)
    if was_paid:
        if moved.razorpay_payment_id and moved.checkout_amount:
            refund = await start_refund(db, order_id=order_id, payment_id=moved.razorpay_payment_id,
                                        amount=moved.checkout_amount, reason=reason)
            result.refund_id = refund.id if refund else None
        else:
            logger.error(f"Paid order {order_id} cancelled ({reason}) has no payment id or amount; "
                         "its refund needs a person.")
    return result


async def after_vendor_cancel(db: AsyncSession, result: VendorCancel) -> str:
    """After the commit: close the link, run the refund, tell the student. Returns the message."""
    order = await _order(db, result.order_id)
    if result.link_to_close:
        await cancel_razorpay_payment_link(result.link_to_close)
    shop = await db.get(Shop, order.shop_id)
    if not result.was_paid:
        text = messages.order_cancelled_unpaid(order_ref(order))
        template = templates.order_cancelled_by_shop(order_ref(order), shop.name, paid=False)
    else:
        refund_id = None
        amount = order.checkout_amount
        if result.refund_id is not None:
            outcome = await execute_refund(db, result.refund_id)
            result.refund_status = outcome.status
            result.razorpay_refund_id = outcome.razorpay_refund_id
            refund_id = outcome.razorpay_refund_id if outcome.status == "processed" else None
            amount = outcome.amount
        text = messages.paid_order_cancelled_by_shop(order_ref(order), shop.name, amount, refund_id)
        template = templates.order_cancelled_by_shop(order_ref(order), shop.name, amount, refund_id)
    try:
        await send_order_whatsapp(order, text, template)
    except Exception as err:
        logger.error(f"Cancellation message for order {order.id} failed: {err}")
    return text
