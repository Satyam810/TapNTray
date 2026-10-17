"""
The pricing engine (app/billing/pricing.py) and its settings (app/billing/config.py): every switch
on and off, paise rounding, plan rules, a shop's override on top of the defaults, and the shop's
payout never going below zero. Pure: no database except where settings are loaded and saved.
"""
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.billing.config import (
    FeeOverride, FeeSettings, PlatformCosts, effective, env_defaults, load_costs, load_defaults, save_costs,
    save_defaults,
)
from app.billing.pricing import FeeConfig, gateway_fee_for, quote
from app.services.payment import calculate_checkout_amount
from app.services.razorpay_client import to_paise

GW = Decimal("2.36")
COMMISSION = FeeConfig(commission_enabled=True, commission_percent=Decimal(5), commission_flat_paise=200,
                       cut_enabled=True, cut_percent=Decimal(2))


def q(items=10000, cfg=FeeConfig(), plan="commission", transfer=0, gateway=GW):
    return quote(items, cfg, plan=plan, gateway_percent=gateway, transfer_fee_paise=transfer)


# ── student fee ──

def test_gross_up_only_covers_the_gateway_and_rounds_up_to_the_paisa():
    r = q()
    assert (r.total_paise, r.student_fee_paise, r.gateway_fee_estimate_paise, r.platform_net_paise) == (10242, 242, 242, 0)


def test_extra_percent_and_flat_fee_are_grossed_up_too():
    r = q(cfg=FeeConfig(extra_percent=Decimal(2), flat_fee_paise=500))
    assert (r.total_paise, r.student_fee_paise, r.platform_net_paise) == (10959, 959, 700)


def test_cover_gateway_off_adds_the_fee_without_gross_up():
    r = q(cfg=FeeConfig(cover_gateway=False, extra_percent=Decimal(2), flat_fee_paise=500))
    assert (r.total_paise, r.gateway_fee_estimate_paise, r.platform_net_paise) == (10700, 253, 447)


@pytest.mark.parametrize("cap_on, fee", [(True, 500), (False, 1266)])
def test_fee_cap_switch(cap_on, fee):
    r = q(cfg=FeeConfig(extra_percent=Decimal(10), fee_cap_enabled=cap_on, max_total_fee_percent=Decimal(5)))
    assert r.student_fee_paise == fee


def test_student_fee_off_charges_items_only_and_the_platform_pays_the_gateway():
    r = q(cfg=FeeConfig(student_fee_enabled=False, extra_percent=Decimal(5), flat_fee_paise=900))
    assert (r.total_paise, r.student_fee_paise, r.platform_net_paise) == (10000, 0, -236)


def test_route_transfer_fee_is_in_the_student_fee():
    r = q(cfg=FeeConfig(), transfer=236)
    assert (r.total_paise, r.transfer_fee_estimate_paise, r.platform_net_paise) == (10484, 236, 1)


@pytest.mark.parametrize("items, total", [(1, 2), (100, 103), (98, 101), (12000, 12291), (99999, 102417)])
def test_paise_rounding_on_small_and_odd_amounts(items, total):
    assert q(items).total_paise == total


def test_default_engine_matches_the_old_checkout_formula():
    for paise in range(100, 300_001, 977):
        assert q(paise, FeeConfig(), plan="trial").total_paise == to_paise(calculate_checkout_amount(Decimal(paise) / 100))


@pytest.mark.parametrize("gateway", [Decimal("2"), Decimal("2.36"), Decimal("3")])
def test_gross_up_never_loses_money_on_the_gateway(gateway):
    for paise in range(1, 200_001, 331):
        assert q(paise, FeeConfig(), plan="trial", gateway=gateway).platform_net_paise >= 0, paise


# ── commission and cut ──

def test_commission_percent_plus_flat_and_cut_of_the_full_amount():
    r = q(cfg=COMMISSION)
    assert (r.vendor_commission_paise, r.overall_cut_paise, r.shop_payout_paise, r.platform_net_paise) == (700, 205, 9095, 905)
    assert r.shop_payout_paise + r.vendor_commission_paise + r.overall_cut_paise == r.items_total_paise


