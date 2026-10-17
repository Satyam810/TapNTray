"""
Admin-editable money settings (docs/earning-plans.md). Nothing here needs a code change to adjust.

- Pricing defaults (platform_settings "pricing_defaults"): the student fee, vendor commission and
  overall cut switches and values every shop uses unless it has its own override.
- Shop override (shops.pricing_override): any subset of the same fields.
- Platform costs (platform_settings "platform_costs"): the gateway's percent, Razorpay Route's fee
  per transfer, WhatsApp rates per message kind, and the inputs of the suggested subscription price.

Missing settings fall back to the env defaults in app/core/config.py, so a new database prices
orders exactly as before this feature. Changes only reach orders created afterwards: every order
keeps the numbers it was created with (app/billing/snapshot.py).
"""
import json
from dataclasses import asdict, fields
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.pricing import FeeConfig
from app.core.config import settings
from app.models import PlatformSetting

DEFAULTS_KEY = "pricing_defaults"
COSTS_KEY = "platform_costs"

def _two_places(value: Decimal) -> Decimal:
    """One spelling per value ("2" and "2.00" are both 2.00), so saves and audit rows compare cleanly."""
    return value.quantize(Decimal("0.01"))


Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2), AfterValidator(_two_places)]
Paise = Annotated[int, Field(ge=0, le=1_000_000)]          # up to ₹10,000


class FeeSettings(BaseModel):
    """Every field of FeeConfig, validated. Used for the defaults (all fields) and overrides (some)."""
    model_config = ConfigDict(extra="forbid")
    student_fee_enabled: bool = True
    cover_gateway: bool = True
    extra_percent: Percent = Decimal("0.00")
    flat_fee_paise: Paise = 0
    fee_cap_enabled: bool = False
    max_total_fee_percent: Percent = Decimal("10.00")
    commission_enabled: bool = False
    commission_percent: Percent = Decimal("0.00")
    commission_flat_paise: Paise = 0
    cut_enabled: bool = False
    cut_percent: Percent = Decimal("0.00")

    @model_validator(mode="after")
    def _payout_can_stay_positive(self):
        taken = (self.commission_percent if self.commission_enabled else 0) + (self.cut_percent if self.cut_enabled else 0)
        if taken >= 100:
            raise ValueError("Commission and cut together must stay below 100%, or the shop gets nothing")
        return self


class FeeOverride(BaseModel):
    """A shop's own values; a field left out (or null) uses the default."""
    model_config = ConfigDict(extra="forbid")
    student_fee_enabled: bool | None = None
    cover_gateway: bool | None = None
    extra_percent: Percent | None = None
    flat_fee_paise: Paise | None = None
    fee_cap_enabled: bool | None = None
    max_total_fee_percent: Percent | None = None
    commission_enabled: bool | None = None
    commission_percent: Percent | None = None
    commission_flat_paise: Paise | None = None
    cut_enabled: bool | None = None
    cut_percent: Percent | None = None

    def values(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class PlatformCosts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gateway_fee_percent: Annotated[Decimal, Field(ge=0, le=10, max_digits=4, decimal_places=2),
                                   AfterValidator(_two_places)] = Decimal("2.36")
    route_transfer_fee_paise: Paise = 0           # per transfer, GST included
    wa_rate_service_paise: Paise = 0              # free-form replies inside the 24-hour window
    wa_rate_utility_paise: Paise = 0              # utility templates outside it
    infra_share_paise: Paise = 0                  # hosting etc. per shop per month
    margin_percent: Percent = Decimal("0.00")
    subscription_grace_days: Annotated[int, Field(ge=0, le=60)] = 7


def env_defaults() -> FeeSettings:
    """Before the admin saves anything: today's behaviour (gross-up + PLATFORM_FEE_FLAT, no commission)."""
    return FeeSettings(flat_fee_paise=int(Decimal(str(settings.PLATFORM_FEE_FLAT)) * 100),
                       commission_percent=Decimal(str(settings.PLATFORM_COMMISSION_PERCENT)).quantize(Decimal("0.01")))


def env_costs() -> PlatformCosts:
    return PlatformCosts(gateway_fee_percent=(Decimal(str(settings.PAYMENT_GATEWAY_FEE_RATE)) * 100).quantize(Decimal("0.01")))


def _dump(model: BaseModel) -> str:
    return json.dumps(model.model_dump(mode="json"), sort_keys=True)


async def _read(db: AsyncSession, key: str) -> dict | None:
    raw = await db.scalar(select(PlatformSetting.value).where(PlatformSetting.key == key))
    return json.loads(raw) if raw else None


async def _write(db: AsyncSession, key: str, model: BaseModel) -> None:
    """Upsert, no commit."""
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(PlatformSetting).values(key=key, value=_dump(model), updated_at=datetime.now(timezone.utc))
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[PlatformSetting.key], set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at}))


async def load_defaults(db: AsyncSession) -> FeeSettings:
    stored = await _read(db, DEFAULTS_KEY)
    return FeeSettings(**{**env_defaults().model_dump(), **stored}) if stored else env_defaults()


async def load_costs(db: AsyncSession) -> PlatformCosts:
    stored = await _read(db, COSTS_KEY)
    return PlatformCosts(**{**env_costs().model_dump(), **stored}) if stored else env_costs()


async def save_defaults(db: AsyncSession, values: FeeSettings) -> None:
    await _write(db, DEFAULTS_KEY, values)


async def save_costs(db: AsyncSession, values: PlatformCosts) -> None:
    await _write(db, COSTS_KEY, values)


def effective(defaults: FeeSettings, override: dict | None) -> FeeConfig:
    """Defaults with the shop's override on top, as a FeeConfig (plan rules are applied by quote())."""
    merged = {**defaults.model_dump(), **FeeOverride(**(override or {})).values()}
    # Not re-validated here: a combination is checked when it is saved (app/api/admin_billing.py),
    # and quote() keeps the shop's payout at zero or more whatever happens.
    names = {f.name for f in fields(FeeConfig)}
    return FeeConfig(**{k: v for k, v in merged.items() if k in names})


def as_json(config: FeeConfig) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(config).items()}
