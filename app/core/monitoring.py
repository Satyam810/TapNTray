"""
Optional error reporting to Sentry (SENTRY_DSN; empty = off) — docs/runbooks/launch.md.

Nothing personal or secret leaves the app: send_default_pii is off, request bodies, cookies,
headers and query strings are dropped, and every remaining string in an event (messages,
exception values, breadcrumbs, local variables) has phone numbers, tokens and Razorpay ids
replaced by placeholders before it is sent (scrub_event).
"""
import logging
import re

from app.core.config import settings

logger = logging.getLogger("app.core.monitoring")

_PATTERNS = (
    # Razorpay ids: payments, links, refunds, orders, linked accounts, transfers, keys
    (re.compile(r"\b(?:pay|plink|rfnd|order|acc|trf|cust|rzp_(?:live|test))_[A-Za-z0-9]{6,}\b"), "[razorpay-id]"),
    # JWTs and bearer tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), "[token]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [token]"),
    # Meta access tokens (they start with EAA) and other long opaque secrets
    (re.compile(r"\bEAA[A-Za-z0-9]{20,}\b"), "[token]"),
    (re.compile(r"(?i)((?:secret|token|password|passwd|signature|api_key|otp|totp)[\"']?\s*[:=]\s*[\"']?)[^\s\"',&]+"),
     r"\1[filtered]"),
    # Phone numbers: 10 digits, optionally spaced 5+5, optionally with a 1-3 digit country code
    (re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?\d{5}[\s-]?\d{5}(?!\d)"), "[phone]"),
)
_DROP_REQUEST_KEYS = ("data", "cookies", "headers", "query_string", "env")
_MAX_DEPTH = 12


def scrub_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _scrub(value, depth: int = 0):
    if depth > _MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {k: _scrub(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, depth + 1) for v in value]
    return value


def scrub_event(event: dict, hint: dict | None = None) -> dict:
    """Sentry before_send / before_breadcrumb hook."""
    request = event.get("request")
    if isinstance(request, dict):
        for key in _DROP_REQUEST_KEYS:
            request.pop(key, None)
    event.pop("user", None)
    return _scrub(event)


def init_sentry() -> bool:
    """Starts Sentry when SENTRY_DSN is set. True if it is on."""
    if not settings.SENTRY_DSN.strip():
        return False
    try:
        import sentry_sdk
    except ImportError:
        logger.error("SENTRY_DSN is set but sentry-sdk is not installed; error reporting is off.")
        return False
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENV,
        send_default_pii=False,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        before_send=scrub_event,
        before_breadcrumb=lambda crumb, hint: _scrub(crumb),
        max_request_body_size="never",
        include_local_variables=False,
    )
    logger.info("Sentry error reporting is on.")
    return True
