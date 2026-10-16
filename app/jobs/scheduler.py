"""
The one scheduler. Every background job is registered here, once, with max_instances=1 (no
overlapping runs inside one app instance); the advisory lock in each job stops two app
instances from running it at the same time.

A failing job is logged (Sentry, when on) and alerts the admin at most once per job every
JOB_FAILURE_ALERT_MINUTES (app/core/alerts.py), so a job failing every 15 seconds sends one alert.
"""
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core import alerts
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.billing.plans import run_billing
from app.jobs import orders as jobs

logger = logging.getLogger("app.jobs.scheduler")

# (job, every N seconds)
SCHEDULE = (
    (jobs.expire_requests, 15),
    (jobs.expire_unpaid, 15),
    (jobs.send_reminders, 60),
    (jobs.mark_no_shows, 60),
    (jobs.activate_old_scheduled, 30),
    (jobs.retry_refunds, 120),
    (jobs.cleanup, 12 * 60 * 60),
    (run_billing, 15 * 60),   # trial switch-over, subscription periods (app/billing/plans.py)
)


def _runner(job):
    async def run() -> None:
        try:
            await job(AsyncSessionLocal, datetime.now(timezone.utc))
        except Exception as err:
            logger.error(f"Job {job.__name__} failed: {err}", exc_info=True)
            await _alert_failure(job.__name__, err)
    return run


async def _alert_failure(name: str, err: Exception) -> None:
    try:
        await alerts.alert_admin(AsyncSessionLocal, f"job:{name}",
                                 f"background job {name} failed ({type(err).__name__}). Check the logs.",
                                 timedelta(minutes=settings.JOB_FAILURE_ALERT_MINUTES))
    except Exception as alert_err:   # never let the alert break the scheduler
        logger.error(f"Alert for failed job {name} could not be sent: {alert_err}")


def build_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()
    for job, seconds in SCHEDULE:
        scheduler.add_job(_runner(job), "interval", seconds=seconds, id=job.__name__,
                          max_instances=1, coalesce=True)
    return scheduler
