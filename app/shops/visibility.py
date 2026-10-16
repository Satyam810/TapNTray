"""
Who sees a shop in the bot (admin panel, shops.status): onboarded = everyone, demo = only the
test phones in DEMO_TEST_PHONES, hidden = nobody (hidden shops also have is_active = false).

The bot sets the phone of the message it is handling (viewing_as) for the whole turn, so every
catalogue and search query can call shop_visible() without passing the phone through each step.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import settings
from app.models import Shop

_viewer: ContextVar[str | None] = ContextVar("bot_viewer_phone", default=None)


def _last10(phone: str | None) -> str:
    return "".join(ch for ch in str(phone or "") if ch.isdigit())[-10:]


def is_demo_phone(phone: str | None) -> bool:
    mine = _last10(phone)
    return len(mine) == 10 and mine in {_last10(p) for p in settings.DEMO_TEST_PHONES.split(",") if p.strip()}


@contextmanager
def viewing_as(phone: str | None):
    token = _viewer.set(phone)
    try:
        yield
    finally:
        _viewer.reset(token)


def shop_visible():
    """SQL condition on Shop for the phone the bot is answering (onboarded only when unknown)."""
    if is_demo_phone(_viewer.get()):
        return Shop.status.in_(("onboarded", "demo"))
    return Shop.status == "onboarded"
