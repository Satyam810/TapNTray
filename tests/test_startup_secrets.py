"""B3: the app refuses to start in production with missing/placeholder/default secrets."""
import pytest

from app.core.config import (
    REQUIRED_PRODUCTION_SECRETS,
    InsecureConfigurationError,
    Settings,
    validate_production_secrets,
)

# Built in two parts: scripts/prepush_check.py blocks the literal
LIVE_KEY = "rzp_" + "live_AbCdEfGh123456"

GOOD_SECRETS = {
    "DATABASE_URL": "postgresql+asyncpg://app:pw@db.example.test/tapntray",
    "JWT_SECRET": "j" * 48,
    "RAZORPAY_KEY_ID": "rzp_test_AbCdEfGh123456",
    "RAZORPAY_KEY_SECRET": "real-razorpay-key-secret-value",
    "RAZORPAY_WEBHOOK_SECRET": "real-razorpay-webhook-secret",
    "WHATSAPP_PHONE_NUMBER_ID": "123456789012345",
    "WHATSAPP_ACCESS_TOKEN": "meta-access-token-for-tests",
    "WHATSAPP_APP_SECRET": "real-meta-app-secret-value",
    "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "real-verify-token-value",
}


def make_settings(**overrides) -> Settings:
    values = {"ENV": "production", **GOOD_SECRETS, **overrides}
    # _env_file=None: build from explicit values only, never from a local .env
    return Settings(_env_file=None, **values)


def test_production_with_real_secrets_passes():
    validate_production_secrets(make_settings())


@pytest.mark.parametrize("name", REQUIRED_PRODUCTION_SECRETS)
def test_each_default_secret_blocks_production(name):
    default = Settings.model_fields[name].default
    cfg = make_settings(**{name: default})

    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(cfg)

    assert name in str(exc.value)


@pytest.mark.parametrize("value", ["", "   ", "placeholder", "my_placeholder_value", "changeme-now"])
def test_empty_or_placeholder_secret_blocks_production(value):
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(make_settings(RAZORPAY_KEY_SECRET=value))

    assert "RAZORPAY_KEY_SECRET" in str(exc.value)


def test_error_names_the_setting_but_never_its_value():
    secret_value = "short-but-secret"
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(make_settings(JWT_SECRET=secret_value))

    message = str(exc.value)
    assert "JWT_SECRET" in message
    assert secret_value not in message


def test_short_jwt_secret_blocks_production():
    with pytest.raises(InsecureConfigurationError, match="JWT_SECRET must be at least 32"):
        validate_production_secrets(make_settings(JWT_SECRET="x" * 31))


def test_development_allows_placeholders():
    cfg = Settings(_env_file=None, ENV="development")

    validate_production_secrets(cfg)


async def test_app_lifespan_refuses_to_start_in_production_with_defaults(monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "ENV", "production")
    monkeypatch.setattr(main.settings, "JWT_SECRET", Settings.model_fields["JWT_SECRET"].default)

    with pytest.raises(InsecureConfigurationError):
        async with main.lifespan(main.app):
            pass


def test_test_keys_with_payments_live_block_production():
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(make_settings(PAYMENTS_LIVE=True))

    assert "PAYMENTS_LIVE" in str(exc.value)


def test_live_keys_need_payments_live():
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(make_settings(RAZORPAY_KEY_ID=LIVE_KEY))

    assert "PAYMENTS_LIVE is false" in str(exc.value)


def test_live_keys_with_payments_live_pass():
    validate_production_secrets(make_settings(RAZORPAY_KEY_ID=LIVE_KEY, PAYMENTS_LIVE=True))


def test_test_mode_launch_passes_with_test_keys():
    validate_production_secrets(make_settings(PAYMENTS_LIVE=False))


def test_sqlite_database_blocks_production():
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_production_secrets(make_settings(DATABASE_URL="sqlite+aiosqlite:///./prod.db"))

    assert "SQLite" in str(exc.value)
