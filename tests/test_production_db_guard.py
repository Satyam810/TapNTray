"""Non-production processes refuse to run against the production database host."""
import pytest

from app.core.config import InsecureConfigurationError, Settings, validate_database_target

PROD_URL = "postgresql+asyncpg://u:p@ep-prod-marker-123.aws.neon.tech/neondb"
DEV_URL = "postgresql+asyncpg://u:p@ep-dev-branch-456.aws.neon.tech/neondb"


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, **{"PRODUCTION_DB_HOST_MARKER": "ep-prod-marker", **overrides})


@pytest.mark.parametrize("env", ["development", "staging", "test"])
def test_non_production_env_refuses_production_db(env):
    with pytest.raises(InsecureConfigurationError) as exc:
        validate_database_target(make_settings(ENV=env, DATABASE_URL=PROD_URL))

    assert "PRODUCTION_DB_HOST_MARKER" in str(exc.value)
    assert "u:p@" not in str(exc.value)


def test_marker_match_is_case_insensitive():
    with pytest.raises(InsecureConfigurationError):
        validate_database_target(make_settings(ENV="development", DATABASE_URL=PROD_URL.upper()))


def test_non_production_env_allows_other_db():
    validate_database_target(make_settings(ENV="development", DATABASE_URL=DEV_URL))


def test_production_env_may_use_production_db():
    validate_database_target(make_settings(ENV="production", DATABASE_URL=PROD_URL))


def test_empty_marker_disables_guard():
    validate_database_target(make_settings(ENV="development", DATABASE_URL=PROD_URL, PRODUCTION_DB_HOST_MARKER=""))


def test_explicit_url_is_checked_instead_of_settings_url():
    cfg = make_settings(ENV="development", DATABASE_URL=DEV_URL)

    with pytest.raises(InsecureConfigurationError):
        validate_database_target(cfg, PROD_URL)


async def test_app_lifespan_refuses_production_db_outside_production(monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "ENV", "development")
    monkeypatch.setattr(main.settings, "PRODUCTION_DB_HOST_MARKER", "ep-prod-marker")
    monkeypatch.setattr(main.settings, "DATABASE_URL", PROD_URL)

    with pytest.raises(InsecureConfigurationError):
        async with main.lifespan(main.app):
            pass