@pytest.mark.parametrize("commission_on, cut_on, expected", [
    (True, False, (700, 0)), (False, True, (0, 205)), (False, False, (0, 0)),
])
def test_commission_and_cut_switches(commission_on, cut_on, expected):
    cfg = FeeConfig(commission_enabled=commission_on, commission_percent=Decimal(5), commission_flat_paise=200,
                    cut_enabled=cut_on, cut_percent=Decimal(2))
    r = q(cfg=cfg)
    assert (r.vendor_commission_paise, r.overall_cut_paise) == expected


@pytest.mark.parametrize("plan", ["trial", "subscription"])
def test_trial_and_subscription_never_take_commission_or_cut(plan):
    r = q(cfg=COMMISSION, plan=plan)
    assert (r.vendor_commission_paise, r.overall_cut_paise, r.shop_payout_paise) == (0, 0, 10000)


def test_payout_never_goes_negative():
    huge = FeeConfig(commission_enabled=True, commission_percent=Decimal(90), commission_flat_paise=5000,
                     cut_enabled=True, cut_percent=Decimal(50))
    for items in (0, 1, 99, 1000, 5001, 250_000):
        r = q(items, huge)
        assert r.shop_payout_paise >= 0
        assert r.shop_payout_paise + r.vendor_commission_paise + r.overall_cut_paise == items


def test_half_paisa_rounds_half_up():
    r = q(10, FeeConfig(commission_enabled=True, commission_percent=Decimal(5)))   # 0.5 paisa
    assert r.vendor_commission_paise == 1


def test_bad_inputs_are_refused():
    with pytest.raises(ValueError):
        q(-1)
    with pytest.raises(ValueError):
        q(plan="free")
    with pytest.raises(ValueError):
        q(gateway=Decimal(100))


def test_gateway_fee_for_a_refund():
    assert gateway_fee_for(10242, GW) == 242


# ── settings: defaults, override, validation ──

def test_override_beats_default_and_missing_keys_fall_back():
    defaults = FeeSettings(flat_fee_paise=300, commission_enabled=True, commission_percent=Decimal(5))
    cfg = effective(defaults, {"commission_percent": "8.5", "cover_gateway": False})

    assert (cfg.commission_percent, cfg.cover_gateway, cfg.flat_fee_paise, cfg.commission_enabled) == (
        Decimal("8.5"), False, 300, True)
    assert effective(defaults, None).commission_percent == Decimal(5)


def test_commission_and_cut_together_must_leave_the_shop_something():
    with pytest.raises(ValidationError):
        FeeSettings(commission_enabled=True, commission_percent=Decimal(60), cut_enabled=True, cut_percent=Decimal(40))
    # Switched off, a value doesn't count
    FeeSettings(commission_enabled=True, commission_percent=Decimal(60), cut_enabled=False, cut_percent=Decimal(40))


@pytest.mark.parametrize("bad", [{"commission_percent": "101"}, {"flat_fee_paise": -1}, {"extra_percent": "1.234"},
                                 {"surprise": True}])
def test_override_validation(bad):
    with pytest.raises(ValidationError):
        FeeOverride(**bad)


async def test_defaults_and_costs_start_from_env_and_round_trip(db_session):
    assert await load_defaults(db_session) == env_defaults()
    assert (await load_costs(db_session)).gateway_fee_percent == GW

    await save_defaults(db_session, FeeSettings(flat_fee_paise=100, cut_enabled=True, cut_percent=Decimal("1.5")))
    await save_costs(db_session, PlatformCosts(route_transfer_fee_paise=236, wa_rate_utility_paise=14))
    await db_session.commit()

    assert (await load_defaults(db_session)).cut_percent == Decimal("1.5")
    assert (await load_costs(db_session)).route_transfer_fee_paise == 236
