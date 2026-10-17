"""
Subscription billing periods (docs/earning-plans.md).

A SUBSCRIPTION shop owes subscription_monthly_paise each month, counted from plan_started_on:
period n runs from start + n months to the day before start + n + 1 months and is due on its
first day. The amount is copied into the period when the period is created, so changing a
shop's price only affects later periods.

Status: due -> paid (link paid or "Mark paid"), due -> overdue (unpaid after due_on + grace
days, platform costs), overdue -> paid. Every change is a conditional UPDATE, so a webhook and
a "Mark paid" at the same moment can't both win, and paying twice records one payment.
No automatic pause in v1: overdue only shows on the admin's "Needs attention".
"""
import calendar
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.models import Shop, SubscriptionPeriod

logger = logging.getLogger("app.billing.subscriptions")

REFERENCE_PREFIX = "sub_"          # Razorpay reference_id of a subscription link: sub_<period id>
NOTE_KEY = "subscription_period_id"
MAX_NEW_PERIODS = 24               # a shop's anchor far in the past never creates hundreds of rows


def add_months(day: date, months: int) -> date:
    """Same day n months later, clamped to the month's last day (31 Jan + 1 month = 28/29 Feb)."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def period_bounds(anchor: date, n: int) -> tuple[date, date]:
    return add_months(anchor, n), add_months(anchor, n + 1) - timedelta(days=1)


async def ensure_periods(db: AsyncSession, shop: Shop, today: date) -> int:
    """Creates every missing period up to the one containing today. No commit. Returns how many."""
    if shop.plan != "subscription" or shop.subscription_monthly_paise is None or shop.plan_started_on is None:
        return 0
    have = set((await db.execute(select(SubscriptionPeriod.period_start)
                                 .where(SubscriptionPeriod.shop_id == shop.id))).scalars())
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    created = 0
    n = 0
    while created < MAX_NEW_PERIODS:
        start, end = period_bounds(shop.plan_started_on, n)
        if start > today:
            break
        n += 1
        if start in have:
            continue
        # Two runs at once: the unique (shop_id, period_start) keeps one row
        result = await db.execute(insert(SubscriptionPeriod).values(
            id=uuid.uuid4(), shop_id=shop.id, period_start=start, period_end=end, due_on=start,
            amount_paise=shop.subscription_monthly_paise, status="due",
            created_at=datetime.now(timezone.utc),
        ).on_conflict_do_nothing(index_elements=["shop_id", "period_start"]))
        created += result.rowcount or 0
    return created


async def mark_overdue(db: AsyncSession, today: date, grace_days: int) -> int:
    """due -> overdue once due_on + grace days has passed. No commit."""
    result = await db.execute(
        update(SubscriptionPeriod)
        .where(SubscriptionPeriod.status == "due",
               SubscriptionPeriod.due_on < today - timedelta(days=grace_days))
        .values(status="overdue")
        .execution_options(synchronize_session=False))
    return result.rowcount or 0


async def mark_paid(db: AsyncSession, period_id: uuid.UUID, *, via: str, note: str | None = None,
                    payment_id: str | None = None) -> bool:
    """due/overdue -> paid. False if it was already paid (nothing changes). No commit."""
    won = (await db.execute(
        update(SubscriptionPeriod)
        .where(SubscriptionPeriod.id == period_id, SubscriptionPeriod.status != "paid")
        .values(status="paid", paid_at=datetime.now(timezone.utc), paid_via=via, note=note,
                razorpay_payment_id=payment_id)
        .returning(SubscriptionPeriod.id)
        .execution_options(synchronize_session=False))).scalar_one_or_none()
    return won is not None


def period_id_from_payment(payload: dict) -> uuid.UUID | None:
    """The subscription period a Razorpay paid event is for, or None (an order payment)."""
    body = payload.get("payload") or {}
    link = (body.get("payment_link") or {}).get("entity") or {}
    payment = (body.get("payment") or {}).get("entity") or {}
    candidates = []
    for entity in (link, payment):
        notes = entity.get("notes")
        if isinstance(notes, dict):
            candidates.append(notes.get(NOTE_KEY))
    reference = link.get("reference_id")
    if isinstance(reference, str) and reference.startswith(REFERENCE_PREFIX):
        candidates.append(reference[len(REFERENCE_PREFIX):])
    for value in candidates:
        try:
            if value:
                return uuid.UUID(str(value))
        except ValueError:
            continue
    return None


async def record_link_payment(db: AsyncSession, payload: dict, period_id: uuid.UUID) -> str:
    """
    A paid subscription link. Commits. Returns "paid", "already_paid", "not_found" or
    "short_payment" (paid less than the period's amount: left as it is, for the admin).
    """
    period = await db.get(SubscriptionPeriod, period_id)
    if period is None:
        logger.error(f"Paid event for unknown subscription period {period_id}")
        return "not_found"
    payment = ((payload.get("payload") or {}).get("payment") or {}).get("entity") or {}
    paid = payment.get("amount")
    if isinstance(paid, int) and paid < period.amount_paise:
        logger.error(f"Subscription period {period_id} paid {paid} paise, owes {period.amount_paise}")
        return "short_payment"
    if not await mark_paid(db, period_id, via="link", payment_id=payment.get("id")):
        await db.rollback()
        return "already_paid"
    audit.record(db, None, "subscription_paid", entity_type="subscription", entity_id=period_id,
                 shop_id=period.shop_id, old={"status": period.status},
                 new={"status": "paid", "paid_via": "link", "amount_paise": period.amount_paise})
    await db.commit()
    return "paid"


def rupees(paise: int) -> Decimal:
    return Decimal(paise) / 100
