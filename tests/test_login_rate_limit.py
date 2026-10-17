"""B7: failed logins lock on client IP OR username; attempts are recorded before verification."""
from sqlalchemy import func, select

from app.core import rate_limiter
from app.models import RateLimitAttempt

MAX_ATTEMPTS = 5


async def _staff_login(client, username, password="wrong"):
    return await client.post("/auth/login", json={"username": username, "password": password})


async def test_same_username_from_many_ips_gets_locked(make_client, factory):
    shop = await factory.shop()
    await factory.staff(shop, username="vendor1")

    for i in range(MAX_ATTEMPTS):
        resp = await _staff_login(await make_client(f"10.2.0.{i + 1}"), "vendor1")
        assert resp.status_code == 401

    resp = await _staff_login(await make_client("10.2.0.99"), "vendor1", password="staff-pass")

    # Locked by username even though this IP is new and the password is right
    assert resp.status_code == 429


async def test_same_ip_with_many_usernames_gets_locked(make_client):
    client = await make_client("10.3.0.1")

    for i in range(MAX_ATTEMPTS):
        assert (await _staff_login(client, f"guess{i}")).status_code == 401

    assert (await _staff_login(client, "another-guess")).status_code == 429


async def test_other_ips_and_users_are_not_locked_out(make_client, factory):
    shop = await factory.shop()
    await factory.staff(shop, username="vendor2")
    attacker = await make_client("10.4.0.1")
    for i in range(MAX_ATTEMPTS):
        await _staff_login(attacker, f"guess{i}")

    resp = await _staff_login(await make_client("10.4.0.2"), "vendor2", password="staff-pass")

    assert resp.status_code == 200


async def test_successful_login_does_not_count_toward_lockout(make_client, factory, db_session):
    shop = await factory.shop()
    await factory.staff(shop, username="vendor3")
    client = await make_client("10.5.0.1")

    for _ in range(MAX_ATTEMPTS + 2):
        assert (await _staff_login(client, "vendor3", password="staff-pass")).status_code == 200

    remaining = (await db_session.execute(select(func.count(RateLimitAttempt.id)))).scalar()
    assert remaining == 0


async def test_attempt_is_recorded_before_credentials_are_checked(make_client, factory, db_session, monkeypatch):
    shop = await factory.shop()
    await factory.staff(shop, username="vendor4")
    seen_counts = []

    from app.api import auth

    real_verify = auth.verify_password_async

    async def spy_verify(plain, hashed):
        count = (await db_session.execute(select(func.count(RateLimitAttempt.id)))).scalar()
        seen_counts.append(count)
        return await real_verify(plain, hashed)

    monkeypatch.setattr(auth, "verify_password_async", spy_verify)

    await _staff_login(await make_client("10.6.0.1"), "vendor4")

    # One row for the IP and one for the username already exist while the password is being checked
    assert seen_counts == [2]


async def test_admin_login_is_limited_by_username_too(make_client, factory):
    _, totp = await factory.admin(username="boss")

    for i in range(5):
        resp = await (await make_client(f"10.7.0.{i + 1}")).post(
            "/admin/login", json={"username": "boss", "password": "wrong", "totp_code": "000000"}
        )
        assert resp.status_code == 401

    resp = await (await make_client("10.7.0.50")).post(
        "/admin/login", json={"username": "boss", "password": "admin-pass", "totp_code": totp.now()}
    )
    assert resp.status_code == 429


def test_login_identifiers_cover_ip_and_normalised_username():
    assert rate_limiter.login_identifiers("1.2.3.4", "  Vendor1 ") == ["1.2.3.4", "user:vendor1"]
    assert rate_limiter.login_identifiers("1.2.3.4", None) == ["1.2.3.4"]
