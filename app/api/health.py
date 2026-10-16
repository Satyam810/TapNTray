"""
/health: the process is up (no database call, for the uptime monitor and Render's health check).
/ready: the database answers and its schema is at the newest migration (after a deploy, before
traffic). Neither says which setting or revision is wrong beyond the revision ids.
"""
import logging
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db

logger = logging.getLogger("app.api.health")

router = APIRouter()

ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def code_head() -> str:
    """The newest migration this code ships with (alembic/versions)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_heads()
    return heads[0] if len(heads) == 1 else ",".join(sorted(heads))


@router.get("/health", tags=["Health"])
async def health_check():
    """
    Health check endpoint to verify that the API is up and running.
    """
    return {"status": "ok"}


@router.get("/ready", tags=["Health"])
async def readiness(db: AsyncSession = Depends(get_db)):
    head = code_head()
    try:
        await db.execute(text("SELECT 1"))
    except Exception as err:
        logger.error(f"/ready: database unreachable: {type(err).__name__}")
        return JSONResponse({"status": "not_ready", "database": "unreachable"}, status_code=503)
    try:
        current = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
    except Exception:
        current = []
    if current != [head]:
        return JSONResponse({"status": "not_ready", "database": "ok", "migrations": "behind",
                             "current": ",".join(current) or None, "head": head}, status_code=503)
    return {"status": "ready", "database": "ok", "migrations": head}
