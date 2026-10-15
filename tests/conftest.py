import os
import tempfile

# Settings are read once at import time, so the test environment must be set before
# anything under app/ is imported. Explicit env vars override values from a local .env,
# which keeps tests off the real database, Razorpay and WhatsApp.
_TMP_DIR = tempfile.mkdtemp(prefix="tapntray-tests-")
TEST_DB_URL = f"sqlite+aiosqlite:///{os.path.join(_TMP_DIR, 'test.db')}"

os.environ.update({
    "DATABASE_URL": TEST_DB_URL,
    "DB_SSL": "false",
    "DB_ECHO": "false",
    "ENV": "development",
    "JWT_SECRET": "test-jwt-secret",
    "RAZORPAY_KEY_ID": "rzp_test_placeholder",
    "RAZORPAY_KEY_SECRET": "rzp_secret_placeholder",
    "RAZORPAY_WEBHOOK_SECRET": "rzp_webhook_placeholder",
    "WHATSAPP_PHONE_NUMBER_ID": "placeholder",
    "WHATSAPP_BUSINESS_ACCOUNT_ID": "placeholder",
    "WHATSAPP_ACCESS_TOKEN": "placeholder",
    "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "placeholder",
})

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.core.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture
async def db_engine():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client(db_engine):
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    # ASGITransport does not run the lifespan, so the scheduler, WhatsApp worker
    # and startup schema sync stay off during tests.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()
