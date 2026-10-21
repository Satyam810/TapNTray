"""
Admin: platform screens (docs/plans/admin-panel.md, "Platform" and "Data quality").

- Overview figures and what needs a person; campus-wide pause/resume of ordering.
- Analytics: paid orders and item revenue per shop per IST day; slot heatmap (pickup hour x
  weekday); no-shows per masked phone. Revenue follows the vendor reports: item totals, not the
  checkout amount (that includes the gateway fee).
- Audit viewer with filters; CSV exports. Every CSV cell that starts with = + - @ tab or CR gets
  a leading ' so a spreadsheet never runs it as a formula.
- Data quality: the vendor menu check (app/api/menu.menu_problems) across every visible shop.
"""
import csv
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.admin import audit
from app.admin.platform import ordering_paused, set_ordering_paused
from app.api.deps import get_current_super_admin
from app.api.menu import menu_problems
from app.api.shop_reports import PAID_STATUSES
from app.billing.plans import switch_blocked
from app.core.config import settings
from app.core.database import get_db
from app.core.logging_utils import mask_phone
from app.models import (
    AdminUser, AuditLog, Order, OrderItem, OrderStatus, PaymentRefund, Shop, ShopOpeningHours, Staff,
    SubscriptionPeriod, VendorLead,
)
from app.slots.engine import IST

router = APIRouter(prefix="/admin", tags=["Admin platform"])

MAX_ANALYTICS_DAYS = 92
MAX_HEATMAP_DAYS = 31
RISKY_FIRST = ("=", "+", "-", "@", "\t", "\r")
STUCK_REFUND = timedelta(minutes=10)
TRIAL_NOTICE = timedelta(days=7)


def csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(RISKY_FIRST) else text


def csv_response(header: list[str], rows: list[list], filename: str) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows([[csv_cell(v) for v in row] for row in rows])
    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _range(from_: date | None, to: date | None, max_days: int, default_days: int = 7) -> tuple[date, date, datetime, datetime]:
    to = to or datetime.now(IST).date()
    from_ = from_ or to - timedelta(days=default_days - 1)
    if from_ > to:
        raise HTTPException(status_code=422, detail="The start date is after the end date")
    if (to - from_).days + 1 > max_days:
        raise HTTPException(status_code=422, detail=f"Pick {max_days} days or fewer")
    start = datetime.combine(from_, time.min, tzinfo=IST).astimezone(timezone.utc)
    end = datetime.combine(to + timedelta(days=1), time.min, tzinfo=IST).astimezone(timezone.utc)
    return from_, to, start, end


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _paid_orders(db: AsyncSession, start: datetime, end: datetime, shop_id: uuid.UUID | None = None):
    """(order, shop name, item total) of paid orders created in [start, end)."""
    totals = (select(OrderItem.order_id, func.sum(OrderItem.qty * OrderItem.price_at_order_time).label("total"))
              .group_by(OrderItem.order_id).subquery())
    stmt = (
        select(Order, Shop.name, func.coalesce(totals.c.total, 0))
        .join(Shop, Shop.id == Order.shop_id)
        .outerjoin(totals, totals.c.order_id == Order.id)
        .where(Order.created_at >= start, Order.created_at < end,
               or_(Order.paid_at.isnot(None), Order.status.in_(PAID_STATUSES)))
        .order_by(Order.created_at)
    )
    if shop_id:
        stmt = stmt.where(Order.shop_id == shop_id)
    return (await db.execute(stmt)).all()


def _ist_day(order: Order) -> date:
    return _utc(order.paid_at or order.created_at).astimezone(IST).date()


# ── overview and switches ──

