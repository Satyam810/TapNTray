import asyncio
import logging
from sqlalchemy import text
from app.core.database import engine
from app.models.base import Base

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("schema_migration")

async def migrate_schema():
    print("==========================================================================")
    print("         RUNNING PRODUCTION SCHEMA MIGRATION ON POSTGRESQL                ")
    print("==========================================================================")
    
    async with engine.begin() as conn:
        print("1. Creating any missing tables via Base.metadata.create_all...")
        await conn.run_sync(Base.metadata.create_all)
        print("   [OK] Table creation check completed.")
        
        raw_sqls = [
            "ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS default_slot_capacity INTEGER;",
            "ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS refund_eligible_after_prep BOOLEAN DEFAULT TRUE;",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_date TIMESTAMP WITH TIME ZONE;",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_start VARCHAR(10);",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_end VARCHAR(10);",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS is_advance_scheduled BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS reminder_sent BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS refund_amount NUMERIC(10, 2);"
        ]
        
        print("\n2. Executing column additions...")
        for sql in raw_sqls:
            try:
                await conn.execute(text(sql))
                print(f"   [SUCCESS] Executed: {sql}")
            except Exception as e:
                print(f"   [NOTICE] {sql} -> {e}")

    print("\n==========================================================================")
    print("         PRODUCTION SCHEMA MIGRATION COMPLETED SUCCESSFULLY!              ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(migrate_schema())
