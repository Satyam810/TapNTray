"""
Admin alert email over SMTP (optional). WhatsApp free text only reaches the admin inside the
24-hour window, so alerts go by email first when SMTP_HOST and ADMIN_ALERT_EMAIL are set.
smtplib blocks, so the send runs in a worker thread. Never raises: a failed send is logged.
"""
import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger("app.core.email")


def email_enabled() -> bool:
    return bool(settings.SMTP_HOST.strip() and recipients())


def recipients() -> list[str]:
    return [a.strip() for a in settings.ADMIN_ALERT_EMAIL.split(",") if a.strip()]


def _send(subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_FROM or settings.SMTP_USERNAME
    msg["To"] = ", ".join(recipients())
    msg.set_content(body)
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
        if settings.SMTP_STARTTLS:
            smtp.starttls()
        if settings.SMTP_USERNAME:
            smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        smtp.send_message(msg)


async def send_admin_email(subject: str, body: str) -> bool:
    """True if the SMTP server accepted the message; False when email is off or it failed."""
    if not email_enabled():
        return False
    try:
        await asyncio.to_thread(_send, subject, body)
    except Exception as err:   # never let an alert email break its caller
        logger.error(f"Admin alert email failed: {type(err).__name__}: {err}")
        return False
    logger.info("Admin alert email sent")
    return True