@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    today = datetime.now(IST).date()
    _, _, start, end = _range(today, today, 1)
    paid = await _paid_orders(db, start, end)
    shops = (await db.execute(select(Shop).order_by(Shop.name))).scalars().all()
    with_hours = set((await db.execute(select(distinct(ShopOpeningHours.shop_id)))).scalars())
    with_login = set((await db.execute(select(distinct(Staff.shop_id)).where(Staff.is_active.is_(True)))).scalars())
    stuck = (await db.execute(
        select(PaymentRefund, Order.order_number, Shop.name)
        .join(Order, Order.id == PaymentRefund.order_id).join(Shop, Shop.id == Order.shop_id)
        .where(or_(PaymentRefund.status == "failed",
                   (PaymentRefund.status == "pending")
                   & (PaymentRefund.created_at < datetime.now(timezone.utc) - STUCK_REFUND)))
        .order_by(PaymentRefund.created_at)
    )).all()
    return {
        "orders_today": len(paid),
        "revenue_today": f"{sum((Decimal(t) for _, _, t in paid), Decimal(0)):.2f}",
        "shops_by_status": {s: sum(1 for shop in shops if shop.status == s) for s in ("onboarded", "demo", "hidden")},
        "hours_not_set": [{"id": str(s.id), "name": s.name} for s in shops
                          if s.id not in with_hours and s.status != "hidden"],
        "refunds_needing_attention": [
            {"id": str(r.id), "order_id": str(r.order_id), "order_number": number, "shop_name": shop_name,
             "amount": f"{r.amount:.2f}", "status": r.status, "last_error": r.last_error}
            for r, number, shop_name in stuck],
        "shops_without_login": [{"id": str(s.id), "name": s.name} for s in shops
                                if s.id not in with_login and s.status != "hidden"],
        "new_leads": await db.scalar(select(func.count(VendorLead.id)).where(VendorLead.status == "new")),
        "ordering_paused": await ordering_paused(db),
        "flagged_items": await _flagged(db, [s for s in shops if s.status != "hidden"]),
        # Trial ends within TRIAL_NOTICE (or ended and couldn't switch): the plan it moves to, or
        # why it can't move by itself (app/billing/plans.py)
        "trials_ending": [{"id": str(s.id), "name": s.name, "trial_ends_on": s.trial_ends_on.isoformat(),
                           "next_plan": s.next_plan, "blocked": switch_blocked(s)}
                          for s in sorted(shops, key=lambda s: (s.trial_ends_on or today, s.name))
                          if s.plan == "trial" and s.trial_ends_on is not None and s.status != "hidden"
                          and s.trial_ends_on <= today + TRIAL_NOTICE],
        "subscriptions_overdue": [
            {"id": str(p.id), "shop_id": str(p.shop_id), "shop_name": name, "amount_paise": p.amount_paise,
             "due_on": p.due_on.isoformat(), "period_start": p.period_start.isoformat()}
            for p, name in (await db.execute(
                select(SubscriptionPeriod, Shop.name).join(Shop, Shop.id == SubscriptionPeriod.shop_id)
                .where(SubscriptionPeriod.status == "overdue").order_by(SubscriptionPeriod.due_on))).all()],
        # Route on but no linked account: these shops' payments stay with the platform (no transfer)
        "route_without_account": [{"id": str(s.id), "name": s.name} for s in shops
                                  if settings.RAZORPAY_ROUTE_ENABLED and s.status == "onboarded"
                                  and not s.razorpay_account_id],
    }


class PauseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool


@router.get("/platform/ordering")
async def get_ordering(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    return {"paused": await ordering_paused(db)}


@router.put("/platform/ordering")
async def put_ordering(payload: PauseIn, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    was = await ordering_paused(db)
    if was != payload.paused:
        await set_ordering_paused(db, payload.paused)
        audit.record(db, admin, "ordering_paused" if payload.paused else "ordering_resumed", entity_type="platform",
                     entity_id="ordering", old={"paused": was}, new={"paused": payload.paused})
        await db.commit()
    return {"paused": payload.paused}


# ── overview stats (dashboards v6) ──

STATS_DAYS = 7
LIVE_ROWS = 8
LIVE_STATUSES = (OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready, OrderStatus.picked_up)


def _pct_change(now: int | float | None, before: int | float | None) -> int | None:
    """Whole-percent change, or None when there's nothing to compare with."""
    if now is None or not before:
        return None
    return round((now - before) * 100 / before)


MIN_READY_FOR_PCT = 5   # "Ready on time" needs this many orders marked ready in a day to mean anything


def _pct(pair: tuple[int, int] | None) -> int | None:
    """(on time, marked ready) as a whole percent; None below MIN_READY_FOR_PCT orders."""
    return round(pair[0] * 100 / pair[1]) if pair and pair[1] >= MIN_READY_FOR_PCT else None


async def _ready_on_time(db: AsyncSession, start: datetime, end: datetime) -> dict[date, tuple[int, int]]:
    """IST day -> (orders marked ready that day on or before their ready-by time, all marked ready that day)."""
    out: dict[date, tuple[int, int]] = {}
    for at, ready_by in (await db.execute(
        select(AuditLog.created_at, Order.ready_by).join(Order, Order.id == AuditLog.order_id)
        .where(AuditLog.action == "marked_ready", AuditLog.created_at >= start, AuditLog.created_at < end,
               Order.ready_by.isnot(None))
    )).all():
        day = _utc(at).astimezone(IST).date()
        on_time, total = out.get(day, (0, 0))
        out[day] = (on_time + (_utc(at) <= _utc(ready_by)), total + 1)
    return out


@router.get("/overview/stats")
async def overview_stats(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    """
    Read-only figures for the Overview cards. Days are IST. "Same time last week" counts the same
    weekday a week ago up to the same clock time, so a morning never looks worse than a whole day.
    Paid orders and revenue follow /admin/overview (item totals of paid orders, by order time).
    Ready on time = marked ready at or before the order's ready-by time, as a percentage only from
    MIN_READY_FOR_PCT orders marked ready that day (fewer: null). Nothing here is estimated:
    a figure without data is null and the card hides that part.
    """
    from app.api.admin_orders import _row as order_row
    from app.slots.availability import open_shop_ids

    now = datetime.now(timezone.utc)
    today = now.astimezone(IST).date()
    first = today - timedelta(days=STATS_DAYS - 1)
    _, _, start, end = _range(first, today, STATS_DAYS)
    by_day: dict[date, list] = {first + timedelta(days=i): [0, Decimal(0)] for i in range(STATS_DAYS)}
    for order, _name, total in await _paid_orders(db, start, end):
        day = _utc(order.created_at).astimezone(IST).date()
        if day in by_day:
            by_day[day][0] += 1
            by_day[day][1] += Decimal(total)

    _, _, today_start, _ = _range(today, today, 1)
    week_ago = today - timedelta(days=7)
    _, _, ago_start, _ = _range(week_ago, week_ago, 1)
    ago = await _paid_orders(db, ago_start, now - timedelta(days=7))
    ago_orders, ago_revenue = len(ago), sum((Decimal(t) for _, _, t in ago), Decimal(0))

    ready = await _ready_on_time(db, start, end)
    ready_ago = await _ready_on_time(db, ago_start, now - timedelta(days=7))

    onboarded = (await db.execute(
        select(Shop).where(Shop.status == "onboarded", Shop.is_active.is_(True)))).scalars().all()
    open_now = await open_shop_ids(db, onboarded, now)
    late_now = await db.scalar(select(func.count(Order.id)).where(
        Order.status.in_((OrderStatus.confirmed, OrderStatus.preparing)), Order.ready_by < now))

    live = (await db.execute(
        select(Order, Shop.name).join(Shop, Shop.id == Order.shop_id)
        .options(selectinload(Order.order_items))
        .where(Order.status.in_(LIVE_STATUSES), Order.created_at >= today_start)
        .order_by(Order.updated_at.desc()).limit(LIVE_ROWS))).all()

    days = sorted(by_day)
    orders_today, revenue_today = by_day[today]
    on_time_today, on_time_ago = _pct(ready.get(today)), _pct(ready_ago.get(week_ago))
    return {
        "days": [{"date": d.isoformat(), "orders": by_day[d][0], "revenue": f"{by_day[d][1]:.2f}",
                  "ready_on_time_pct": _pct(ready.get(d))} for d in days],
        "orders_today": orders_today,
        "orders_vs_last_week_pct": _pct_change(orders_today, ago_orders),
        "revenue_today": f"{revenue_today:.2f}",
        "revenue_vs_last_week_pct": _pct_change(float(revenue_today), float(ago_revenue)),
        "shops_open_now": len(open_now),
        "shops_onboarded": len(onboarded),
        "ready_on_time_pct": on_time_today,
        "ready_today": ready.get(today, (0, 0))[1],
        "ready_on_time_vs_last_week": None if on_time_today is None or on_time_ago is None else on_time_today - on_time_ago,
        "late_now": late_now or 0,
        "live_orders": [order_row(order, name) for order, name in live],
    }


# ── analytics ──

@router.get("/analytics")
async def analytics(from_: date | None = Query(None, alias="from"), to: date | None = None,
                    shop_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                    admin: AdminUser = Depends(get_current_super_admin)):
    from_, to, start, end = _range(from_, to, MAX_ANALYTICS_DAYS)
    cells: dict[tuple[date, uuid.UUID], dict] = {}
    for order, shop_name, total in await _paid_orders(db, start, end, shop_id):
        cell = cells.setdefault((_ist_day(order), order.shop_id),
                                {"shop_name": shop_name, "orders": 0, "revenue": Decimal(0)})
        cell["orders"] += 1
        cell["revenue"] += Decimal(total)
    days = [{"date": d.isoformat(), "shop_id": str(s), "shop_name": c["shop_name"], "orders": c["orders"],
             "revenue": f"{c['revenue']:.2f}"} for (d, s), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[1]["shop_name"]))]
    return {"from": from_.isoformat(), "to": to.isoformat(), "days": days,
            "totals": {"orders": sum(c["orders"] for c in cells.values()),
                       "revenue": f"{sum((c['revenue'] for c in cells.values()), Decimal(0)):.2f}"}}


@router.get("/slots/heatmap")
async def slot_heatmap(from_: date | None = Query(None, alias="from"), to: date | None = None,
                       shop_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    """Paid orders by pickup hour (ready_by, IST) and weekday (0 = Monday)."""
    from_, to, start, end = _range(from_, to, MAX_HEATMAP_DAYS)
    counts: dict[tuple[int, int], int] = {}
    for order, _name, _total in await _paid_orders(db, start, end, shop_id):
        at = _utc(order.ready_by or order.pickup_time or order.created_at).astimezone(IST)
        counts[(at.weekday(), at.hour)] = counts.get((at.weekday(), at.hour), 0) + 1
    return {"from": from_.isoformat(), "to": to.isoformat(),
            "cells": [{"weekday": wd, "hour": hr, "orders": n} for (wd, hr), n in sorted(counts.items())]}


@router.get("/no-shows")
async def no_shows(days: int = Query(30, ge=1, le=365), min_: int = Query(1, alias="min", ge=1, le=100),
                   db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await db.execute(
        select(Order.phone_number, func.count(Order.id), func.max(Order.updated_at))
        .where(Order.status == OrderStatus.abandoned, Order.updated_at >= since, Order.phone_number.isnot(None))
        .group_by(Order.phone_number)
        .having(func.count(Order.id) >= min_)
        .order_by(func.count(Order.id).desc(), func.max(Order.updated_at).desc())
        .limit(200)
    )).all()
    return [{"phone_masked": mask_phone(phone), "no_shows": n, "last_no_show_at": _utc(last).isoformat()}
            for phone, n, last in rows]


# ── audit ──

@router.get("/audit")
async def audit_log(entity_type: str | None = Query(None, max_length=30), admin_name: str | None = Query(None, alias="admin", max_length=60),
                    shop_id: uuid.UUID | None = None, from_: date | None = Query(None, alias="from"),
                    to: date | None = None, q: str | None = Query(None, max_length=100),
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    stmt = (
        select(AuditLog, AdminUser.username, Staff.username, Shop.name)
        .outerjoin(AdminUser, AdminUser.id == AuditLog.admin_id)
        .outerjoin(Staff, Staff.id == AuditLog.staff_id)
        .outerjoin(Shop, Shop.id == AuditLog.shop_id)
    )
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if admin_name:
        stmt = stmt.where(AdminUser.username == admin_name)
    if shop_id:
        stmt = stmt.where(AuditLog.shop_id == shop_id)
    if from_ or to:
        _, _, start, end = _range(from_ or to, to or from_, 3660)
        stmt = stmt.where(AuditLog.created_at >= start, AuditLog.created_at < end)
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.entity_id.ilike(like),
                              AuditLog.new_value.ilike(like), AuditLog.old_value.ilike(like)))
    rows = (await db.execute(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id).limit(limit).offset(offset))).all()
    return [{"id": str(log.id), "created_at": _utc(log.created_at).isoformat(), "admin_username": admin_user,
             "staff_username": staff_user, "action": log.action, "entity_type": log.entity_type,
             "entity_id": log.entity_id, "shop_id": str(log.shop_id) if log.shop_id else None, "shop_name": shop_name,
             "order_id": str(log.order_id) if log.order_id else None,
             "old_value": log.old_value, "new_value": log.new_value}
            for log, admin_user, staff_user, shop_name in rows]


