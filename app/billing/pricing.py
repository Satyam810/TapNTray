"""
The pricing engine: what one order costs the student, what the gateway takes, what the shop gets
and what the platform keeps. Pure, all in paise, no database (docs/earning-plans.md).

Student fee (each part has its own switch):
    base = extra_percent of items + flat fee (+ the Route transfer fee when Route is on)
    cover_gateway on : total = ceil((items + base) / (1 - gateway%))   (the gross-up)
    cover_gateway off: total = items + base
    cap on           : fee = min(fee, floor(items x max_total_fee_percent))
Vendor commission: commission_percent of items and/or a flat amount, taken from the shop's payout.
Overall cut: cut_percent of the full order amount (items + fee), taken from the shop's payout.
The shop's payout never goes below zero: commission and cut are reduced to fit (commission first).

platform_net = student_fee + commission + cut - gateway estimate - transfer estimate.
Rounding: the gross-up rounds up to the paisa, so the shop never pays for the gateway; percentages
round half up; the cap rounds down so it is never exceeded.
"""
from dataclasses import asdict, dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

PLANS = ("trial", "commission", "subscription")
HUNDRED = Decimal(100)


def _round(value: Decimal, mode=ROUND_HALF_UP) -> int:
    return int(value.quantize(Decimal(1), rounding=mode))


@dataclass(frozen=True)
class FeeConfig:
    """A plan's money settings after defaults, the shop's override and the plan's own rules."""
    student_fee_enabled: bool = True
    cover_gateway: bool = True
    extra_percent: Decimal = Decimal(0)
    flat_fee_paise: int = 0
    fee_cap_enabled: bool = False
    max_total_fee_percent: Decimal = Decimal(10)
    commission_enabled: bool = False
    commission_percent: Decimal = Decimal(0)
    commission_flat_paise: int = 0
    cut_enabled: bool = False
    cut_percent: Decimal = Decimal(0)


@dataclass(frozen=True)
class Quote:
    plan: str
    items_total_paise: int
    student_fee_paise: int
    total_paise: int                  # what the student pays
    gateway_fee_estimate_paise: int
    transfer_fee_estimate_paise: int
    vendor_commission_paise: int
    overall_cut_paise: int
    shop_payout_paise: int
    platform_net_paise: int

    def as_dict(self) -> dict:
        return asdict(self)


def plan_rules(plan: str, cfg: FeeConfig) -> FeeConfig:
    """Trial and subscription never take commission or a cut; only the commission plan does."""
    if plan not in PLANS:
        raise ValueError(f"unknown plan {plan!r}")
    if plan == "commission":
        return cfg
    return FeeConfig(**{**asdict(cfg), "commission_enabled": False, "cut_enabled": False})


def quote(items_paise: int, cfg: FeeConfig, *, plan: str, gateway_percent: Decimal,
          transfer_fee_paise: int = 0) -> Quote:
    """transfer_fee_paise: Razorpay's Route fee for this order's transfer, 0 when there is none."""
    if items_paise < 0:
        raise ValueError("items total can't be negative")
    gateway = Decimal(gateway_percent) / HUNDRED
    if not Decimal(0) <= gateway < 1:
        raise ValueError("gateway fee percent must be at least 0 and below 100")
    cfg = plan_rules(plan, cfg)
    items = Decimal(items_paise)

    fee = 0
    if cfg.student_fee_enabled:
        base = items * Decimal(cfg.extra_percent) / HUNDRED + cfg.flat_fee_paise
        if cfg.cover_gateway:
            base += transfer_fee_paise
            total = _round((items + base) / (1 - gateway), ROUND_CEILING)
        else:
            total = _round(items + base, ROUND_CEILING)
        fee = total - items_paise
        if cfg.fee_cap_enabled:
            fee = min(fee, _round(items * Decimal(cfg.max_total_fee_percent) / HUNDRED, ROUND_FLOOR))
        fee = max(fee, 0)
    total = items_paise + fee

    commission = 0
    if cfg.commission_enabled:
        commission = _round(items * Decimal(cfg.commission_percent) / HUNDRED) + cfg.commission_flat_paise
    cut = _round(Decimal(total) * Decimal(cfg.cut_percent) / HUNDRED) if cfg.cut_enabled else 0
    # The shop's payout never goes negative: shrink the commission first, then the cut
    commission = min(commission, items_paise)
    cut = min(cut, items_paise - commission)
    payout = items_paise - commission - cut

    gateway_fee = _round(Decimal(total) * gateway)
    net = fee + commission + cut - gateway_fee - transfer_fee_paise
    return Quote(plan, items_paise, fee, total, gateway_fee, transfer_fee_paise, commission, cut, payout, net)


def gateway_fee_for(amount_paise: int, gateway_percent: Decimal) -> int:
    """The gateway's cut of a payment of this size (what a refund loses: Razorpay keeps it)."""
    return _round(Decimal(amount_paise) * Decimal(gateway_percent) / HUNDRED)
