"""
The one scheduler. Every background job is registered here, once, with max_instances=1 (no
overlapping runs inside one app instance); the advisory lock in each job stops two app
instances from running it at the same time.
"""
import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.database import AsyncSessionLocal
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
)


def _runner(job):
    async def run() -> None:
        try:
            await job(AsyncSessionLocal, datetime.now(timezone.utc))
        except Exception as err:
            logger.error(f"Job {job.__name__} failed: {err}", exc_info=True)
    return run


def build_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()
    for job, seconds in SCHEDULE:
        scheduler.add_job(_runner(job), "interval", seconds=seconds, id=job.__name__,
                          max_instances=1, coalesce=True)
    return scheduler
