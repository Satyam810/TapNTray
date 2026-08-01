import re
from datetime import datetime, time, timedelta

SLOTS_GRID = [
    ("09:00", "09:30"), ("09:30", "10:00"), ("10:00", "10:30"), ("10:30", "11:00"),
    ("11:00", "11:30"), ("11:30", "12:00"), ("12:00", "12:30"), ("12:30", "13:00"),
    ("13:00", "13:30"), ("13:30", "14:00"), ("14:00", "14:30"), ("14:30", "15:00"),
    ("15:00", "15:30"), ("15:30", "16:00"), ("16:00", "16:30"), ("16:30", "17:00")
]

def parse_time_to_minutes(text_str: str) -> int | None:
    text = text_str.strip().lower()
    # Match pattern like 1:05, 01:05, 1:05pm, 13:05, 1pm
    m = re.search(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?', text)
    if not m:
        return None
    hours = int(m.group(1))
    minutes = int(m.group(2)) if m.group(2) else 0
    ampm = m.group(3)

    if ampm == "pm" and hours < 12:
        hours += 12
    elif ampm == "am" and hours == 12:
        hours = 0
    elif not ampm and hours < 8:  # Heuristic: e.g. "1:05" means 13:05 PM
        hours += 12

    return hours * 60 + minutes

def find_nearest_open_slot(user_text: str, open_slots: list[tuple[str, str]]) -> tuple[str, str] | None:
    input_mins = parse_time_to_minutes(user_text)
    if input_mins is None or not open_slots:
        return None

    best_slot = None
    min_diff = float("inf")

    for slot_start, slot_end in open_slots:
        start_mins = parse_time_to_minutes(slot_start)
        if start_mins is not None:
            diff = abs(start_mins - input_mins)
            if diff < min_diff:
                min_diff = diff
                best_slot = (slot_start, slot_end)

    return best_slot

def format_slot_time_ampm(slot_time_24h: str) -> str:
    h, m = map(int, slot_time_24h.split(":"))
    t = time(h, m)
    return t.strftime("%I:%M %p").lstrip("0")

# Test custom time parsing
print("=== Custom Time Parser Tests ===")
print("'1:05' ->", parse_time_to_minutes("1:05"), "mins (Expected 785)")
print("'1:05pm' ->", parse_time_to_minutes("1:05pm"), "mins (Expected 785)")
print("'13:05' ->", parse_time_to_minutes("13:05"), "mins (Expected 785)")
print("'9:30am' ->", parse_time_to_minutes("9:30am"), "mins (Expected 570)")

open_sample = [("12:00", "12:30"), ("13:00", "13:30"), ("13:30", "14:00"), ("14:00", "14:30")]
print("\n=== Nearest Slot Selection Test ===")
print("User typed '1:05' -> Nearest Slot:", find_nearest_open_slot("1:05", open_sample))
print("Formatted:", format_slot_time_ampm("13:00"), "-", format_slot_time_ampm("13:30"))
