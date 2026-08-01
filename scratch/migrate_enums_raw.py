import asyncio
import asyncpg
from app.core.config import settings

async def migrate_raw():
    print("==========================================================================")
    print("         EXECUTING RAW ASYNCPG ENUM ALTERATIONS                           ")
    print("==========================================================================")
    
    url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(url, ssl="require")
    try:
        sqls = [
            "ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled';",
            "ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'scheduled_awaiting_payment';"
        ]
        for sql in sqls:
            try:
                await conn.execute(sql)
                print(f"   [SUCCESS] Executed: {sql}")
            except Exception as e:
                print(f"   [NOTICE] {sql} -> {e}")
    finally:
        await conn.close()

    print("\n==========================================================================")
    print("         RAW ASYNCPG ENUM MIGRATION COMPLETED!                            ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(migrate_raw())
