"""
What the public pages say that comes from settings: business details (empty -> "[to be added]"),
the WhatsApp link and QR code, and the numbers in the refund policy, so the policy can't drift
from what the app really does.
"""
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from urllib.parse import quote

import qrcode
import qrcode.image.svg

from app.bot.messages import format_inr, refund_days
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


def faq() -> list[dict]:
    """The home page FAQ. Numbers come from settings and the refund rules, like the refund policy."""
    rules = refund_rules()
    _, total, fee = example_total()
    percent = f"{settings.PAYMENT_GATEWAY_FEE_RATE * 100:.2f}".rstrip("0").rstrip(".")
    flat = Decimal(str(settings.PLATFORM_FEE_FLAT))
    fee_parts = f"Razorpay's {percent}% cut" + (f" plus {format_inr(flat)} for Tap N Tray" if flat else "")
    return [
        {"q": "What does it cost?",
         "a": (f"The menu price plus a small fee, shown before you pay: \"Total {format_inr(total)} incl. "
               f"{format_inr(fee)} fee\". The fee is {fee_parts}. The shop gets its full menu price.")},
        {"q": "Can I cancel?",
         "a": ("Yes, until the shop starts cooking: your pickup time minus the shop's preparation time. "
               f"You get everything back, fee included, in {rules.refund_days} working days.")},
        {"q": "What if I don't pay or don't turn up?",
         "a": (f"Not paid within {rules.pay_minutes} minutes: the order is dropped and you're not charged. "
               f"Not picked up within {rules.grace_minutes} minutes after your slot ends: no refund, "
               "because the food was made for you.")},
        {"q": "How do I pick up?",
         "a": "When the shop marks your order ready, WhatsApp sends a QR link. Show it at the counter; the shop scans it and hands you your tray."},
        {"q": "Which shops are on it?",
         "a": "The ones on the map above, with their hours. More canteens are being added; shop owners can sign up below."},
        {"q": "Do I need an app?",
         "a": "No. Everything happens in WhatsApp, and you pay on a Razorpay page with UPI, a card or net banking."},
    ]


def example_total() -> tuple[Decimal, Decimal, Decimal]:
    """Items, total and fee of the site's example order (app/site/mock.py)."""
    from app.site import mock
    return mock.totals()
