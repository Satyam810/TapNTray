"""
One run of a job at a time across all app instances.

job_lock opens its own session and takes pg_try_advisory_xact_lock(key) in it. The lock lives
until that session's transaction ends (when the `async with` block exits), however many times
the job's own work session commits in between. If another instance holds it, the job skips
this run. SQLite (tests) has no advisory locks and serializes writers anyway: always granted.
Even without the lock every order change is a conditional update, so nothing happens twice;
the lock just stops two instances doing the same work.
"""
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import text

EXPIRE_REQUESTS = 72001
EXPIRE_UNPAID = 72002
SEND_REMINDERS = 72003
MARK_NO_SHOWS = 72004
RETRY_REFUNDS = 72005
ACTIVATE_OLD_SCHEDULED = 72006
CLEANUP = 72007
BILLING = 72008


@asynccontextmanager
async def job_lock(session_factory, key: int) -> AsyncIterator[bool]:
    async with session_factory() as lock_session:
        if lock_session.bind.dialect.name != "postgresql":
            yield True
            return
        got = await lock_session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key})
        yield bool(got)
        # leaving the session rolls its transaction back, which releases the lock
