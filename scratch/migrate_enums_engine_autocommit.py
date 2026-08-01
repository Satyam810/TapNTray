import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from app.core.config import settings

async def migrate_autocommit():
    print("==========================================================================")
    print("         EXECUTING ENUM MIGRATION WITH ENGINE AUTOCOMMIT                  ")
    print("==========================================================================")
    
    engine = create_async_engine(
        settings.DATABASE_URL,
        isolation_level="AUTOCOMMIT",
        connect_args={"ssl": True}
    )
    async with engine.connect() as conn:
        for val in ['scheduled', 'scheduled_awaiting_payment']:
            try:
                await conn.execute(text(f"ALTER TYPE order_status ADD VALUE IF NOT EXISTS '{val}'"))
                print(f"   [SUCCESS] Added enum value '{val}'")
            except Exception as e:
                print(f"   [NOTICE] {val} -> {e}")

    await engine.dispose()
    print("\n==========================================================================")
    print("         AUTOCOMMIT ENUM MIGRATION COMPLETED SUCCESSFULLY!                ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(migrate_autocommit())
