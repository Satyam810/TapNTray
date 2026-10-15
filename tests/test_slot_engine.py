"""Pure slot maths (app/slots/engine.py): no database, IST wall-clock times throughout."""
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app.slots.engine import (
    DEFAULT_WINDOWS,
    IST,
    CapacityRule,
    SlotTime,
    bookable_slots,
    closest_slots,
    effective_lead,
    effective_limit,
    fill_level,
    generate_slots,
    ist_now,
    slot_datetime_utc,
    windows_for_day,
)

T = time


def st(a: str, b: str) -> SlotTime:
    return SlotTime(time.fromisoformat(a), time.fromisoformat(b))


def at(hh: int, mm: int, day: date = date(2026, 1, 15)) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)


SLOTS_9_TO_5 = generate_slots([(T(9), T(17))], 15)


# ── generating slots ──

def test_generate_slots_drops_partial_tail():
    assert generate_slots([(T(9), T(10, 10))], 15) == [
        st("09:00", "09:15"), st("09:15", "09:30"), st("09:30", "09:45"), st("09:45", "10:00"),
    ]


def test_generate_slots_lunch_break():
    slots = generate_slots([(T(12), T(12, 30)), (T(8), T(9))], 15)

    assert [s.start for s in slots] == [T(8), T(8, 15), T(8, 30), T(8, 45), T(12), T(12, 15)]


def test_generate_slots_other_lengths():
    assert generate_slots([(T(9), T(10))], 20) == [st("09:00", "09:20"), st("09:20", "09:40"), st("09:40", "10:00")]
    assert len(SLOTS_9_TO_5) == 32


def test_windows_default_when_shop_has_no_hours_at_all():
    assert windows_for_day([], weekday=3) == list(DEFAULT_WINDOWS) == [(T(9), T(17))]


def test_windows_only_that_weekday_when_shop_has_hours():
    rows = [(0, T(8), T(11)), (0, T(12), T(16)), (2, T(10), T(14))]

    assert windows_for_day(rows, weekday=0) == [(T(8), T(11)), (T(12), T(16))]
    assert windows_for_day(rows, weekday=6) == []   # closed on a day with no rows


# ── limits and lead time ──

def test_effective_limit_precedence():
    slot = st("12:30", "12:45")
    every_day = CapacityRule(weekday=None, starts_at=T(12), ends_at=T(14), max_orders=6)
    thursday = CapacityRule(weekday=3, starts_at=T(12), ends_at=T(14), max_orders=4)
    elsewhere = CapacityRule(weekday=None, starts_at=T(15), ends_at=T(16), max_orders=1)

    assert effective_limit(slot, 3, default=10, rules=[], override=None) == 10
    assert effective_limit(slot, 3, default=10, rules=[elsewhere], override=None) == 10
    assert effective_limit(slot, 1, default=10, rules=[every_day, thursday], override=None) == 6
    assert effective_limit(slot, 3, default=10, rules=[every_day, thursday], override=None) == 4
    assert effective_limit(slot, 3, default=10, rules=[every_day, thursday], override=0) == 0
    assert effective_limit(slot, 3, default=10, rules=[thursday], override=12) == 12


def test_effective_limit_rule_window_is_half_open():
    rule = CapacityRule(weekday=None, starts_at=T(12), ends_at=T(12, 30), max_orders=2)

    assert effective_limit(st("12:15", "12:30"), 0, default=10, rules=[rule], override=None) == 2
    assert effective_limit(st("12:30", "12:45"), 0, default=10, rules=[rule], override=None) == 10


def test_effective_limit_later_rule_wins_a_tie():
    early = CapacityRule(weekday=None, starts_at=T(11), ends_at=T(14), max_orders=8)
    late = CapacityRule(weekday=None, starts_at=T(12), ends_at=T(13), max_orders=3)

    assert effective_limit(st("12:30", "12:45"), 0, default=10, rules=[late, early], override=None) == 3


def test_effective_lead_adds_busy_minutes():
    assert effective_lead(10, 0) == 10
    assert effective_lead(10, 15) == 25


# ── what can be booked now ──

def test_bookable_slots_start_after_now_plus_lead():
    slots = bookable_slots(SLOTS_9_TO_5, at(12, 7), lead=10, booking_opens_at=T(6))

    assert slots[0] == st("12:30", "12:45")   # 12:17 is inside 12:15-12:30, so the next one


def test_bookable_slots_slot_starting_exactly_at_threshold_is_included():
    assert bookable_slots(SLOTS_9_TO_5, at(12, 5), lead=10, booking_opens_at=T(6))[0] == st("12:15", "12:30")


@pytest.mark.parametrize("now, lead, windows, first", [
    (at(5, 59), 10, [(T(9), T(17))], None),            # before online ordering opens
    (at(6, 0), 10, [(T(9), T(17))], st("09:00", "09:15")),
    (at(16, 40), 10, [(T(9), T(17))], None),           # lead pushes past the last slot
    (at(11, 55), 5, [(T(8), T(11)), (T(12), T(14))], st("12:00", "12:15")),  # lunch break
    (at(23, 55), 10, [(T(0), T(23, 59))], None),       # threshold is tomorrow: today only
])
def test_slots_edges_open_close_lead_break(now, lead, windows, first):
    slots = bookable_slots(generate_slots(windows, 15), now, lead=lead, booking_opens_at=T(6))

    assert (slots[0] if slots else None) == first


def test_fill_level():
    assert fill_level(limit=10, used=7, few_left=2) == "available"
    assert fill_level(limit=10, used=8, few_left=2) == "few_left"
    assert fill_level(limit=10, used=9, few_left=2) == "few_left"
    assert fill_level(limit=10, used=10, few_left=2) == "full"
    assert fill_level(limit=10, used=12, few_left=2) == "full"   # vendor accepted over the limit
    assert fill_level(limit=0, used=0, few_left=2) == "full"     # a peak rule of 0 still takes requests
    assert fill_level(limit=0, used=0, few_left=2, stopped=True) == "stopped"


def test_closest_slots_tie_prefers_earlier():
    candidates = [st("12:00", "12:15"), st("12:30", "12:45"), st("13:30", "13:45")]

    assert closest_slots(T(12, 15), candidates, k=2) == [st("12:00", "12:15"), st("12:30", "12:45")]
    assert closest_slots(T(13, 20), candidates, k=1) == [st("13:30", "13:45")]
    assert closest_slots(T(13, 20), [], k=2) == []


# ── IST, not UTC or server time (bug #4) ──

def test_ist_now_uses_india_date_after_utc_midnight_crossing():
    # 20:00 UTC on the 15th is 01:30 on the 16th in India
    assert ist_now(datetime(2026, 1, 15, 20, 0, tzinfo=timezone.utc)).date() == date(2026, 1, 16)


def test_slot_datetime_utc_converts_ist_wall_clock():
    assert slot_datetime_utc(date(2026, 1, 15), T(12, 30)) == datetime(2026, 1, 15, 7, 0, tzinfo=timezone.utc)
    assert slot_datetime_utc(date(2026, 1, 15), T(12, 30)).utcoffset() == timedelta(0)
