"""
What the public pages say that comes from settings: business details (empty -> "[to be added]"),
the WhatsApp link and number, the numbers in the refund policy and the example order's amounts
(the real checkout maths), so the pages can't drift from what the app really does.
"""
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import quote

from app.bot.messages import format_inr, refund_days
from app.core.config import settings
from app.services.payment import calculate_checkout_amount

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


def _digits() -> str:
    return "".join(ch for ch in settings.WHATSAPP_PUBLIC_NUMBER if ch.isdigit())


def whatsapp_link(text: str = "hi") -> str | None:
    digits = _digits()
    return f"https://wa.me/{digits}?text={quote(text)}" if digits else None


def whatsapp_number() -> str | None:
    """The bot's number as people write it: "+91 62848 93478" (other countries: "+<digits>")."""
    digits = _digits()
    if not digits:
        return None
    if len(digits) == 12 and digits.startswith("91"):
        return f"+91 {digits[2:7]} {digits[7:]}"
    return f"+{digits}"


@dataclass(frozen=True)
class ExampleOrder:
    """2 × Masala Dosa at ₹60: what the student pays and what the shop gets, by the real fee maths."""
    items: str = "2 × Masala Dosa"
    food: Decimal = Decimal("120")

    @property
    def total(self) -> Decimal:
        return calculate_checkout_amount(self.food)

    @property
    def fee(self) -> Decimal:
        return self.total - self.food

    @property
    def food_inr(self) -> str:
        return format_inr(self.food)

    @property
    def total_inr(self) -> str:
        return format_inr(self.total)

    @property
    def fee_inr(self) -> str:
        return format_inr(self.fee)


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
        "help_link": whatsapp_link("help"),
        "reset_link": whatsapp_link("Forgot shop password"),
        "whatsapp_number": whatsapp_number(),
        "example": ExampleOrder(),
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

