"""B6: admin login uses one generic error, verify-pin requires TOTP, bcrypt runs off the event loop."""
import asyncio

from app.core import security


async def _login(client, username="root", password="admin-pass", totp_code="000000"):
    return await client.post(
        "/admin/login",
        json={"username": username, "password": password, "totp_code": totp_code},
    )


async def test_wrong_password_and_wrong_totp_give_identical_errors(make_client, factory):
    _, totp = await factory.admin()

    wrong_password = await _login(await make_client("10.1.0.1"), password="nope", totp_code=totp.now())
    wrong_totp = await _login(await make_client("10.1.0.2"), totp_code="000000")
    unknown_user = await _login(await make_client("10.1.0.3"), username="ghost", totp_code=totp.now())

    for resp in (wrong_password, wrong_totp, unknown_user):
        assert resp.status_code == 401
        assert resp.json() == {"detail": "Invalid credentials"}


async def test_correct_password_and_totp_logs_in(client, factory):
    _, totp = await factory.admin()

    resp = await _login(client, totp_code=totp.now())

    assert resp.status_code == 200
    assert resp.json()["access_token"]


async def test_verify_pin_without_totp_is_400(client, factory):
    admin, _ = await factory.admin()

    resp = await client.post(
        "/admin/verify-pin", json={"master_pin": "246810"}, headers=factory.admin_headers(admin)
    )

    assert resp.status_code == 400


async def test_verify_pin_with_blank_totp_is_400(client, factory):
    admin, _ = await factory.admin()

    resp = await client.post(
        "/admin/verify-pin", json={"master_pin": "246810", "totp_code": "  "}, headers=factory.admin_headers(admin)
    )

    assert resp.status_code == 400


async def test_verify_pin_with_wrong_totp_is_403(client, factory):
    admin, _ = await factory.admin()

    resp = await client.post(
        "/admin/verify-pin", json={"master_pin": "246810", "totp_code": "000000"}, headers=factory.admin_headers(admin)
    )

    assert resp.status_code == 403


async def test_verify_pin_with_pin_and_totp_is_ok(client, factory):
    admin, totp = await factory.admin()

    resp = await client.post(
        "/admin/verify-pin", json={"master_pin": "246810", "totp_code": totp.now()}, headers=factory.admin_headers(admin)
    )

    assert resp.status_code == 200
    assert resp.json()["valid"] is True


async def test_bcrypt_runs_in_a_worker_thread(monkeypatch):
    calls = []
    real_to_thread = asyncio.to_thread

    async def spy_to_thread(func, *args, **kwargs):
        calls.append(func.__name__)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(security.asyncio, "to_thread", spy_to_thread)

    hashed = await security.get_password_hash_async("pw")
    assert await security.verify_password_async("pw", hashed) is True

    assert calls == ["get_password_hash", "verify_password"]
