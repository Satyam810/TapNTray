"""B2: POST /webhook/whatsapp must carry a valid X-Hub-Signature-256."""
import hashlib
import hmac
import json

import pytest

from app.core.config import settings

APP_SECRET = "test-meta-app-secret"
PAYLOAD = json.dumps({"entry": [{"changes": [{"value": {"statuses": [{"id": "x"}]}}]}]}).encode()


def sign(body: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture
def real_app_secret(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", APP_SECRET)


async def test_missing_signature_is_rejected(client, real_app_secret):
    resp = await client.post("/webhook/whatsapp", content=PAYLOAD, headers={"Content-Type": "application/json"})

    assert resp.status_code == 403


async def test_wrong_signature_is_rejected(client, real_app_secret):
    resp = await client.post(
        "/webhook/whatsapp",
        content=PAYLOAD,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sign(PAYLOAD, "other-secret")},
    )

    assert resp.status_code == 403


async def test_signature_over_different_body_is_rejected(client, real_app_secret):
    resp = await client.post(
        "/webhook/whatsapp",
        content=PAYLOAD,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sign(b"{}")},
    )

    assert resp.status_code == 403


async def test_invalid_json_with_bad_signature_is_rejected_before_parsing(client, real_app_secret):
    resp = await client.post(
        "/webhook/whatsapp",
        content=b"not json",
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
    )

    # 403, not 400: the signature is checked before the body is parsed
    assert resp.status_code == 403


async def test_valid_signature_is_accepted(client, real_app_secret):
    resp = await client.post(
        "/webhook/whatsapp",
        content=PAYLOAD,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sign(PAYLOAD)},
    )

    assert resp.status_code == 200


async def test_development_with_placeholder_secret_skips_check(client, monkeypatch, caplog):
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "placeholder")

    resp = await client.post("/webhook/whatsapp", content=PAYLOAD, headers={"Content-Type": "application/json"})

    assert resp.status_code == 200
    assert "skipping WhatsApp webhook signature check" in caplog.text


async def test_production_with_placeholder_secret_still_rejects(client, monkeypatch):
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "placeholder")

    resp = await client.post("/webhook/whatsapp", content=PAYLOAD, headers={"Content-Type": "application/json"})

    assert resp.status_code == 403
