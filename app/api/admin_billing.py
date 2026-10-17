"""
Admin: earning plans, prices, costs, subscriptions and the earnings report (docs/earning-plans.md).

- /billing/settings, /billing/defaults, /billing/costs: the default student fee, commission and
  cut switches and values, and the platform's costs (gateway %, Route transfer fee, WhatsApp
  rates, subscription suggestion inputs, grace days). Saved in platform_settings.
- /billing/shops: each shop's plan, the plan it moves to after its trial, its own overrides and
  its monthly subscription amount.
- /billing/subscriptions: periods, "Mark paid" with a note, and a Razorpay link for the shop.
- /billing/calculate: the live calculator (same engine as real orders, app/billing/pricing.py).
- /earnings, /exports/earnings.csv: the report (app/billing/report.py).
Every change reaches new orders and new billing periods only (orders keep their snapshot,
periods their amount), and every write adds an audit row with the old and new values.
"""
import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.api.admin_platform import _range, csv_response
from app.api.deps import get_current_super_admin
from app.billing import subscriptions
from app.billing.config import (
    FeeOverride, FeeSettings, PlatformCosts, as_json, effective, load_costs, load_defaults, save_costs,
    save_defaults,
)
from app.billing.plans import switch_blocked, today_ist
from app.billing.pricing import PLANS, plan_rules, quote
from app.billing.report import earnings, subscription_suggestions
from app.core.config import settings
from app.core.database import get_db
from app.core.email import email_enabled
from app.models import AdminUser, Shop, SubscriptionPeriod
from app.services import razorpay_client
from app.services.razorpay_client import RazorpayError, to_paise

router = APIRouter(prefix="/admin", tags=["Admin earnings"])

Plan = Literal["trial", "commission", "subscription"]
NextPlan = Literal["commission", "subscription"]
MonthlyPaise = Annotated[int, Field(ge=0, le=10_000_000)]   # up to ₹1,00,000 a month
MAX_REPORT_DAYS = 366


def _not_found(what: str = "Shop") -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


def _validation_detail(err: ValidationError) -> str:
    return ". ".join(str(e.get("msg", "")).removeprefix("Value error, ") for e in err.errors())


# ── settings ──

