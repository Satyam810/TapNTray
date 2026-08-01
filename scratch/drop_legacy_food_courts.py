import asyncio
import sys
import os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

async def drop_food_courts(db_url: str, label: str):
    connect_args = {}
    if "postgresql" in db_url:
        connect_args = {"ssl": True}

    print(f"\n==========================================================================")
    print(f" DROPPING LEGACY food_courts TABLE & FOREIGN KEYS ON: [{label}]")
    print(f"==========================================================================")

    try:
        engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
        async with engine.begin() as conn:
            if "postgresql" in db_url:
                await conn.execute(text("ALTER TABLE shops DROP COLUMN IF EXISTS food_court_id CASCADE;"))
                await conn.execute(text("ALTER TABLE conversation_state DROP COLUMN IF EXISTS selected_food_court_id CASCADE;"))
                await conn.execute(text("DROP TABLE IF EXISTS food_courts CASCADE;"))
            else:
                # SQLite
                try:
                    await conn.execute(text("ALTER TABLE shops DROP COLUMN food_court_id;"))
                except Exception: pass
                try:
                    await conn.execute(text("ALTER TABLE conversation_state DROP COLUMN selected_food_court_id;"))
                except Exception: pass
                await conn.execute(text("DROP TABLE IF EXISTS food_courts;"))

        print(f"  [OK] Successfully dropped food_courts table & columns from [{label}]!")
        await engine.dispose()
    except Exception as e:
        print(f"  [ERROR] {label}: {e}")

async def run_migration():
    if os.path.exists("verify_full_campus.db"):
        await drop_food_courts("sqlite+aiosqlite:///./verify_full_campus.db", "SQLite Local DB")
    if settings.DATABASE_URL:
        await drop_food_courts(settings.DATABASE_URL, "PostgreSQL DB")

if __name__ == "__main__":
    asyncio.run(run_migration())
