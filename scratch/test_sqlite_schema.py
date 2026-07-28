import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from app.models import Base

async def init_db():
    engine = create_async_engine("sqlite+aiosqlite:///./test_tapntray.db", echo=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Tables created successfully in SQLite!")
    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(init_db())
