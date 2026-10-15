from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/tapntray"
    DB_SSL: bool = True  # only applied to PostgreSQL URLs
    DB_ECHO: bool = False  # SQL echo logs bound parameters (phone numbers); keep off outside local debugging
    JWT_SECRET: str = "supersecretkeychangeitlater"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours
    RAZORPAY_KEY_ID: str = "rzp_test_placeholder"
    RAZORPAY_KEY_SECRET: str = "rzp_secret_placeholder"
    RAZORPAY_WEBHOOK_SECRET: str = "rzp_webhook_placeholder"
    PAYMENT_GATEWAY_FEE_RATE: float = 0.0236
    
    # ── Tunable Operational Timeouts & Limits ──────────────────
    VENDOR_ACCEPT_TIMEOUT_MINUTES: int = 2
    PAYMENT_WINDOW_MINUTES: int = 3
    ORDER_PICKUP_TIMEOUT_MINUTES: int = 30
    MENU_PAGINATION_PAGE_SIZE: int = 15
    SESSION_STALENESS_TIMEOUT_MINUTES: int = 15
    ADMIN_LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    ADMIN_LOGIN_RATE_LIMIT_WINDOW_MINUTES: int = 15

    ENV: str = "production"

    WHATSAPP_PHONE_NUMBER_ID: str = "placeholder"
    WHATSAPP_BUSINESS_ACCOUNT_ID: str = "placeholder"
    WHATSAPP_ACCESS_TOKEN: str = "placeholder"
    WHATSAPP_WEBHOOK_VERIFY_TOKEN: str = "placeholder"

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def convert_to_async_driver(cls, v: str) -> str:
        if v and v.startswith("postgresql://"):
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)
        # Strip parameters unsupported by asyncpg
        if v and "?" in v:
            base, query = v.split("?", 1)
            params = [
                p for p in query.split("&")
                if not p.startswith("sslmode=") and not p.startswith("channel_binding=")
            ]
            if params:
                v = base + "?" + "&".join(params)
            else:
                v = base
        return v

settings = Settings()
