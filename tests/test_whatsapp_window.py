"""
WhatsApp's 24-hour window (app/services/whatsapp_window.py, docs/whatsapp-templates.md):
free text inside it, an approved UTILITY template outside it, nothing when a message has no
template. Every incoming message reopens the window.
"""
import types
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.core.database as database_module
from app.bot import templates
from app.core.config import settings
from app.services import whatsapp, whatsapp_window
from app.services.whatsapp import Template
from tests.bot.harness import patch_everywhere, text_message, whatsapp_payload

PHONE = "919800000001"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def sessions(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    patch_everywhere(monkeypatch, database_module.AsyncSessionLocal, factory)
    return factory


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    async def text(phone, body):
        sent.append(("text", phone, body))

    async def template(phone, tpl):
        sent.append(("template", phone, tpl))

    monkeypatch.setattr(whatsapp, "send_whatsapp_message", text)
    monkeypatch.setattr(whatsapp, "send_whatsapp_template", template)
    return sent


async def wrote_at(sessions, at: datetime, phone: str = PHONE):
    async with sessions() as db:
        await whatsapp_window.record_inbound(db, phone, at)
        await db.commit()


async def test_window_is_open_for_just_under_24_hours_after_the_last_message(sessions):
    await wrote_at(sessions, NOW)

    assert await whatsapp_window.in_service_window(PHONE, NOW + timedelta(hours=23, minutes=49))
    assert not await whatsapp_window.in_service_window(PHONE, NOW + timedelta(hours=23, minutes=51))
    assert not await whatsapp_window.in_service_window("919800000002", NOW)


async def test_a_new_message_reopens_the_window_and_any_spelling_matches(sessions):
    await wrote_at(sessions, NOW - timedelta(days=3))
    await wrote_at(sessions, NOW, phone="+91 98000 00001")

    assert await whatsapp_window.in_service_window("9800000001", NOW + timedelta(hours=1))


async def test_failed_lookup_sends_free_text_never_a_billed_template(monkeypatch):
    class Broken:
        async def __aenter__(self):
            raise RuntimeError("db down")

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(whatsapp_window, "AsyncSessionLocal", lambda: Broken())

    assert await whatsapp_window.in_service_window(PHONE, NOW) is True


async def test_inside_the_window_the_text_is_sent(sessions, outbox):
    await wrote_at(sessions, datetime.now(timezone.utc) - timedelta(hours=2))
    order = types.SimpleNamespace(id="o1", phone_number=PHONE)

    await whatsapp.send_order_whatsapp(order, "Order #7 is ready.", templates.order_ready(7, "Cafe", "https://x/r"))

    assert outbox == [("text", PHONE, "Order #7 is ready.")]


async def test_outside_the_window_the_template_is_sent(sessions, outbox):
    await wrote_at(sessions, datetime.now(timezone.utc) - timedelta(hours=30))
    order = types.SimpleNamespace(id="o1", phone_number=PHONE)
    tpl = templates.pickup_reminder(7, "Cafe", "12:30 PM")

    await whatsapp.send_order_whatsapp(order, "Order #7 at Cafe is due at 12:30 PM.", tpl)

    assert outbox == [("template", PHONE, tpl)]
    assert tpl.params == ("7", "Cafe", "12:30 PM")


async def test_outside_the_window_a_message_without_template_is_not_sent(sessions, outbox):
    order = types.SimpleNamespace(id="o1", phone_number=PHONE)    # never wrote to the bot

    await whatsapp.send_order_whatsapp(order, "Order #7 dropped.")

    assert outbox == []


async def test_incoming_message_records_the_window(sessions, monkeypatch):
    from app.bot import dispatcher

    async def quiet(*args, **kwargs):
        return None

    for name in ("send_whatsapp_message", "send_whatsapp_interactive_buttons", "send_whatsapp_interactive_list"):
        monkeypatch.setattr(dispatcher, name, quiet)

    await dispatcher.process_whatsapp_payload_background(whatsapp_payload("+919800000001", text_message("hi")))

    assert await whatsapp_window.in_service_window(PHONE)


def test_template_names_come_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_TEMPLATE_ORDER_READY", "order_ready_v2")

    assert templates.order_ready(7, "Cafe", "https://x/r").name == "order_ready_v2"


def test_only_the_five_utility_templates_exist():
    assert set(whatsapp.UTILITY_TEMPLATES) == {
        "order_ready", "pickup_reminder", "refund_started", "refund_delayed", "order_cancelled_by_shop"}
    with pytest.raises(ValueError):
        Template("weekend_offer", ("50% off",))


def test_parameters_never_carry_new_lines():
    tpl = Template("refund_delayed", ("7\nextra   spaces",))

    assert tpl.params == ("7 extra spaces",)


def test_refund_and_cancel_templates_pick_the_right_wording():
    assert templates.refund(7, "122.91", "rfnd_1").kind == "refund_started"
    assert templates.refund(7, "122.91", None) == Template("refund_delayed", ("7",))
    started = templates.order_cancelled_by_shop(7, "Cafe", "122.91", "rfnd_1")
    assert started.params[2] == "₹122.91 refund started (5–7 working days), Ref rfnd_1."
    assert templates.order_cancelled_by_shop(7, "Cafe", paid=False).params[2] == "You were not charged."


async def test_template_payload_uses_the_configured_name_and_language(monkeypatch):
    posted = []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json, headers):
            posted.append(json)
            return types.SimpleNamespace(status_code=200, text="")

    monkeypatch.setattr(whatsapp, "_credentials_missing", lambda: False)
    monkeypatch.setattr(whatsapp.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(settings, "WHATSAPP_TEMPLATE_LANGUAGE", "en_US")

    await whatsapp.send_whatsapp_template("+919800000001", templates.refund(7, None, None))

    [body] = posted
    assert body["type"] == "template"
    assert body["template"]["name"] == "refund_delayed"
    assert body["template"]["language"] == {"code": "en_US"}
    assert body["template"]["components"] == [{"type": "body", "parameters": [{"type": "text", "text": "7"}]}]
