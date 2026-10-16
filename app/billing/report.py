"""
Earnings and costs (docs/earning-plans.md): what the platform earned and spent, per IST day,
per month and per shop. Order money comes from each order's snapshot only, never from today's
settings, so a report never changes when prices change.

Income
- student fees, vendor commission and overall cut of paid orders (by IST day of payment);
- subscription periods paid (by IST day they were marked paid).
Costs
- gateway fee estimate of paid orders, Route transfer fee estimate of paid orders;
- refund losses: the gateway fee Razorpay keeps on each refund paid back (processed or manual);
- WhatsApp: the logged cost of every message sent (whatsapp_message_log).
A refunded order earns nothing: its fee, commission and cut went back to the student and its
gateway fee is counted once, as the refund loss. Its transfer fee still counts (Razorpay charged it).
net = income - costs. All amounts are paise.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.config import PlatformCosts
from app.models import Order, OrderStatus, PaymentRefund, Shop, SubscriptionPeriod, WhatsAppMessageLog
from app.slots.engine import IST

PAID_STATUSES = (OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up,
                 OrderStatus.abandoned)
REFUND_TAKES_BACK = ("pending", "processed", "manual")   # the student gets (or got) the money back
REFUND_COSTS = ("processed", "manual")                   # Razorpay kept its fee
NO_SHOP = "none"
SUGGESTION_MONTHS = 3

INCOME = ("student_fees", "commission", "cut", "subscriptions")
COSTS = ("gateway", "transfer", "refund_losses", "whatsapp")


@dataclass
class Bucket:
    orders: int = 0
    refunded_orders: int = 0
    values: dict = field(default_factory=lambda: dict.fromkeys(INCOME + COSTS, 0))

    def add(self, key: str, paise: int | None) -> None:
        self.values[key] += paise or 0

    def as_dict(self) -> dict:
        income = sum(self.values[k] for k in INCOME)
        costs = sum(self.values[k] for k in COSTS)
        return {"orders": self.orders, "refunded_orders": self.refunded_orders, **self.values,
                "income": income, "costs": costs, "net": income - costs}


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _day(dt: datetime) -> date:
    return _utc(dt).astimezone(IST).date()


def bounds(from_: date, to: date) -> tuple[datetime, datetime]:
    start = datetime.combine(from_, time.min, tzinfo=IST).astimezone(timezone.utc)
    end = datetime.combine(to + timedelta(days=1), time.min, tzinfo=IST).astimezone(timezone.utc)
    return start, end


class Report:
    def __init__(self):
        self.days: dict[date, Bucket] = defaultdict(Bucket)
        self.months: dict[str, Bucket] = defaultdict(Bucket)
        self.shops: dict[str, Bucket] = defaultdict(Bucket)
        self.total = Bucket()

    def _all(self, day: date, shop_key: str) -> list[Bucket]:
        return [self.days[day], self.months[day.strftime("%Y-%m")], self.shops[shop_key], self.total]

    def add(self, day: date, shop_key: str, key: str, paise: int | None) -> None:
        for b in self._all(day, shop_key):
            b.add(key, paise)

    def count(self, day: date, shop_key: str, refunded: bool) -> None:
        for b in self._all(day, shop_key):
            b.orders += 1
            b.refunded_orders += refunded


async def earnings(db: AsyncSession, from_: date, to: date, shop_id: uuid.UUID | None = None) -> dict:
    start, end = bounds(from_, to)
    report = Report()
    names = dict((await db.execute(select(Shop.id, Shop.name))).all())

    # ── orders (snapshot) ──
    stmt = (select(Order.id, Order.shop_id, Order.paid_at, Order.created_at, Order.razorpay_payment_id,
                   Order.student_fee_paise, Order.vendor_commission_paise, Order.overall_cut_paise,
                   Order.gateway_fee_estimate_paise, Order.transfer_fee_estimate_paise)
            .where(Order.created_at >= start, Order.created_at < end,
                   or_(Order.paid_at.isnot(None), Order.status.in_(PAID_STATUSES))))
    if shop_id:
        stmt = stmt.where(Order.shop_id == shop_id)
    orders = (await db.execute(stmt)).all()
    taken_back = set()
    if orders:
        rows = (await db.execute(select(PaymentRefund.order_id, PaymentRefund.razorpay_payment_id)
                                 .where(PaymentRefund.order_id.in_([o.id for o in orders]),
                                        PaymentRefund.status.in_(REFUND_TAKES_BACK)))).all()
        paid_with = {o.id: o.razorpay_payment_id for o in orders}
        taken_back = {oid for oid, pid in rows if pid is None or paid_with.get(oid) in (None, pid)}
    for o in orders:
        day, key = _day(o.paid_at or o.created_at), str(o.shop_id)
        refunded = o.id in taken_back
        report.count(day, key, refunded)
        report.add(day, key, "transfer", o.transfer_fee_estimate_paise)
        if not refunded:
            report.add(day, key, "student_fees", o.student_fee_paise)
            report.add(day, key, "commission", o.vendor_commission_paise)
            report.add(day, key, "cut", o.overall_cut_paise)
            report.add(day, key, "gateway", o.gateway_fee_estimate_paise)

    # ── refund losses ──
    stmt = (select(PaymentRefund.created_at, PaymentRefund.gateway_fee_lost_paise, Order.shop_id)
            .join(Order, Order.id == PaymentRefund.order_id)
            .where(PaymentRefund.status.in_(REFUND_COSTS), PaymentRefund.created_at >= start,
                   PaymentRefund.created_at < end))
    if shop_id:
        stmt = stmt.where(Order.shop_id == shop_id)
    for created, lost, sid in (await db.execute(stmt)).all():
        report.add(_day(created), str(sid), "refund_losses", lost)

    # ── subscriptions paid ──
    stmt = (select(SubscriptionPeriod.paid_at, SubscriptionPeriod.amount_paise, SubscriptionPeriod.shop_id)
            .where(SubscriptionPeriod.status == "paid", SubscriptionPeriod.paid_at >= start,
                   SubscriptionPeriod.paid_at < end))
    if shop_id:
        stmt = stmt.where(SubscriptionPeriod.shop_id == shop_id)
    for paid_at, amount, sid in (await db.execute(stmt)).all():
        report.add(_day(paid_at), str(sid), "subscriptions", amount)

    # ── WhatsApp ──
    stmt = (select(WhatsAppMessageLog.created_at, WhatsAppMessageLog.cost_paise, WhatsAppMessageLog.shop_id)
            .where(WhatsAppMessageLog.created_at >= start, WhatsAppMessageLog.created_at < end))
    if shop_id:
        stmt = stmt.where(WhatsAppMessageLog.shop_id == shop_id)
    for created, cost, sid in (await db.execute(stmt)).all():
        report.add(_day(created), str(sid) if sid else NO_SHOP, "whatsapp", cost)

    def shop_name(key: str) -> str:
        if key == NO_SHOP:
            return "Not tied to a shop"
        return names.get(uuid.UUID(key), "Deleted shop")

    return {
        "from": from_.isoformat(), "to": to.isoformat(),
        "days": [{"date": d.isoformat(), **b.as_dict()} for d, b in sorted(report.days.items())],
        "months": [{"month": m, **b.as_dict()} for m, b in sorted(report.months.items())],
        "shops": sorted(({"shop_id": None if k == NO_SHOP else k, "shop_name": shop_name(k), **b.as_dict()}
                         for k, b in report.shops.items()), key=lambda r: (r["shop_id"] is None, r["shop_name"])),
        "totals": report.total.as_dict(),
    }


def previous_months(today: date, n: int) -> list[str]:
    """The n whole IST months before today's month, as YYYY-MM."""
    out, year, month = [], today.year, today.month
    for _ in range(n):
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
        out.append(f"{year:04d}-{month:02d}")
    return out


