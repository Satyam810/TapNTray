from decimal import Decimal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/tapntray"
    DB_SSL: bool = True  # only applied to PostgreSQL URLs
    DB_ECHO: bool = False  # SQL echo logs bound parameters (phone numbers); keep off outside local debugging
    JWT_SECRET: str = "supersecretkeychangeitlater"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours
    RAZORPAY_KEY_ID: str = "rzp_test_placeholder"
    RAZORPAY_KEY_SECRET: str = "rzp_secret_placeholder"
    RAZORPAY_WEBHOOK_SECRET: str = "rzp_webhook_placeholder"
    PAYMENT_GATEWAY_FEE_RATE: float = 0.0236
    # Flat platform fee in rupees added to every order (0 during the shop trial). The student pays
    # (items + PLATFORM_FEE_FLAT) / (1 - PAYMENT_GATEWAY_FEE_RATE); the shop gets the item total.
    PLATFORM_FEE_FLAT: Decimal = Decimal("0")
    # Real money: true only with Razorpay live-mode keys. The startup guard checks both agree.
    PAYMENTS_LIVE: bool = False
    
    # ── Tunable Operational Timeouts & Limits ──────────────────
    VENDOR_ACCEPT_TIMEOUT_MINUTES: int = 2
    PAYMENT_WINDOW_MINUTES: int = 2  # time to pay after an order is accepted
    ORDER_PICKUP_TIMEOUT_MINUTES: int = 30
    MENU_PAGINATION_PAGE_SIZE: int = 15
    SESSION_STALENESS_TIMEOUT_MINUTES: int = 15

    # ── Pickup slots v2 (docs/plans/pickup-slots-v2.md) ─────────
    PICKUP_GRACE_MINUTES: int = 20  # after slot end, before an order counts as not collected
    REMINDER_LEAD_MINUTES: int = 10
    SLOT_FEW_LEFT_THRESHOLD: int = 2  # "few left" at this many free spots or fewer
    SLOT_LIST_PAGE_SIZE: int = 8  # slot rows per WhatsApp list (plus up to 2 navigation rows)
    SLOT_BOOKING_OPENS_AT: str = "06:00"  # IST time from which today's slots can be booked
    ADMIN_LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    ADMIN_LOGIN_RATE_LIMIT_WINDOW_MINUTES: int = 15

    # ── Admin panel (docs/plans/admin-panel.md) ─────────────────
    # Phones (comma-separated, compared by their last 10 digits) that also see "demo" shops in the bot
    DEMO_TEST_PHONES: str = ""
    # Razorpay Route payouts (Task 7b). Off: linked account ids are only stored, never used.
    RAZORPAY_ROUTE_ENABLED: bool = False
    # Starting value of the default vendor commission percent, used until the admin saves the
    # earning defaults (app/billing/config.py); the commission switch itself starts off.
    PLATFORM_COMMISSION_PERCENT: float = 0.0

    # ── Public website and legal pages (app/site/) ─────────────
    SITE_URL: str = "https://tapntray.onrender.com"   # canonical links, sitemap, Open Graph
    WHATSAPP_PUBLIC_NUMBER: str = ""   # the bot's number students message, E.164 digits; empty = no button
    LEGAL_DRAFT: bool = True           # shows "Draft — under legal review" on the legal pages
    LEGAL_LAST_UPDATED: str = "2026-10-17"
    LEGAL_ENTITY_NAME: str = ""
    LEGAL_ADDRESS: str = ""
    SUPPORT_EMAIL: str = ""
    GRIEVANCE_OFFICER_NAME: str = ""
    GRIEVANCE_OFFICER_EMAIL: str = ""
    # Refunds reach the original payment method in this many working days (bot copy and refund policy)
    REFUND_DAYS_MIN: int = 5
    REFUND_DAYS_MAX: int = 7
    LEAD_RATE_LIMIT_PER_HOUR: int = 5  # vendor lead form, per IP

    ENV: str = "production"

    # ── Monitoring ──────────────────────────────────────────────
    SENTRY_DSN: str = ""                 # empty = Sentry off
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    # At most one admin alert per failing scheduler job in this many minutes
    JOB_FAILURE_ALERT_MINUTES: int = 60

    # ── WhatsApp templates (docs/whatsapp-templates.md) ─────────
    # Outside the 24-hour window only approved UTILITY templates may be sent. Names are whatever
    # Meta approved; change them here (env) after approval, no code change needed.
    WHATSAPP_TEMPLATE_LANGUAGE: str = "en"
    WHATSAPP_TEMPLATE_ORDER_READY: str = "order_ready"
    WHATSAPP_TEMPLATE_PICKUP_REMINDER: str = "pickup_reminder"
    WHATSAPP_TEMPLATE_REFUND_STARTED: str = "refund_started"
    WHATSAPP_TEMPLATE_REFUND_DELAYED: str = "refund_delayed"
    WHATSAPP_TEMPLATE_ORDER_CANCELLED_BY_SHOP: str = "order_cancelled_by_shop"

    WHATSAPP_PHONE_NUMBER_ID: str = "placeholder"
    WHATSAPP_BUSINESS_ACCOUNT_ID: str = "placeholder"
    WHATSAPP_ACCESS_TOKEN: str = "placeholder"
    WHATSAPP_WEBHOOK_VERIFY_TOKEN: str = "placeholder"
    # Meta App Secret, used to verify X-Hub-Signature-256 on incoming WhatsApp webhooks
    WHATSAPP_APP_SECRET: str = "placeholder"

    # Phone number that receives admin security alerts (repeated failed logins). Empty = no alert.
    ADMIN_ALERT_PHONE: str = ""
    # Admin alerts by email too (app/core/email.py): WhatsApp free text only arrives inside the
    # 24-hour window. Off while SMTP_HOST or ADMIN_ALERT_EMAIL is empty.
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_STARTTLS: bool = True
    SMTP_FROM: str = ""
    ADMIN_ALERT_EMAIL: str = ""   # comma-separated

    # Substring identifying the production database host (e.g. its Neon endpoint id).
    # Outside ENV=production the app, Alembic and scripts refuse to run against a URL containing it.
    PRODUCTION_DB_HOST_MARKER: str = ""

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def convert_to_async_driver(cls, v: str) -> str:
        if v and v.startswith("postgresql://"):
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)
        # Strip parameters unsupported by asyncpg
        if v and "?" in v:
            base, query = v.split("?", 1)
            params = [
                p for p in query.split("&")
                if not p.startswith("sslmode=") and not p.startswith("channel_binding=")
            ]
            if params:
                v = base + "?" + "&".join(params)
            else:
                v = base
        return v