# ── exports ──

@router.get("/exports/orders.csv")
async def export_orders(from_: date | None = Query(None, alias="from"), to: date | None = None,
                        shop_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                        admin: AdminUser = Depends(get_current_super_admin)):
    from_, to, start, end = _range(from_, to, MAX_ANALYTICS_DAYS)
    stmt = (select(Order, Shop.name).join(Shop, Shop.id == Order.shop_id)
            .where(Order.created_at >= start, Order.created_at < end).order_by(Order.created_at))
    if shop_id:
        stmt = stmt.where(Order.shop_id == shop_id)
    rows = [[_utc(o.created_at).astimezone(IST).strftime("%Y-%m-%d %H:%M"), shop_name, o.order_number,
             o.status.value, f"{o.checkout_amount:.2f}" if o.checkout_amount is not None else "",
             mask_phone(o.phone_number)]
            for o, shop_name in (await db.execute(stmt)).all()]
    return csv_response(["Placed (IST)", "Shop", "Order #", "Status", "Amount (INR)", "Phone"], rows,
                        f"orders-{from_}-to-{to}.csv")


@router.get("/exports/revenue.csv")
async def export_revenue(from_: date | None = Query(None, alias="from"), to: date | None = None,
                         db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    data = await analytics(from_=from_, to=to, shop_id=None, db=db, admin=admin)
    rows = [[d["date"], d["shop_name"], d["orders"], d["revenue"]] for d in data["days"]]
    return csv_response(["Date (IST)", "Shop", "Paid orders", "Item revenue (INR)"], rows,
                        f"revenue-{data['from']}-to-{data['to']}.csv")


# ── data quality ──

async def _flagged(db: AsyncSession, shops: list[Shop]) -> list[dict]:
    flagged = []
    for shop in shops:
        problems = await menu_problems(db, shop.id)
        if problems:
            flagged.append({"shop_id": str(shop.id), "shop_name": shop.name,
                            "problems": [p.model_dump(mode="json") for p in problems]})
    return flagged


@router.get("/menu-check")
async def menu_check(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    shops = (await db.execute(select(Shop).where(Shop.status != "hidden").order_by(Shop.name))).scalars().all()
    return await _flagged(db, list(shops))
