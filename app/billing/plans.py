"""
Shop earning plans over time (docs/earning-plans.md).

- A TRIAL shop whose trial_ends_on has passed moves to the next_plan the admin chose, the day
  after the trial's last day. The move is a conditional UPDATE (still trial, same next_plan),
  so two job runs switch a shop once, and it is audited with no admin (the system did it).
  A trial without a next plan, or moving to a subscription without a monthly amount, stays
  on trial and shows on "Needs attention" instead.
- Subscription periods are created and marked overdue (app/billing/subscriptions.py).
run_billing does both; the scheduler calls it every 15 minutes (app/jobs/scheduler.py).
"""
import logging
from datetime import date, datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.billing import subscriptions
from app.billing.config import load_costs
from app.jobs import locks
from app.jobs.locks import job_lock
from app.models import Shop
from app.slots.engine import IST

logger = logging.getLogger("app.billing.plans")


def switch_blocked(shop: Shop) -> str | None:
    """Why this trial can't switch by itself when it ends, or None."""
    if shop.next_plan is None:
        return "no next plan chosen"
    if shop.next_plan == "subscription" and shop.subscription_monthly_paise is None:
        return "no monthly amount set"
    return None


async def switch_ended_trials(db: AsyncSession, today: date) -> int:
    """Commits each switch with its audit row. Returns how many shops switched."""
    shops = (await db.execute(
        select(Shop).where(Shop.plan == "trial", Shop.trial_ends_on.isnot(None), Shop.trial_ends_on < today,
                           Shop.next_plan.isnot(None))
    )).scalars().all()
    switched = 0
    for shop in shops:
        if switch_blocked(shop):
            continue
        target = shop.next_plan
        won = (await db.execute(
            update(Shop)
            .where(Shop.id == shop.id, Shop.plan == "trial", Shop.next_plan == target)
            .values(plan=target, next_plan=None, plan_started_on=today)
            .returning(Shop.id)
            .execution_options(synchronize_session=False))).scalar_one_or_none()
        if won is None:
            await db.rollback()
            continue
        audit.record(db, None, "plan_switched_after_trial", entity_type="shop", entity_id=shop.id, shop_id=shop.id,
                     old={"plan": "trial", "next_plan": target, "trial_ends_on": shop.trial_ends_on},
                     new={"plan": target, "next_plan": None, "plan_started_on": today})
        await db.commit()
        logger.info(f"Shop {shop.id} moved from trial to {target}")
        switched += 1
    return switched


async def billing_tick(db: AsyncSession, today: date) -> dict:
    """One pass: trial switch-overs, new subscription periods, overdue periods. Commits."""
    switched = await switch_ended_trials(db, today)
    created = 0
    # populate_existing: a shop switched just above must be read as it is now, not as loaded before
    for shop in (await db.execute(select(Shop).where(Shop.plan == "subscription")
                                  .execution_options(populate_existing=True))).scalars().all():
        created += await subscriptions.ensure_periods(db, shop, today)
    overdue = await subscriptions.mark_overdue(db, today, (await load_costs(db)).subscription_grace_days)
    await db.commit()
    return {"switched": switched, "periods_created": created, "overdue": overdue}


async def run_billing(session_factory, now_utc: datetime) -> int:
    async with job_lock(session_factory, locks.BILLING) as got:
        if not got:
            return 0
        async with session_factory() as db:
            result = await billing_tick(db, now_utc.astimezone(IST).date())
    return sum(result.values())


def today_ist() -> date:
    return datetime.now(timezone.utc).astimezone(IST).date()
