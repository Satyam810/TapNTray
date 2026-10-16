"""
Vendor reports (docs/plans/vendor-dashboard-api.md section 4): today and this week, paid orders
only, minus refunds, plus this week's best sellers. Always the staff member's own shop.

- Paid: the order has paid_at, or (old flow, no paid_at) a paid status or a refund amount.
- Revenue is the item total (price_at_order_time x qty), not the checkout amount: that one
  includes the payment gateway fee, which isn't the vendor's money.
- Refunded: refunds are always full, so a paid order whose own payment has a pending or processed
  refund counts its whole item total (a refunded duplicate payment doesn't count); an old-flow order counts its refund_amount, at most its item total.
- Days and weeks are IST; the week starts Monday 00:00. An order counts when it was paid
  (created_at if paid_at is missing).
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.deps import get_current_staff
from app.core.database import get_db
from app.models import MenuItem, Order, OrderItem, OrderStatus, PaymentRefund, Staff
from app.slots.engine import IST

router = APIRouter(prefix="/shop/reports", tags=["Shop reports"])

PAID_STATUSES = (OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up,
                 OrderStatus.abandoned)
REFUND_COUNTS = ("pending", "processed", "manual")   # failed hasn't returned the money; manual was paid by hand
BEST_SELLERS = 10
ZERO = Decimal("0.00")


def now_utc() -> datetime:
    """The clock for this route; tests replace it."""
    return datetime.now(timezone.utc)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class PaidOrder:
    id: uuid.UUID
    counted_at: datetime
    item_total: Decimal
    refunded: Decimal


async def _paid_orders(db: AsyncSession, shop_id: uuid.UUID, since: datetime) -> list[PaidOrder]:
    totals = (
        select(OrderItem.order_id, func.sum(OrderItem.price_at_order_time * OrderItem.qty).label("total"))
        .group_by(OrderItem.order_id)
        .subquery()
    )
    # Only a refund of the order's own payment; a refunded duplicate payment leaves the order paid
    paid_order = aliased(Order)
    refunded_ids = (
        select(PaymentRefund.order_id)
        .join(paid_order, paid_order.id == PaymentRefund.order_id)
        .where(PaymentRefund.status.in_(REFUND_COUNTS),
               PaymentRefund.razorpay_payment_id == paid_order.razorpay_payment_id)
    )
    rows = (await db.execute(
        select(Order.id, Order.status, Order.paid_at, Order.created_at, Order.refund_amount,
               Order.id.in_(refunded_ids).label("has_refund"), func.coalesce(totals.c.total, 0))
        .outerjoin(totals, totals.c.order_id == Order.id)
        # paid_at is never before created_at, and an unpaid order is at most minutes old when paid
        .where(Order.shop_id == shop_id, Order.created_at >= since - timedelta(days=1))
    )).all()

    paid = []
    for order_id, order_status, paid_at, created_at, refund_amount, has_refund, total in rows:
        legacy_refund = Decimal(refund_amount or 0)
        if paid_at is None and order_status not in PAID_STATUSES and legacy_refund <= 0:
            continue
        counted_at = _utc(paid_at or created_at)
        if counted_at < since:
            continue
        total = Decimal(total).quantize(Decimal("0.01"))
        refunded = total if has_refund else min(legacy_refund, total)
        paid.append(PaidOrder(order_id, counted_at, total, refunded))
    return paid


def _summary(orders: list[PaidOrder], since: datetime) -> dict:
    chosen = [o for o in orders if o.counted_at >= since]
    revenue = sum((o.item_total for o in chosen), ZERO)
    refunded = sum((o.refunded for o in chosen), ZERO)
    return {
        "from": since.isoformat(),
        "orders": len(chosen),
        "refunded_orders": sum(1 for o in chosen if o.refunded > 0),
        "revenue": f"{revenue:.2f}",
        "refunded": f"{refunded:.2f}",
        "net": f"{revenue - refunded:.2f}",
    }


@router.get("")
async def get_reports(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    now = now_utc().astimezone(IST)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    orders = await _paid_orders(db, staff.shop_id, week)

    kept = [o.id for o in orders if o.refunded == 0]   # best sellers: refunded orders don't count
    best = []
    if kept:
        variant = func.coalesce(OrderItem.variant_name, MenuItem.variant)
        best = (await db.execute(
            select(MenuItem.id, MenuItem.name, variant,
                   func.sum(OrderItem.qty).label("qty"),
                   func.sum(OrderItem.price_at_order_time * OrderItem.qty).label("revenue"))
            .join(MenuItem, MenuItem.id == OrderItem.menu_item_id)
            .where(OrderItem.order_id.in_(kept))
            .group_by(MenuItem.id, MenuItem.name, variant)
            .order_by(func.sum(OrderItem.qty).desc(), MenuItem.name)
            .limit(BEST_SELLERS)
        )).all()

    return {
        "timezone": "Asia/Kolkata",
        "today": _summary(orders, today),
        "week": _summary(orders, week),
        "best_sellers": [
            {"menu_item_id": str(item_id), "name": name, "variant": variant, "qty": int(qty),
             "revenue": f"{Decimal(revenue):.2f}"}
            for item_id, name, variant, qty, revenue in best
        ],
    }
