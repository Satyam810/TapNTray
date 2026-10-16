"""
WhatsApp cost log (docs/earning-plans.md): one whatsapp_message_log row for every message Meta
accepted from us.

- kind "service": free-form text, buttons and lists, only possible inside the 24-hour window.
- kind "utility_template": an approved template, the only thing allowed outside it. Billable.
cost_paise is the admin's rate for that kind when the message went out (platform costs), so a
rate change only reaches later messages. The phone is stored masked, never in full.

The shop a message belongs to comes from a context variable that the order senders set
(about_shop); bot replies that aren't about one shop's order are logged without a shop.
Logging uses its own session and never raises: a failed log row must not affect the message.
"""
import logging
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Iterator

from app.billing.config import load_costs
from app.core.logging_utils import mask_phone
from app.models import WhatsAppMessageLog
from app.slots.engine import IST

logger = logging.getLogger("app.billing.wa_costs")

SERVICE = "service"
UTILITY_TEMPLATE = "utility_template"

_shop: ContextVar[uuid.UUID | None] = ContextVar("whatsapp_cost_shop", default=None)


@contextmanager
def about_shop(shop_id: uuid.UUID | None) -> Iterator[None]:
    token = _shop.set(shop_id)
    try:
        yield
    finally:
        _shop.reset(token)


def month_of(at: datetime) -> str:
    return at.astimezone(IST).strftime("%Y-%m")


async def record_outbound(phone_number: str, kind: str, session_factory=None) -> None:
    if kind not in (SERVICE, UTILITY_TEMPLATE):
        raise ValueError(f"unknown WhatsApp message kind {kind!r}")
    try:
        if session_factory is None:
            from app.core.database import AsyncSessionLocal   # late: keeps app.services.whatsapp light to import
            session_factory = AsyncSessionLocal
        async with session_factory() as db:
            costs = await load_costs(db)
            rate = costs.wa_rate_utility_paise if kind == UTILITY_TEMPLATE else costs.wa_rate_service_paise
            now = datetime.now(timezone.utc)
            db.add(WhatsAppMessageLog(
                id=uuid.uuid4(), created_at=now, shop_id=_shop.get(), phone_masked=mask_phone(phone_number)[:24],
                kind=kind, billable=kind == UTILITY_TEMPLATE, cost_paise=rate, month=month_of(now)))
            await db.commit()
    except Exception as err:
        logger.error(f"WhatsApp cost log for {mask_phone(phone_number)} failed: {type(err).__name__}: {err}")
