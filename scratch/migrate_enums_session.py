import asyncio
from sqlalchemy import text
from app.core.database import AsyncSessionLocal

async def migrate_enums_session():
    print("==========================================================================")
    print("         EXECUTING ENUM MIGRATION VIA AsyncSessionLocal                   ")
    print("==========================================================================")
    
    async with AsyncSessionLocal() as session:
        for val in ['scheduled', 'scheduled_awaiting_payment']:
            try:
                await session.execute(text(f"ALTER TYPE order_status ADD VALUE IF NOT EXISTS '{val}'"))
                await session.commit()
                print(f"   [SUCCESS] Added enum value '{val}'")
            except Exception as e:
                print(f"   [NOTICE] {val} -> {e}")

    print("\n==========================================================================")
    print("         ENUM MIGRATION COMPLETED!                                         ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(migrate_enums_session())
