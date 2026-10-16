import logging
from datetime import datetime, timezone, timedelta
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func

from app.core.config import settings
from app.core.logging_utils import mask_phone
from app.models.rate_limit import RateLimitAttempt
from app.models.admin import AdminUser
from app.core.email import send_admin_email
from app.services.whatsapp import send_whatsapp_message

logger = logging.getLogger("app.core.rate_limiter")

async def cleanup_old_rate_limit_attempts(db: AsyncSession, hours: int = 48) -> int:
    """
    Deletes rate limit attempt records older than specified hours (default 48 hours).
    Keeps the database table lightweight on Neon free tier.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    stmt = delete(RateLimitAttempt).where(RateLimitAttempt.created_at < cutoff)
    res = await db.execute(stmt)
    await db.commit()
    deleted_count = res.rowcount or 0
    if deleted_count > 0:
        logger.info(f"Cleaned up {deleted_count} rate limit records older than {hours}h.")
    return deleted_count

def login_identifiers(client_ip: str, username: str | None) -> list[str]:
    """
    Identifiers a login attempt is counted against: the client IP, and the username
    (prefixed so it can never collide with an IP).
    """
    identifiers = [client_ip]
    if username and username.strip():
        identifiers.append(f"user:{username.strip().lower()}")
    return identifiers

async def enforce_and_record_login_attempt(
    db: AsyncSession,
    client_ip: str,
    username: str | None,
    endpoint: str,
    action_name: str,
    max_attempts: int = 5,
    window_minutes: int = 15
) -> list[RateLimitAttempt]:
    """
    Persists rate limit attempts in the database, keyed on BOTH client IP and username.
    - Raises 429 if either identifier already has max_attempts within the window.
    - Otherwise records the attempt BEFORE credentials are verified, so parallel guesses
      cannot slip past the limit. Call clear_login_attempt() after a successful login so
      only failed attempts keep counting.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=window_minutes)
    identifiers = login_identifiers(client_ip, username)

    for identifier in identifiers:
        count_stmt = select(func.count(RateLimitAttempt.id)).where(
            RateLimitAttempt.identifier == identifier,
            RateLimitAttempt.endpoint == endpoint,
            RateLimitAttempt.created_at >= cutoff
        )
        attempt_count = (await db.execute(count_stmt)).scalar() or 0
        if attempt_count >= max_attempts:
            kind = "username" if identifier.startswith("user:") else "IP"
            logger.warning(f"Rate limit exceeded by {kind} on {endpoint} ({attempt_count}/{max_attempts} attempts in {window_minutes}m).")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed {action_name} attempts. Locked for {window_minutes} minutes."
            )

    attempts = [
        RateLimitAttempt(identifier=identifier, endpoint=endpoint, action_name=action_name, created_at=now)
        for identifier in identifiers
    ]
    db.add_all(attempts)
    await db.commit()
    return attempts

async def clear_login_attempt(db: AsyncSession, attempts: list[RateLimitAttempt]) -> None:
    """Removes the attempt rows recorded for a login that turned out to be successful."""
    for attempt in attempts:
        await db.delete(attempt)
    await db.commit()

async def check_admin_login_anomaly_alert(db: AsyncSession, ip_address: str, username: str) -> None:
    """
    Anomaly Alerting: If 3+ failed admin login attempts occur within 1 hour,
    dispatches a WhatsApp security alert message to the Admin's registered phone number.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    
    # Query failed admin login attempts for this IP in past hour
    count_stmt = select(func.count(RateLimitAttempt.id)).where(
        RateLimitAttempt.identifier == ip_address,
        RateLimitAttempt.endpoint == "/admin/login",
        RateLimitAttempt.created_at >= cutoff
    )
    failed_count = (await db.execute(count_stmt)).scalar() or 0

    if failed_count >= 3:
        # Fetch super admin's registered phone number
        admin_stmt = select(AdminUser).where(AdminUser.admin_phone.isnot(None)).limit(1)
        admin_user = (await db.execute(admin_stmt)).scalar_one_or_none()
        
        target_phone = admin_user.admin_phone if admin_user and admin_user.admin_phone else settings.ADMIN_ALERT_PHONE
        await send_admin_email("Tap N Tray alert: failed admin logins",
                               f"{failed_count} failed admin logins in the past hour for username {username} "
                               f"from IP {ip_address}. If this wasn't you, check the admin password and TOTP secret.")
        if not target_phone:
            logger.warning(f"Repeated failed admin logins from IP {ip_address}, but no alert phone is configured; skipping WhatsApp alert.")
            return

        alert_msg = (
            f"🚨 *SECURITY ANOMALY ALERT — Tap N Tray Admin*\n\n"
            f"Multiple failed admin login attempts detected!\n"
            f"• Target Username: {username}\n"
            f"• Source IP: {ip_address}\n"
            f"• Failed Attempts: {failed_count} in the past 1 hour.\n\n"
            f"If this wasn't you, please verify your admin panel credentials and TOTP secret immediately."
        )
        logger.warning(f"Triggering WhatsApp anomaly alert to {mask_phone(target_phone)} for IP {ip_address}.")
        await send_whatsapp_message(target_phone, alert_msg)