# Settings that must be real values before the app may start with ENV=production
# (docs/runbooks/launch.md lists them with where each one comes from)
REQUIRED_PRODUCTION_SECRETS = (
    "DATABASE_URL",
    "JWT_SECRET",
    "RAZORPAY_KEY_ID",
    "RAZORPAY_KEY_SECRET",
    "RAZORPAY_WEBHOOK_SECRET",
    "WHATSAPP_PHONE_NUMBER_ID",
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_APP_SECRET",
    "WHATSAPP_WEBHOOK_VERIFY_TOKEN",
)
MIN_PRODUCTION_JWT_SECRET_LENGTH = 32
# Live-mode Razorpay key ids start with this. Built in two parts so scripts/prepush_check.py,
# which blocks the literal everywhere, doesn't flag the check itself.
RAZORPAY_LIVE_KEY_PREFIX = "rzp_" + "live_"
_PLACEHOLDER_MARKERS = ("placeholder", "changeme", "change_me", "changeitlater", "your_", "xxxx")


def is_placeholder_value(value: str | None) -> bool:
    """True for empty values and obvious placeholders such as 'placeholder' or 'rzp_secret_placeholder'."""
    if value is None or not str(value).strip():
        return True
    lowered = str(value).strip().lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


class InsecureConfigurationError(RuntimeError):
    pass


def validate_production_secrets(cfg: Settings) -> None:
    """
    Refuses to run in production with missing, placeholder or default secrets.
    Error messages name the setting only, never its value.
    """
    if cfg.ENV != "production":
        return

    problems = []
    for name in REQUIRED_PRODUCTION_SECRETS:
        value = getattr(cfg, name)
        default = Settings.model_fields[name].default
        if is_placeholder_value(value) or value == default:
            problems.append(f"{name} is missing or still a placeholder/default")

    if len(cfg.JWT_SECRET or "") < MIN_PRODUCTION_JWT_SECRET_LENGTH:
        problems.append(f"JWT_SECRET must be at least {MIN_PRODUCTION_JWT_SECRET_LENGTH} characters")

    if (cfg.DATABASE_URL or "").startswith("sqlite"):
        problems.append("DATABASE_URL must be the Postgres database, not SQLite")

    # Real money only with live keys, and live keys only when real money is meant
    key_id = (cfg.RAZORPAY_KEY_ID or "").strip()
    if cfg.PAYMENTS_LIVE and not key_id.startswith(RAZORPAY_LIVE_KEY_PREFIX):
        problems.append("PAYMENTS_LIVE is true but RAZORPAY_KEY_ID is not a live-mode key")
    if not cfg.PAYMENTS_LIVE and key_id.startswith(RAZORPAY_LIVE_KEY_PREFIX):
        problems.append("RAZORPAY_KEY_ID is a live key but PAYMENTS_LIVE is false")

    if problems:
        raise InsecureConfigurationError(
            "Refusing to start with ENV=production: " + "; ".join(problems)
        )


def validate_database_target(cfg: Settings, url: str | None = None) -> None:
    """
    Refuses to run a non-production process against the production database.
    Checks `url` when given (e.g. a script's explicit URL), else cfg.DATABASE_URL.
    The error names the setting, never the URL.
    """
    marker = (cfg.PRODUCTION_DB_HOST_MARKER or "").strip()
    if not marker or cfg.ENV == "production":
        return
    if marker.lower() in (url or cfg.DATABASE_URL or "").lower():
        raise InsecureConfigurationError(
            f"Refusing to start with ENV={cfg.ENV}: DATABASE_URL points at the production database "
            "(matches PRODUCTION_DB_HOST_MARKER)."
        )


settings = Settings()
