"""Fixtures for the bot replay tests; see tests/bot/harness.py."""
import asyncio
import datetime as dt

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.api.webhook as webhook_module
import app.core.database as database_module
import app.services.whatsapp as whatsapp_module
from tests.bot.campus import seed_campus
from tests.bot.harness import DEFAULT_NOW, Bot, make_frozen_datetime, patch_everywhere


@pytest.fixture
async def bot(client, db_engine, monkeypatch, request, fake_razorpay):
    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, expire_on_commit=False, autocommit=False, autoflush=False
    )
    patch_everywhere(monkeypatch, database_module.AsyncSessionLocal, session_factory)

    frozen_cls = make_frozen_datetime(DEFAULT_NOW)
    patch_everywhere(monkeypatch, dt.datetime, frozen_cls, packages=("app.api.", "app.bot."))

    b = Bot(client, session_factory, frozen_cls, request, razorpay=fake_razorpay)

    async def fake_text(phone_number, text):
        b.outbox.append({"to": phone_number, "kind": "text", "text": text})

    async def fake_buttons(phone_number, body_text, buttons):
        b.outbox.append({"to": phone_number, "kind": "buttons", "text": body_text, "buttons": buttons})

    async def fake_list(phone_number, body_text, button_label, rows, section_title=None):
        message = {"to": phone_number, "kind": "list", "text": body_text, "button": button_label, "rows": rows}
        if section_title is not None:
            message["section"] = section_title
        b.outbox.append(message)

    async def fake_order_msg(order, text, template=None):
        b.outbox.append({"to": order.phone_number, "kind": "order_message", "text": text})

    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_message, fake_text)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_interactive_buttons, fake_buttons)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_interactive_list, fake_list)
    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, fake_order_msg)
    monkeypatch.setattr(webhook_module, "whatsapp_queue", asyncio.Queue())
    return b


@pytest.fixture
async def campus(db_session):
    await seed_campus(db_session)
