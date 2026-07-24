import logging
from datetime import datetime, timezone, timedelta
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func

from app.models.rate_limit import RateLimitAttempt
from app.models.admin import AdminUser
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

async def check_and_record_rate_limit(
    db: AsyncSession,
    identifier: str,
    endpoint: str,
    action_name: str,
    max_attempts: int = 5,
    window_minutes: int = 15,
    is_failed_attempt: bool = True
) -> None:
    """
    Persists rate limit attempts in PostgreSQL database.
    - Scopes by IP address for /admin/login, /admin/verify-pin, /staff/login.
    - Scopes by Student Phone Number for /webhook/whatsapp to prevent Meta server IP lockouts.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=window_minutes)

    # 1. Query failed attempt count within window
    count_stmt = select(func.count(RateLimitAttempt.id)).where(
        RateLimitAttempt.identifier == identifier,
        RateLimitAttempt.endpoint == endpoint,
        RateLimitAttempt.created_at >= cutoff
    )
    attempt_count = (await db.execute(count_stmt)).scalar() or 0

    if attempt_count >= max_attempts:
        logger.warning(f"Rate limit exceeded for {identifier} on {endpoint} ({attempt_count}/{max_attempts} attempts in {window_minutes}m).")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed {action_name} attempts ({attempt_count}/{max_attempts}). Locked for {window_minutes} minutes."
        )

    # 2. Record new failed attempt
    if is_failed_attempt:
        attempt = RateLimitAttempt(
            identifier=identifier,
            endpoint=endpoint,
            action_name=action_name,
            created_at=now
        )
        db.add(attempt)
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
        
        target_phone = admin_user.admin_phone if admin_user and admin_user.admin_phone else "+916284893478"
        
        alert_msg = (
            f"🚨 *SECURITY ANOMALY ALERT — Tap N Tray Admin*\n\n"
            f"Multiple failed admin login attempts detected!\n"
            f"• Target Username: {username}\n"
            f"• Source IP: {ip_address}\n"
            f"• Failed Attempts: {failed_count} in the past 1 hour.\n\n"
            f"If this wasn't you, please verify your admin panel credentials and TOTP secret immediately."
        )
        logger.warning(f"Triggering WhatsApp anomaly alert to {target_phone} for IP {ip_address}.")
        await send_whatsapp_message(target_phone, alert_msg)
