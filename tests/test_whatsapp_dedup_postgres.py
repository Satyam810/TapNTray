"""
Bug #13 on a real Postgres database (CI `migrations` job sets TEST_POSTGRES_URL): the same
WhatsApp message delivered several times at once (Meta retries, two app instances) is handled
exactly once. Claims race on separate connections; whole deliveries race through the dispatcher
and only one reply goes out.

Needs the current schema, so it migrates to the latest revision and names no revision
(tests/test_postgres_tests_pin_revisions.py). Skipped without TEST_POSTGRES_URL.
"""
import argparse
import asyncio
import os
import pathlib

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.bot.dispatcher as dispatcher
from app.bot.dedup import claim_message
from app.core.config import settings
from app.models import ConversationState, ProcessedWhatsAppMessage

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL not set (runs in the CI migrations job)")

ROOT = pathlib.Path(__file__).resolve().parent.parent
RACERS = 10


def async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


@pytest.fixture
def migrated(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", async_url(PG_URL))
    monkeypatch.setattr(settings, "DB_SSL", False)
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=argparse.Namespace(x=[]))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def payload(message_id: str) -> dict:
    msg = {"from": "919800000042", "id": message_id, "type": "text", "text": {"body": "hi"}}
    return {"entry": [{"changes": [{"value": {"messages": [msg]}}]}]}


async def race(monkeypatch) -> tuple[list[bool], list, int, int, int]:
    engine = create_async_engine(async_url(PG_URL), pool_size=RACERS + 2, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)

        async def claim() -> bool:
            async with factory() as s:
                won = await claim_message(s, "wamid.claim")
                await s.commit()
                return won

        claims = await asyncio.gather(*[claim() for _ in range(RACERS)])

        sent = []

        async def fake_buttons(phone, body, buttons):
            sent.append((phone, body))

        monkeypatch.setattr(dispatcher, "AsyncSessionLocal", factory)
        monkeypatch.setattr(dispatcher, "send_whatsapp_interactive_buttons", fake_buttons)
        results = await asyncio.gather(*[dispatcher.process_whatsapp_payload_background(payload("wamid.hi"))
                                         for _ in range(RACERS)])
        async with factory() as s:
            stored = await s.scalar(select(func.count()).select_from(ProcessedWhatsAppMessage))
            states = await s.scalar(select(func.count()).select_from(ConversationState))
        return claims, results, len(sent), stored, states
    finally:
        await engine.dispose()


def test_same_message_id_is_handled_once_under_concurrency(migrated, monkeypatch):
    claims, results, sent, stored, states = asyncio.run(race(monkeypatch))

    assert sorted(claims) == [False] * (RACERS - 1) + [True]
    assert [r for r in results if r != {"status": "duplicate"}] == [{"status": "ok"}]
    assert sent == 1              # one main menu, not ten
    assert stored == 2            # wamid.claim and wamid.hi
    assert states == 1
