"""
Admin alerts: an email (when SMTP is set, app/core/email.py) and one WhatsApp text to the admin,
at most once per key per period.

The period is enforced with rate_limit_attempts rows (endpoint "admin_alert", identifier = key),
so restarts and a second instance don't repeat an alert. Every alert is also logged at ERROR,
which reaches Sentry when SENTRY_DSN is set. WhatsApp free text only arrives if the admin
messaged the bot in the last 24 hours, so email (or Sentry and the logs) is the dependable
channel and WhatsApp the second one.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.email import send_admin_email
from app.core.logging_utils import mask_phone
from app.models import AdminUser, RateLimitAttempt

logger = logging.getLogger("app.core.alerts")

ENDPOINT = "admin_alert"


async def alert_admin(session_factory, key: str, text: str, every: timedelta) -> bool:
    """
    Sends `text` unless an alert with this key went out within `every`. Uses its own session
    from `session_factory`, so it never commits a caller's work. True if an email or a WhatsApp
    message was sent.
    """
    logger.error(f"Admin alert [{key}]: {text}")
    async with session_factory() as db:
        return await _alert(db, key, text, every)


async def _alert(db: AsyncSession, key: str, text: str, every: timedelta) -> bool:
    since = datetime.now(timezone.utc) - every
    recent = await db.scalar(select(func.count(RateLimitAttempt.id)).where(
        RateLimitAttempt.identifier == key, RateLimitAttempt.endpoint == ENDPOINT,
        RateLimitAttempt.created_at >= since))
    if recent:
        return False
    db.add(RateLimitAttempt(identifier=key, endpoint=ENDPOINT, action_name="alert",
                            created_at=datetime.now(timezone.utc)))
    await db.commit()
    emailed = await send_admin_email(f"Tap N Tray alert: {key}", text)
    admin_phone = await db.scalar(select(AdminUser.admin_phone).where(AdminUser.admin_phone.isnot(None)).limit(1))
    target = settings.ADMIN_ALERT_PHONE or admin_phone
    if not target:
        if not emailed:
            logger.warning(f"No admin alert phone or email configured; alert [{key}] only logged.")
        return emailed
    from app.services.whatsapp import send_whatsapp_message   # avoids an import cycle at startup
    try:
        await send_whatsapp_message(target, f"Tap N Tray alert: {text}")
    except Exception as err:
        logger.error(f"Admin alert [{key}] to {mask_phone(target)} failed: {err}")
        return emailed
    return True
