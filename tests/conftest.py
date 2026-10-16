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
    "JWT_SECRET": "test-jwt-secret-for-pytest-only-0123456789",
    "RAZORPAY_KEY_ID": "rzp_test_placeholder",
    "RAZORPAY_KEY_SECRET": "rzp_secret_placeholder",
    "RAZORPAY_WEBHOOK_SECRET": "rzp_webhook_placeholder",
    "WHATSAPP_PHONE_NUMBER_ID": "placeholder",
    "WHATSAPP_BUSINESS_ACCOUNT_ID": "placeholder",
    "WHATSAPP_ACCESS_TOKEN": "placeholder",
    "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "placeholder",
    "WHATSAPP_APP_SECRET": "placeholder",
    "ADMIN_ALERT_PHONE": "",
    "PRODUCTION_DB_HOST_MARKER": "",
    # Timing and limit settings are pinned to the code defaults so a local .env can't change results.
    "ACCESS_TOKEN_EXPIRE_MINUTES": "1440",
    "VENDOR_ACCEPT_TIMEOUT_MINUTES": "2",
    "PAYMENT_WINDOW_MINUTES": "2",
    "ORDER_PICKUP_TIMEOUT_MINUTES": "30",
    "MENU_PAGINATION_PAGE_SIZE": "15",
    "SESSION_STALENESS_TIMEOUT_MINUTES": "15",
    "PICKUP_GRACE_MINUTES": "20",
    "REMINDER_LEAD_MINUTES": "10",
    "SLOT_FEW_LEFT_THRESHOLD": "2",
    "SLOT_LIST_PAGE_SIZE": "8",
    "SLOT_BOOKING_OPENS_AT": "06:00",
    "ADMIN_LOGIN_RATE_LIMIT_MAX_ATTEMPTS": "5",
    "ADMIN_LOGIN_RATE_LIMIT_WINDOW_MINUTES": "15",
    "PAYMENT_GATEWAY_FEE_RATE": "0.0236",
    "DEMO_TEST_PHONES": "+919999900001",
    "RAZORPAY_ROUTE_ENABLED": "false",
    "PLATFORM_COMMISSION_PERCENT": "0",
    "SITE_URL": "https://tapntray.test",
    "WHATSAPP_PUBLIC_NUMBER": "919999900002",
    "LEGAL_DRAFT": "true",
    "LEGAL_LAST_UPDATED": "2026-10-17",
    "LEGAL_ENTITY_NAME": "",
    "LEGAL_ADDRESS": "",
    "SUPPORT_EMAIL": "",
    "GRIEVANCE_OFFICER_NAME": "",
    "GRIEVANCE_OFFICER_EMAIL": "",
    "REFUND_DAYS_MIN": "5",
    "REFUND_DAYS_MAX": "7",
    "LEAD_RATE_LIMIT_PER_HOUR": "5",
})

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.core.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture
async def db_engine():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        # Not in the metadata; tests of /ready create it themselves
        await conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session


@pytest.fixture
async def make_client(db_engine):
    """
    Factory for HTTP clients bound to the test DB. `ip` sets the client address the app sees,
    which the login rate limiter keys on.
    """
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    opened = []

    async def _make(ip: str = "127.0.0.1") -> AsyncClient:
        # ASGITransport does not run the lifespan, so the scheduler, WhatsApp worker
        # and startup schema sync stay off during tests.
        ac = AsyncClient(transport=ASGITransport(app=app, client=(ip, 50000)), base_url="http://test")
        opened.append(ac)
        return ac

    yield _make
    for ac in opened:
        await ac.aclose()
    app.dependency_overrides.clear()


@pytest.fixture
async def client(make_client):
    return await make_client()


@pytest.fixture
def factory(db_session):
    """Builds and commits test rows. See tests/factories.py."""
    from tests.factories import Factory

    return Factory(db_session)


@pytest.fixture
def fake_razorpay(monkeypatch):
    """Replaces the Razorpay client for the test; see tests/fake_razorpay.py."""
    import app.services.razorpay_client as razorpay_client
    from tests.fake_razorpay import FakeRazorpay

    fake = FakeRazorpay()
    monkeypatch.setattr(razorpay_client, "get_razorpay_client", lambda: fake)
    return fake


@pytest.fixture
def sent_whatsapp(monkeypatch):
    """
    Records WhatsApp messages sent to students as (phone, text), wherever the senders were
    imported: send_order_whatsapp, send_whatsapp_message and reply buttons (their body text).
    """
    import app.services.whatsapp as whatsapp_module
    from tests.bot.harness import patch_everywhere

    messages: list[tuple[str | None, str]] = []

    async def fake_order_msg(order, text, template=None):
        messages.append((order.phone_number, text))

    async def fake_text(phone_number, text):
        messages.append((phone_number, text))

    async def fake_buttons(phone_number, body_text, buttons):
        messages.append((phone_number, body_text))

    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, fake_order_msg)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_message, fake_text)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_interactive_buttons, fake_buttons)
    return messages
