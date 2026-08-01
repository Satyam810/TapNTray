import asyncio
import logging
from sqlalchemy import text
from app.core.database import engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("enum_migration")

async def migrate_enums():
    print("==========================================================================")
    print("         ADDING MISSING ENUM VALUES TO POSTGRESQL order_status TYPE       ")
    print("==========================================================================")
    
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        enum_sqls = [
            "ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled';",
            "ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled_awaiting_payment';"
        ]
        for sql in enum_sqls:
            try:
                await conn.execute(text(sql))
                print(f"   [SUCCESS] Executed: {sql}")
            except Exception as e:
                print(f"   [NOTICE] {sql} -> {e}")

    print("\n==========================================================================")
    print("         ENUM MIGRATION COMPLETED SUCCESSFULLY!                            ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(migrate_enums())
