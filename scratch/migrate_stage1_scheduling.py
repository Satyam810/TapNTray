import asyncio
import os
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.models import Base

import ssl

async def run_migration_for_url(db_url: str, label: str):
    connect_args = {}
    if "sqlite" not in db_url:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        connect_args = {"ssl": ctx, "command_timeout": 60}
    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)

    print("==========================================================================")
    print(f" EXECUTING STAGE 1 SCHEDULING MIGRATION ON: [{label}]")
    print("==========================================================================")

    async with engine.begin() as conn:
        # Create missing tables (e.g. item_slot_overrides)
        await conn.run_sync(Base.metadata.create_all)

        # Add columns to menu_items if not present
        if "sqlite" in db_url:
            try:
                await conn.execute(text("ALTER TABLE menu_items ADD COLUMN default_slot_capacity INTEGER"))
                print("  + Added default_slot_capacity to menu_items (SQLite)")
            except Exception:
                pass
            try:
                await conn.execute(text("ALTER TABLE menu_items ADD COLUMN refund_eligible_after_prep BOOLEAN DEFAULT 0 NOT NULL"))
                print("  + Added refund_eligible_after_prep to menu_items (SQLite)")
            except Exception:
                pass

            # Add columns to orders if not present
            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN scheduled_date TIMESTAMP"))
                print("  + Added scheduled_date to orders (SQLite)")
            except Exception:
                pass
            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN scheduled_slot_start VARCHAR(10)"))
                print("  + Added scheduled_slot_start to orders (SQLite)")
            except Exception:
                pass
            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN scheduled_slot_end VARCHAR(10)"))
                print("  + Added scheduled_slot_end to orders (SQLite)")
            except Exception:
                pass
            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN reminder_sent BOOLEAN DEFAULT 0 NOT NULL"))
                print("  + Added reminder_sent to orders (SQLite)")
            except Exception:
                pass
            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN refund_amount NUMERIC(10, 2)"))
                print("  + Added refund_amount to orders (SQLite)")
            except Exception:
                pass

        else:
            # PostgreSQL
            try:
                await conn.execute(text("ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS default_slot_capacity INTEGER"))
                await conn.execute(text("ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS refund_eligible_after_prep BOOLEAN DEFAULT FALSE NOT NULL"))
                print("  + Verified/Added menu_items columns (PostgreSQL)")
            except Exception as e:
                print(f"  ! Error altering menu_items: {e}")

            try:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_date TIMESTAMP WITH TIME ZONE"))
                await conn.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_start VARCHAR(10)"))
                await conn.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_end VARCHAR(10)"))
                await conn.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS reminder_sent BOOLEAN DEFAULT FALSE NOT NULL"))
                await conn.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS refund_amount NUMERIC(10, 2)"))
                print("  + Verified/Added orders columns (PostgreSQL)")
            except Exception as e:
                print(f"  ! Error altering orders: {e}")

            # Update enum type if PostgreSQL enum is used
            try:
                await conn.execute(text("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled_awaiting_payment'"))
                await conn.execute(text("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled'"))
                await conn.execute(text("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'cancelled'"))
                print("  + Updated order_status PostgreSQL Enum values")
            except Exception as e:
                print(f"  ! Note on enum update: {e}")

    await engine.dispose()
    print("  [OK] Migration completed successfully!\n")

async def main():
    await run_migration_for_url("sqlite+aiosqlite:///./test_tapntray.db", "SQLite Test DB")
    if settings.DATABASE_URL:
        try:
            await run_migration_for_url(settings.DATABASE_URL, "PostgreSQL Target DB")
        except Exception as err:
            print(f"  ! Note: PostgreSQL target DB connection skipped locally ({err}). Render will run schema updates on deploy.")

if __name__ == "__main__":
    asyncio.run(main())
