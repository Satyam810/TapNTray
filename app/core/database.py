from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.core.config import settings


def db_connect_args(url: str) -> dict:
    """
    Driver connect args for the given URL. SSL is only passed to PostgreSQL (asyncpg),
    and only when DB_SSL is enabled; SQLite takes no ssl argument.
    """
    if settings.DB_SSL and url.startswith("postgresql"):
        return {"ssl": True}
    return {}


# Create async engine (SSL for Neon PostgreSQL is controlled by DB_SSL)
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DB_ECHO,
    future=True,
    connect_args=db_connect_args(settings.DATABASE_URL)
)

# Create sessionmaker for async sessions
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
