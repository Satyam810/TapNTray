"""B4 + B8: no fallback phone numbers, masked phones in logs, no print(), dev route only in development."""
import importlib
import logging
import pathlib
import re
import types

import pytest

from app.core.config import settings
from app.core.logging_utils import mask_phone
from app.services import whatsapp

APP_DIR = pathlib.Path(__file__).resolve().parent.parent / "app"


def app_sources():
    return [(p, p.read_text(encoding="utf-8")) for p in APP_DIR.rglob("*.py")]


# ── B4: hardcoded numbers ─────────────────────────────────

def test_no_fallback_phone_number_in_app():
    offenders = [str(p) for p, src in app_sources() if "19876543210" in src]
    assert offenders == []


def test_no_hardcoded_indian_mobile_numbers_in_app():
    pattern = re.compile(r"\+91\d{10}")
    offenders = [f"{p}: {m}" for p, src in app_sources() for m in pattern.findall(src)]
    assert offenders == []


async def test_order_without_phone_is_logged_and_not_sent(monkeypatch, caplog):
    sent = []

    async def fake_send(phone, text):
        sent.append(phone)

    monkeypatch.setattr(whatsapp, "send_whatsapp_message", fake_send)
    order = types.SimpleNamespace(id="order-123", phone_number=None)

    with caplog.at_level(logging.ERROR):
        await whatsapp.send_order_whatsapp(order, "hello")

    assert sent == []
    assert "order-123" in caplog.text


async def test_order_with_phone_is_sent_to_that_phone(monkeypatch):
    sent = []

    async def fake_send(phone, text):
        sent.append(phone)

    async def inside_window(phone):
        return True

    monkeypatch.setattr(whatsapp, "send_whatsapp_message", fake_send)
    monkeypatch.setattr(whatsapp.whatsapp_window, "in_service_window", inside_window)

    await whatsapp.send_order_whatsapp(types.SimpleNamespace(id="o1", phone_number="+919800000001"), "hi")

    assert sent == ["+919800000001"]


async def test_admin_alert_skipped_when_no_phone_configured(db_session, factory, monkeypatch):
    from app.core import rate_limiter

    await factory.admin(phone=None)
    sent = []

    async def fake_send(phone, text):
        sent.append(phone)

    monkeypatch.setattr(rate_limiter, "send_whatsapp_message", fake_send)
    monkeypatch.setattr(settings, "ADMIN_ALERT_PHONE", "")
    await _record_failed_admin_logins(db_session, 3)

    await rate_limiter.check_admin_login_anomaly_alert(db_session, "10.0.0.9", "root")

    assert sent == []


async def test_admin_alert_uses_admin_alert_phone_setting(db_session, factory, monkeypatch):
    from app.core import rate_limiter

    await factory.admin(phone=None)
    sent = []

    async def fake_send(phone, text):
        sent.append(phone)

    monkeypatch.setattr(rate_limiter, "send_whatsapp_message", fake_send)
    monkeypatch.setattr(settings, "ADMIN_ALERT_PHONE", "+919800000099")
    await _record_failed_admin_logins(db_session, 3)

    await rate_limiter.check_admin_login_anomaly_alert(db_session, "10.0.0.9", "root")

    assert sent == ["+919800000099"]


async def _record_failed_admin_logins(db_session, n):
    from datetime import datetime, timezone

    from app.models import RateLimitAttempt

    db_session.add_all([
        RateLimitAttempt(identifier="10.0.0.9", endpoint="/admin/login", action_name="admin login",
                         created_at=datetime.now(timezone.utc))
        for _ in range(n)
    ])
    await db_session.commit()


# ── B8: logging ───────────────────────────────────────────

@pytest.mark.parametrize("raw, masked", [
    ("+919812345678", "+91******5678"),
    ("919812345678", "+91******5678"),
    ("+1 (555) 010-9999", "+15*****9999"),
    (None, "<none>"),
    ("", "<none>"),
    ("12345", "*****"),
])
def test_mask_phone(raw, masked):
    assert mask_phone(raw) == masked


def test_no_print_calls_in_app():
    offenders = [str(p) for p, src in app_sources() if "print(" in src]
    assert offenders == []


async def test_whatsapp_send_logs_masked_phone_and_body_only_at_debug(caplog):
    phone = "+919812345678"
    body = "Your order #12 is ready, secret-body-text"

    with caplog.at_level(logging.INFO, logger="app.services.whatsapp"):
        await whatsapp.send_whatsapp_message(phone, body)

    assert phone not in caplog.text
    assert "+91******5678" in caplog.text
    assert "secret-body-text" not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="app.services.whatsapp"):
        await whatsapp.send_whatsapp_message(phone, body)

    assert "secret-body-text" in caplog.text
    assert phone not in caplog.text


# ── B8: dev-mark-paid route ───────────────────────────────

def _route_paths(router):
    return {route.path for route in router.routes}


def test_dev_mark_paid_registered_in_development():
    from app.api import orders

    assert settings.ENV == "development"
    assert "/orders/{order_id}/dev-mark-paid" in _route_paths(orders.router)


def test_dev_mark_paid_not_registered_outside_development(monkeypatch):
    from app.api import orders

    monkeypatch.setattr(settings, "ENV", "production")
    try:
        reloaded = importlib.reload(orders)
        assert "/orders/{order_id}/dev-mark-paid" not in _route_paths(reloaded.router)
    finally:
        monkeypatch.setattr(settings, "ENV", "development")
        importlib.reload(orders)
