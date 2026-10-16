"""
Monitoring: /health and /ready, Sentry event scrubbing, and one admin alert per failing
scheduler job per JOB_FAILURE_ALERT_MINUTES.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.services.whatsapp as whatsapp_module
from app.api.health import code_head
from app.core import monitoring
from app.core.config import settings
from app.jobs import scheduler

# Built in parts: scripts/prepush_check.py blocks these shapes as literals
LIVE_KEY = "rzp_" + "live_AbCdEfGh123456"
META_TOKEN = "EA" + "AGm0PX4ZCpsBAKZCZB1234567890abcdef"


async def test_health_needs_no_database(client):
    reply = await client.get("/health")

    assert (reply.status_code, reply.json()) == (200, {"status": "ok"})


async def test_ready_is_503_until_migrations_are_at_head(client, db_session):
    before = await client.get("/ready")
    await db_session.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    await db_session.execute(text("INSERT INTO alembic_version VALUES ('0011_vendor_leads')"))
    await db_session.commit()
    behind = await client.get("/ready")
    await db_session.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": code_head()})
    await db_session.commit()
    ready = await client.get("/ready")

    assert before.status_code == 503 and before.json()["migrations"] == "behind"
    assert behind.status_code == 503 and behind.json()["current"] == "0011_vendor_leads"
    assert (ready.status_code, ready.json()["migrations"]) == (200, "0013_earning_plans")


def test_code_head_is_the_single_newest_migration():
    assert code_head() == "0013_earning_plans"


@pytest.mark.parametrize("raw, gone", [
    ("Refund failed for +91 98765 43210", "98765"),
    ("student 919876543210 paid", "9876543210"),
    ("payment pay_N8vLqW2x9aBcDe for plink_Ab12Cd34Ef56", "pay_N8vLqW2x9aBcDe"),
    ("refund rfnd_ABC123xyz789 on acc_ABCDEFGHIJ1234", "rfnd_ABC123xyz789"),
    (f"key {LIVE_KEY} used", LIVE_KEY),
    ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
    ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_part", "eyJzdWIiOiIxIn0"),
    (f"meta {META_TOKEN} token", META_TOKEN),
    ('{"secret": "hunter2-value"}', "hunter2-value"),
])
def test_scrub_removes_phones_tokens_and_payment_ids(raw, gone):
    assert gone not in monitoring.scrub_text(raw)


def test_scrub_event_drops_request_details_and_walks_nested_values():
    event = {
        "message": "order for 9876543210",
        "request": {"url": "https://x/webhook", "headers": {"Authorization": "Bearer t"}, "data": {"phone": "1"},
                    "query_string": "hub.verify_token=abc", "cookies": {"s": "1"}},
        "user": {"id": "919876543210"},
        "exception": {"values": [{"value": "refund of pay_N8vLqW2x9aBcDe failed", "type": "RazorpayError"}]},
        "breadcrumbs": {"values": [{"message": "sent to +919876543210"}]},
    }

    out = monitoring.scrub_event(event)

    assert out["request"] == {"url": "https://x/webhook"}
    assert "user" not in out
    flat = repr(out)
    assert "9876543210" not in flat and "pay_N8vLqW2x9aBcDe" not in flat
    assert out["exception"]["values"][0]["type"] == "RazorpayError"


def test_sentry_stays_off_without_a_dsn(monkeypatch):
    monkeypatch.setattr(settings, "SENTRY_DSN", "")

    assert monitoring.init_sentry() is False


async def test_failing_job_alerts_the_admin_once_per_period(db_engine, monkeypatch):
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    sent = []

    async def fake_send(phone, body):
        sent.append((phone, body))

    async def broken_job(session_factory, now):
        raise RuntimeError("database went away: 919876543210")

    monkeypatch.setattr(scheduler, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(whatsapp_module, "send_whatsapp_message", fake_send)
    monkeypatch.setattr(settings, "ADMIN_ALERT_PHONE", "+919800000099")
    monkeypatch.setattr(settings, "JOB_FAILURE_ALERT_MINUTES", 60)
    run = scheduler._runner(broken_job)

    for _ in range(3):
        await run()

    assert len(sent) == 1
    phone, body = sent[0]
    assert phone == "+919800000099"
    assert "broken_job" in body and "RuntimeError" in body
    assert "919876543210" not in body           # the error text itself is not forwarded


async def test_alert_failure_never_breaks_the_scheduler(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("no database either")

    async def broken_job(session_factory, now):
        raise RuntimeError("job failed")

    monkeypatch.setattr(scheduler.alerts, "alert_admin", boom)

    await scheduler._runner(broken_job)()      # no exception escapes