def suggested_price(avg_whatsapp_paise: Decimal, costs: PlatformCosts) -> int:
    """(average monthly WhatsApp cost + infra share) x (1 + margin), rounded up to the rupee."""
    raw = (avg_whatsapp_paise + costs.infra_share_paise) * (1 + Decimal(costs.margin_percent) / 100)
    return int((raw / 100).quantize(Decimal(1), rounding=ROUND_CEILING)) * 100


async def subscription_suggestions(db: AsyncSession, costs: PlatformCosts, today: date) -> list[dict]:
    """A suggested monthly price per visible shop. A suggestion only: nothing is changed."""
    months = previous_months(today, SUGGESTION_MONTHS)
    spent: dict[uuid.UUID, int] = defaultdict(int)
    for sid, cost in (await db.execute(select(WhatsAppMessageLog.shop_id, WhatsAppMessageLog.cost_paise)
                                       .where(WhatsAppMessageLog.month.in_(months),
                                              WhatsAppMessageLog.shop_id.isnot(None)))).all():
        spent[sid] += cost
    shops = (await db.execute(select(Shop).where(Shop.status != "hidden").order_by(Shop.name))).scalars().all()
    out = []
    for shop in shops:
        avg = Decimal(spent.get(shop.id, 0)) / SUGGESTION_MONTHS
        out.append({"shop_id": str(shop.id), "shop_name": shop.name, "plan": shop.plan,
                    "avg_whatsapp_paise": int(avg.quantize(Decimal(1), rounding=ROUND_CEILING)),
                    "infra_share_paise": costs.infra_share_paise, "margin_percent": str(costs.margin_percent),
                    "suggested_paise": suggested_price(avg, costs),
                    "current_paise": shop.subscription_monthly_paise})
    return out
