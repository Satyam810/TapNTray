"""
What the public pages say that comes from settings: business details (empty -> "[to be added]"),
the WhatsApp link and QR code, and the numbers in the refund policy, so the policy can't drift
from what the app really does.
"""
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import quote

import qrcode
import qrcode.image.svg

from app.bot.messages import refund_days
from app.core.config import settings

MISSING = "[to be added]"
BUSINESS_FIELDS = {
    "LEGAL_ENTITY_NAME": "Legal entity name",
    "LEGAL_ADDRESS": "Registered address",
    "SUPPORT_EMAIL": "Support email",
    "GRIEVANCE_OFFICER_NAME": "Grievance officer name",
    "GRIEVANCE_OFFICER_EMAIL": "Grievance officer email",
    "WHATSAPP_PUBLIC_NUMBER": "WhatsApp number of the bot",
}


def detail(name: str) -> str:
    return (getattr(settings, name) or "").strip() or MISSING


def missing_details() -> list[str]:
    return [label for name, label in BUSINESS_FIELDS.items() if not (getattr(settings, name) or "").strip()]


def whatsapp_link() -> str | None:
    digits = "".join(ch for ch in settings.WHATSAPP_PUBLIC_NUMBER if ch.isdigit())
    return f"https://wa.me/{digits}?text={quote('hi')}" if digits else None


@lru_cache(maxsize=4)
def qr_svg(url: str) -> str:
    """The QR code as inline SVG markup (no image request, works with the strict CSP)."""
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    svg = img.to_string(encoding="unicode")
    return svg.replace("<svg ", '<svg class="qr" role="img" aria-label="QR code that opens the WhatsApp chat" ', 1)


@dataclass(frozen=True)
class RefundRules:
    pay_minutes: int          # unpaid after this: not placed, not charged
    vendor_minutes: int       # a request the shop doesn't answer in this time: not charged
    grace_minutes: int        # not collected this long after the slot ends: no-show, no refund
    refund_days: str          # "5–7"
    default_prep_minutes: int = 10


def refund_rules() -> RefundRules:
    return RefundRules(
        pay_minutes=settings.PAYMENT_WINDOW_MINUTES,
        vendor_minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES,
        grace_minutes=settings.PICKUP_GRACE_MINUTES,
        refund_days=refund_days(),
    )


def page_context(**extra) -> dict:
    return {
        "site_url": settings.SITE_URL.rstrip("/"),
        "whatsapp_link": whatsapp_link(),
        "legal_draft": settings.LEGAL_DRAFT,
        "last_updated": settings.LEGAL_LAST_UPDATED,
        "entity": detail("LEGAL_ENTITY_NAME"),
        "address": detail("LEGAL_ADDRESS"),
        "support_email": detail("SUPPORT_EMAIL"),
        "grievance_name": detail("GRIEVANCE_OFFICER_NAME"),
        "grievance_email": detail("GRIEVANCE_OFFICER_EMAIL"),
        "missing": MISSING,
        "rules": refund_rules(),
        **extra,
    }

