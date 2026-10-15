"""
Pure slot maths: no database, no clock. Every time here is an IST wall-clock time
(Asia/Kolkata has no DST, so a fixed +05:30 offset is exact). Callers pass `now` in.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Literal, Sequence

IST = timezone(timedelta(hours=5, minutes=30), "IST")

# A shop with no opening-hours rows at all (for example one created after migration 0005)
# is treated as open 09:00-17:00 every day, like the old fixed grid.
DEFAULT_WINDOWS: tuple[tuple[time, time], ...] = ((time(9), time(17)),)

FillLevel = Literal["available", "few_left", "full", "stopped"]


@dataclass(frozen=True, order=True)
class SlotTime:
    start: time
    end: time


@dataclass(frozen=True)
class CapacityRule:
    """A peak override: from starts_at (inclusive) to ends_at (exclusive), weekday None = every day."""
    weekday: int | None
    starts_at: time
    ends_at: time
    max_orders: int


def ist_now(now_utc: datetime) -> datetime:
    return now_utc.astimezone(IST)


def slot_datetime_utc(day: date, at: time) -> datetime:
    """The UTC instant of an IST wall-clock time on an IST date."""
    return datetime.combine(day, at, tzinfo=IST).astimezone(timezone.utc)


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _time(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


def windows_for_day(rows: Sequence[tuple[int, time, time]], weekday: int) -> list[tuple[time, time]]:
    """Opening windows for one weekday from (weekday, opens_at, closes_at) rows; no rows at all = default."""
    if not rows:
        return list(DEFAULT_WINDOWS)
    return sorted((opens, closes) for day, opens, closes in rows if day == weekday)


def generate_slots(windows: Iterable[tuple[time, time]], slot_length: int) -> list[SlotTime]:
    """Back-to-back slots inside each window; a partial last slot is dropped."""
    slots = []
    for opens, closes in sorted(windows):
        t, end = _minutes(opens), _minutes(closes)
        while t + slot_length <= end:
            slots.append(SlotTime(_time(t), _time(t + slot_length)))
            t += slot_length
    return slots


def effective_limit(slot: SlotTime, weekday: int, default: int, rules: Sequence[CapacityRule],
                    override: int | None) -> int:
    """
    The order limit for one slot: the slot's own override, else the most specific peak rule
    containing the slot start (weekday rule over every-day rule, then the later start), else default.
    """
    if override is not None:
        return override
    matching = [
        r for r in rules
        if r.starts_at <= slot.start < r.ends_at and (r.weekday is None or r.weekday == weekday)
    ]
    if not matching:
        return default
    best = max(matching, key=lambda r: (r.weekday is not None, r.starts_at))
    return best.max_orders


def effective_lead(prep_lead: int, busy_extra: int) -> int:
    return prep_lead + busy_extra


def bookable_slots(slots: Sequence[SlotTime], now_ist: datetime, lead: int, booking_opens_at: time) -> list[SlotTime]:
    """
    Today's slots a student can still pick: online ordering has opened for the day, and the
    slot starts at or after now + lead. Today only: nothing once now + lead passes midnight.
    """
    if now_ist.time() < booking_opens_at:
        return []
    threshold = now_ist + timedelta(minutes=lead)
    if threshold.date() != now_ist.date():
        return []
    cutoff = threshold.time().replace(tzinfo=None)
    return [s for s in slots if s.start >= cutoff]


def fill_level(limit: int, used: int, few_left: int, stopped: bool = False) -> FillLevel:
    if stopped:
        return "stopped"
    remaining = limit - used
    if remaining <= 0:
        return "full"
    if remaining <= few_left:
        return "few_left"
    return "available"


def closest_slots(target: time, candidates: Sequence[SlotTime], k: int) -> list[SlotTime]:
    """The k slots whose start is nearest to target; on a tie the earlier slot comes first."""
    ranked = sorted(candidates, key=lambda s: (abs(_minutes(s.start) - _minutes(target)), s.start))
    return ranked[:k]
