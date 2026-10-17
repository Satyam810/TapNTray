"""scripts/smoke_test.py against the app itself: every check passes on a healthy app, and a
database behind on migrations fails /ready."""
from sqlalchemy import text

from app.api.health import code_head
from scripts.smoke_test import run_checks


async def at_head(db):
    await db.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    await db.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": code_head()})
    await db.commit()


async def test_all_checks_pass_on_a_healthy_app(client, db_session):
    await at_head(db_session)

    checks = await run_checks(client)

    assert [(c.name, c.detail) for c in checks if not c.ok] == []
    assert len(checks) == 10


async def test_ready_fails_when_migrations_are_behind(client, db_session):
    checks = {c.name: c for c in await run_checks(client)}

    assert not checks["ready (database + migrations)"].ok
    assert checks["health"].ok