@router.get("/billing/settings")
async def get_settings(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    return {
        "defaults": (await load_defaults(db)).model_dump(mode="json"),
        "costs": (await load_costs(db)).model_dump(mode="json"),
        "route_enabled": settings.RAZORPAY_ROUTE_ENABLED,
        "email_alerts": email_enabled(),
    }


@router.put("/billing/defaults")
async def put_defaults(payload: FeeSettings, db: AsyncSession = Depends(get_db),
                       admin: AdminUser = Depends(get_current_super_admin)):
    before = (await load_defaults(db)).model_dump(mode="json")
    after = payload.model_dump(mode="json")
    old = {k: v for k, v in before.items() if after[k] != v}
    if old:
        await save_defaults(db, payload)
        audit.record(db, admin, "pricing_defaults_updated", entity_type="platform", entity_id="pricing_defaults",
                     old=old, new={k: after[k] for k in old})
        await db.commit()
    return after


@router.put("/billing/costs")
async def put_costs(payload: PlatformCosts, db: AsyncSession = Depends(get_db),
                    admin: AdminUser = Depends(get_current_super_admin)):
    before = (await load_costs(db)).model_dump(mode="json")
    after = payload.model_dump(mode="json")
    old = {k: v for k, v in before.items() if after[k] != v}
    if old:
        await save_costs(db, payload)
        audit.record(db, admin, "platform_costs_updated", entity_type="platform", entity_id="platform_costs",
                     old=old, new={k: after[k] for k in old})
        await db.commit()
    return after


# ── shop plans ──

class PlanIn(BaseModel):
    """Any subset. pricing_override replaces the shop's whole override (null = defaults only)."""
    model_config = ConfigDict(extra="forbid")
    plan: Plan | None = None
    next_plan: NextPlan | None = None
    trial_ends_on: date | None = None
    pricing_override: FeeOverride | None = None
    subscription_monthly_paise: MonthlyPaise | None = None


def _routes(shop: Shop) -> bool:
    return bool(settings.RAZORPAY_ROUTE_ENABLED and shop.razorpay_account_id)


async def _plan_rows(db: AsyncSession, shop_ids: list[uuid.UUID] | None = None) -> list[dict]:
    defaults = await load_defaults(db)
    stmt = select(Shop).order_by(Shop.name)
    if shop_ids is not None:
        stmt = stmt.where(Shop.id.in_(shop_ids))
    shops = (await db.execute(stmt)).scalars().all()
    periods: dict[uuid.UUID, SubscriptionPeriod] = {}
    unpaid: dict[uuid.UUID, int] = {}
    if shops:
        for p in (await db.execute(select(SubscriptionPeriod)
                                   .where(SubscriptionPeriod.shop_id.in_([s.id for s in shops]))
                                   .order_by(SubscriptionPeriod.period_start))).scalars():
            periods[p.shop_id] = p                     # the latest one wins
            if p.status != "paid":
                unpaid[p.shop_id] = unpaid.get(p.shop_id, 0) + 1
    out = []
    for shop in shops:
        latest = periods.get(shop.id)
        out.append({
            "id": str(shop.id), "name": shop.name, "status": shop.status,
            "plan": shop.plan, "next_plan": shop.next_plan,
            "trial_ends_on": shop.trial_ends_on.isoformat() if shop.trial_ends_on else None,
            "plan_started_on": shop.plan_started_on.isoformat() if shop.plan_started_on else None,
            "pricing_override": FeeOverride(**(shop.pricing_override or {})).model_dump(mode="json", exclude_none=True),
            "effective": as_json(plan_rules(shop.plan, effective(defaults, shop.pricing_override))),
            "subscription_monthly_paise": shop.subscription_monthly_paise,
            "routes": _routes(shop),
            "switch_blocked": switch_blocked(shop) if shop.plan == "trial" and shop.trial_ends_on else None,
            "latest_period": None if latest is None else {
                "id": str(latest.id), "status": latest.status, "amount_paise": latest.amount_paise,
                "period_start": latest.period_start.isoformat(), "period_end": latest.period_end.isoformat()},
            "unpaid_periods": unpaid.get(shop.id, 0),
        })
    return out


@router.get("/billing/shops")
async def list_plans(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    return await _plan_rows(db)


@router.put("/billing/shops/{shop_id}")
async def put_plan(shop_id: uuid.UUID, payload: PlanIn, db: AsyncSession = Depends(get_db),
                   admin: AdminUser = Depends(get_current_super_admin)):
    shop = await db.get(Shop, shop_id)
    if shop is None:
        raise _not_found()
    values = payload.model_dump(exclude_unset=True)
    if "plan" in values and values["plan"] is None:
        raise HTTPException(status_code=422, detail="plan can't be empty")
    if "pricing_override" in values:
        override = payload.pricing_override.values() if payload.pricing_override else {}
        values["pricing_override"] = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in override.items()} or None
    plan = values.get("plan", shop.plan)
    if plan != "trial":
        values["next_plan"] = None                    # only a trial moves on by itself
    monthly = values.get("subscription_monthly_paise", shop.subscription_monthly_paise)
    if "subscription" in (plan, values.get("next_plan", shop.next_plan if plan == "trial" else None)) and monthly is None:
        raise HTTPException(status_code=422, detail="Set the monthly subscription amount first")
    # The shop's own values on top of the defaults must still leave the shop a payout
    merged = {**(await load_defaults(db)).model_dump(),
              **FeeOverride(**(values.get("pricing_override", shop.pricing_override) or {})).values()}
    try:
        FeeSettings(**merged)
    except ValidationError as err:
        raise HTTPException(status_code=422, detail=_validation_detail(err))
    if plan != shop.plan:
        values["plan_started_on"] = today_ist()       # subscription months count from here

    override_new = values.pop("pricing_override", shop.pricing_override)
    old, new = audit.changes(shop, values)
    if (shop.pricing_override or None) != override_new:      # compared as dicts, not as text
        old["pricing_override"], new["pricing_override"] = shop.pricing_override, override_new
    if new:
        for k, v in new.items():
            setattr(shop, k, v)
        audit.record(db, admin, "shop_plan_updated", entity_type="shop", entity_id=shop.id, shop_id=shop.id,
                     old=old, new=new)
        await db.flush()
        if shop.plan == "subscription":
            await subscriptions.ensure_periods(db, shop, today_ist())
        await db.commit()
    return (await _plan_rows(db, [shop.id]))[0]


# ── subscription periods ──

def _period_view(p: SubscriptionPeriod, shop_name: str) -> dict:
    return {"id": str(p.id), "shop_id": str(p.shop_id), "shop_name": shop_name,
            "period_start": p.period_start.isoformat(), "period_end": p.period_end.isoformat(),
            "due_on": p.due_on.isoformat(), "amount_paise": p.amount_paise, "status": p.status,
            "paid_at": p.paid_at.isoformat() if p.paid_at else None, "paid_via": p.paid_via, "note": p.note,
            "payment_link_url": p.payment_link_url}


@router.get("/billing/subscriptions")
async def list_periods(shop_id: uuid.UUID | None = None,
                       status_: Literal["due", "paid", "overdue"] | None = Query(None, alias="status"),
                       db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    stmt = (select(SubscriptionPeriod, Shop.name).join(Shop, Shop.id == SubscriptionPeriod.shop_id)
            .order_by(SubscriptionPeriod.due_on.desc(), Shop.name).limit(500))
    if shop_id:
        stmt = stmt.where(SubscriptionPeriod.shop_id == shop_id)
    if status_:
        stmt = stmt.where(SubscriptionPeriod.status == status_)
    return [_period_view(p, name) for p, name in (await db.execute(stmt)).all()]


async def _period_or_404(db: AsyncSession, period_id: uuid.UUID) -> tuple[SubscriptionPeriod, str]:
    row = (await db.execute(select(SubscriptionPeriod, Shop.name).join(Shop, Shop.id == SubscriptionPeriod.shop_id)
                            .where(SubscriptionPeriod.id == period_id)
                            .execution_options(populate_existing=True))).one_or_none()
    if row is None:
        raise _not_found("Billing period")
    return row[0], row[1]


class MarkPaidIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@router.post("/billing/subscriptions/{period_id}/mark-paid")
async def mark_period_paid(period_id: uuid.UUID, payload: MarkPaidIn, db: AsyncSession = Depends(get_db),
                           admin: AdminUser = Depends(get_current_super_admin)):
    period, _ = await _period_or_404(db, period_id)
    was = period.status
    if not await subscriptions.mark_paid(db, period_id, via="manual", note=payload.note):
        await db.rollback()
        raise HTTPException(status_code=409, detail="This period is already paid")
    audit.record(db, admin, "subscription_marked_paid", entity_type="subscription", entity_id=period_id,
                 shop_id=period.shop_id, old={"status": was},
                 new={"status": "paid", "amount_paise": period.amount_paise, "note": payload.note})
    await db.commit()
    period, name = await _period_or_404(db, period_id)
    return _period_view(period, name)


@router.post("/billing/subscriptions/{period_id}/payment-link")
async def period_payment_link(period_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                              admin: AdminUser = Depends(get_current_super_admin)):
    """One link per period: asking again returns the same link."""
    period, name = await _period_or_404(db, period_id)
    if period.status == "paid":
        raise HTTPException(status_code=409, detail="This period is already paid")
    if period.payment_link_url:
        return _period_view(period, name)
    try:
        link_id, url = await razorpay_client.get_razorpay_client().create_billing_link(
            reference_id=f"{subscriptions.REFERENCE_PREFIX}{period.id}", amount=subscriptions.rupees(period.amount_paise),
            description=f"Tap N Tray subscription, {name}, {period.period_start:%d %b} to {period.period_end:%d %b %Y}"[:250],
            notes={subscriptions.NOTE_KEY: str(period.id), "shop_id": str(period.shop_id)})
    except (RazorpayError, razorpay_client.PaymentConfigError) as err:
        raise HTTPException(status_code=502, detail=f"Razorpay didn't create the link: {err}")
    saved = (await db.execute(
        update(SubscriptionPeriod)
        .where(SubscriptionPeriod.id == period_id, SubscriptionPeriod.razorpay_payment_link_id.is_(None))
        .values(razorpay_payment_link_id=link_id, payment_link_url=url)
        .returning(SubscriptionPeriod.id).execution_options(synchronize_session=False))).scalar_one_or_none()
    if saved is None:              # another click got there first: keep that link
        await db.rollback()
    else:
        audit.record(db, admin, "subscription_link_created", entity_type="subscription", entity_id=period_id,
                     shop_id=period.shop_id, new={"amount_paise": period.amount_paise, "link": url})
        await db.commit()
    period, name = await _period_or_404(db, period_id)
    return _period_view(period, name)


# ── calculator ──

class CalculateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: Plan = "commission"
    amount: Annotated[Decimal, Field(ge=0, le=100000, max_digits=8, decimal_places=2)] = Decimal(100)
    shop_id: uuid.UUID | None = None
    draft: FeeOverride | None = None      # unsaved values from the form, on top of everything else
    route: bool | None = None             # None: Route as it is (platform switch and the shop's account)


@router.post("/billing/calculate")
async def calculate(payload: CalculateIn, db: AsyncSession = Depends(get_db),
                    admin: AdminUser = Depends(get_current_super_admin)):
    if payload.plan not in PLANS:
        raise HTTPException(status_code=422, detail="Unknown plan")
    defaults = await load_defaults(db)
    costs = await load_costs(db)
    override: dict = {}
    route = settings.RAZORPAY_ROUTE_ENABLED
    if payload.shop_id:
        shop = await db.get(Shop, payload.shop_id)
        if shop is None:
            raise _not_found()
        override = FeeOverride(**(shop.pricing_override or {})).values()
        route = _routes(shop)
    if payload.draft:
        override = {**override, **payload.draft.values()}
    if payload.route is not None:
        route = payload.route
    try:
        FeeSettings(**{**defaults.model_dump(), **override})
    except ValidationError as err:
        raise HTTPException(status_code=422, detail=_validation_detail(err))
    q = quote(to_paise(payload.amount), effective(defaults, override), plan=payload.plan,
              gateway_percent=costs.gateway_fee_percent,
              transfer_fee_paise=costs.route_transfer_fee_paise if route else 0)
    return {**q.as_dict(), "razorpay_takes_paise": q.gateway_fee_estimate_paise + q.transfer_fee_estimate_paise,
            "route": route, "loss": q.platform_net_paise < 0}


# ── report ──

@router.get("/earnings")
async def earnings_report(from_: date | None = Query(None, alias="from"), to: date | None = None,
                          shop_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                          admin: AdminUser = Depends(get_current_super_admin)):
    from_, to, _, _ = _range(from_, to, MAX_REPORT_DAYS, default_days=30)
    data = await earnings(db, from_, to, shop_id)
    data["suggestions"] = await subscription_suggestions(db, await load_costs(db), today_ist())
    return data


CSV_COLUMNS = (("orders", "Paid orders"), ("refunded_orders", "Refunded orders"),
               ("student_fees", "Student fees"), ("commission", "Commission"), ("cut", "Overall cut"),
               ("subscriptions", "Subscriptions"), ("income", "Income"), ("gateway", "Gateway fees (est.)"),
               ("transfer", "Transfer fees (est.)"), ("refund_losses", "Refund losses"),
               ("whatsapp", "WhatsApp"), ("costs", "Costs"), ("net", "Net"))
MONEY = {k for k, _ in CSV_COLUMNS} - {"orders", "refunded_orders"}


@router.get("/exports/earnings.csv")
async def export_earnings(from_: date | None = Query(None, alias="from"), to: date | None = None,
                          shop_id: uuid.UUID | None = None, group: Literal["day", "month", "shop"] = "day",
                          db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    from_, to, _, _ = _range(from_, to, MAX_REPORT_DAYS, default_days=30)
    data = await earnings(db, from_, to, shop_id)
    first = {"day": ("date", "Date (IST)"), "month": ("month", "Month"), "shop": ("shop_name", "Shop")}[group]
    rows = {"day": data["days"], "month": data["months"], "shop": data["shops"]}[group]
    fmt = lambda k, v: f"{Decimal(v) / 100:.2f}" if k in MONEY else v   # noqa: E731
    body = [[r[first[0]], *[fmt(k, r[k]) for k, _ in CSV_COLUMNS]] for r in rows]
    body.append(["Total", *[fmt(k, data["totals"][k]) for k, _ in CSV_COLUMNS]])
    return csv_response([first[1], *[label + (" (INR)" if k in MONEY else "") for k, label in CSV_COLUMNS]], body,
                        f"earnings-by-{group}-{from_}-to-{to}.csv")
