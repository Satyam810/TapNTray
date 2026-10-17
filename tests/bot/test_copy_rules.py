"""
docs/bot-copy.md, checked on every builder in app/bot/messages.py with sample values.

The replay harness (tests/bot/harness.py) checks the same rules on everything the bot really
sends in the replay tests; this file covers builders those transcripts don't reach.
"""
import inspect
import re
import uuid
from datetime import datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bot import messages as m
from tests.bot.harness import BANNED_COPY, MAX_LINES

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("amount, expected", [
    (120, "₹120"), (Decimal("120.00"), "₹120"), (120.0, "₹120"), ("23.56", "₹23.56"),
    (Decimal("23.5"), "₹23.50"), (23.555, "₹23.56"), (0, "₹0"), (None, "₹0"), (Decimal("1499.999"), "₹1500"),
    (Decimal("0.05"), "₹0.05"),
])
def test_format_inr(amount, expected):
    assert m.format_inr(amount) == expected


@pytest.mark.parametrize("start, end, expected", [
    (time(13, 15), time(13, 30), "1:15–1:30 PM"),
    (time(11, 45), time(12, 0), "11:45 AM–12:00 PM"),
    (time(9, 5), time(9, 20), "9:05–9:20 AM"),
])
def test_time_ranges_share_one_am_pm(start, end, expected):
    assert m.slot_range(start, end) == expected


def item(name="Masala Dosa With Extra Chutney Long", variant="Large Family Size", price="120.00"):
    return SimpleNamespace(id=uuid.uuid4(), name=name, variant=variant, current_price=Decimal(price))


SAMPLES = {
    "main_menu": ("Order #12 is ready at Alpha Cafe. Pick up by 1:50 PM.",),
    "status_waiting": (12, "Alpha Cafe"),
    "status_pay": (12, Decimal("120"), 2, "https://rzp.io/i/x"),
    "status_confirmed": (12, "1:15 PM"),
    "status_ready": (12, "https://tapntray.onrender.com/orders/receipt/x"),
    "shop_list": ("North Campus",),
    "shop_closed": ("Alpha Cafe", "6:00 AM"),
    "shop_no_times_left": ("Alpha Cafe",),
    "shop_has_no_categories": ("Alpha Cafe",),
    "category_list": ("Alpha Cafe",),
    "category_has_no_items": ("Snacks",),
    "menu_body": ("Snacks", 2, 3, "Cart: 3 items · ₹140"),
    "cart_summary": (3, Decimal("140")),
    "added_to_cart": (2, "Margherita", "Large", 150.0, 3, ("Olives", 20.0)),
    "cart_edit_body": (3, Decimal("49.50"), "Removed Masala Dosa With Extra Chutney (Large)."),
    "cart_line_prompt": (2, "Masala Dosa (Large)", Decimal("240")),
    "line_removed": ("Masala Dosa (Large)",),
    "line_changed": ("Masala Dosa (Large)", 3),
    "cart_now_empty": ("Alpha Cafe",),
    "sold_out_removed": (["Tea", "Samosa"],),
    "price_changed": ("Tea", Decimal("18")),
    "cart_sold_out": (["Tea", "Samosa"], "Alpha Cafe"),
    "search_results": ("x" * 40, "Shop With A Really Long Name"),
    "no_search_results": ("x" * 40,),
    "no_search_results_in_shop": ("x" * 40, "Alpha Cafe"),
    "not_available_today": (["Samosa", "Masala Dosa With Extra Chutney"],),
    "reorder_nothing_available": (12, "Alpha Cafe"),
    "variant_prompt": ("Coffee",),
    "topping_prompt": ("Margherita (Large)",),
    "pickup_choice": ("Alpha Cafe", ["2× Masala Dosa ₹120", "1× Tea ₹15", "1× Vada ₹30", "1× Coffee ₹25"],
                      Decimal("195.71"), Decimal("4.71"), "Tea sold out, removed · Vada now ₹30"),
    "slot_list_body": (m.TIME_NO_LONGER_BOOKABLE,),
    "all_times_full": ("Alpha Cafe",),
    "typed_time_unavailable": ("1:00 PM", ["1:15 PM", "12:45 PM"]),
    "booking_not_open": ("6:00 AM",),
    "order_accepted_pay": (12, time(13, 15), time(13, 30), Decimal("120"), "https://rzp.io/i/x"),
    "request_sent_full": ("1:15 PM", "Alpha Cafe"),
    "request_sent_by_hand": ("Alpha Cafe",),
    "waiting_for_shop": (12, "Alpha Cafe"),
    "request_declined": ("Alpha Cafe",),
    "legacy_request_declined": (12, True),
    "order_ready": (12, "Alpha Cafe", "1:50 PM", "https://example.test/orders/receipt/x"),
    "picked_up": (12,),
    "rescheduled": (12, "13:15", "13:30"),
    "legacy_order_accepted_pay": (12, Decimal("120.5"), "https://rzp.io/i/x"),
    "student_cancelled_paid": (12, Decimal("120"), "rfnd_1"),
    "cancel_too_late": ("Alpha Cafe", "1:50 PM"),
    "order_cancelled": (12, "post_prep", Decimal("60"), "rfnd_1"),
    "order_cancelled_unpaid": (12,),
    "paid_order_cancelled_by_shop": (12, "Alpha Cafe", Decimal("120"), "rfnd_1"),
    "payment_confirmed": (12, "1:15 PM", "Counter 2, show the QR code"),
    "payment_confirmed_scheduled": (12, "13:15", "13:30", "x" * 60),
    "payment_confirmed_instant": (12, None),
    "already_paid": (12, "1:15 PM"),
    "late_payment_refund": (12, Decimal("120"), "rfnd_1"),
    "extra_payment_refund": (12, Decimal("120"), "rfnd_1", "1:15 PM"),
    "refund_started": (12, Decimal("120"), "rfnd_1"),
    "payment_window_closed": (12, 2),
    "pickup_reminder": (12, "Alpha Cafe", "1:15 PM"),
    "legacy_pickup_reminder": (12, "13:15"),
    "not_collected": (12,),
}
# Builders that return rows/buttons, or helpers that aren't a message on their own.
NOT_MESSAGES = {
    "format_inr", "short", "time_label", "slot_range", "hhmm", "clock", "item_label", "minutes",
    "asap_button", "pickup_buttons", "book_button", "picker_rows", "pick_pages", "shop_rows",
    "shop_page_bounds", "shop_pages", "main_menu_buttons",
    "menu_rows", "cart_count", "cart_line_row",
    "search_shop_row", "search_item_row", "_sizes_and_price",
    "reorder_row", "day_label", "variant_buttons", "variant_rows", "topping_rows", "cart_line", "slot_row",
    "earlier_times_row", "more_times_row", "refund_days",
}


def all_texts() -> list[str]:
    texts = [v for k, v in vars(m).items() if k.isupper() and isinstance(v, str)]
    builders = {name for name, fn in inspect.getmembers(m, inspect.isfunction)
                if fn.__module__ == m.__name__ and not name.startswith("_")}
    assert builders - NOT_MESSAGES == set(SAMPLES), "add a sample for every new message builder"
    for name, args in SAMPLES.items():
        texts.append(getattr(m, name)(*args))
    # refund not accepted by Razorpay yet: the "delayed" wording
    texts += [m.student_cancelled_paid(12, 120, None), m.late_payment_refund(12, 120, None),
              m.order_cancelled(12, "pre_prep", 108, None), m.paid_order_cancelled_by_shop(12, "A", 1, None)]
    return texts


def all_buttons() -> list[dict]:
    variants = [item(variant=v, price=p) for v, p in (("Regular", "100"), ("Extra Large Mug", "1250.50"),
                                                      (None, "35"))]
    return (m.variant_buttons(variants) + m.pickup_buttons("12:45 PM") + [m.book_button(time(12, 45))]
            + m.ADDED_BUTTONS + m.main_menu_buttons(True) + m.QTY_BUTTONS + [m.MENU_BUTTON, m.OTHER_SHOPS_BUTTON, m.SEE_ALL_TIMES_BUTTON, m.PICK_TIME_BUTTON])


def search_rows() -> list[dict]:
    long_shop = SimpleNamespace(id=uuid.uuid4(), name="Shop With A Really Long Name Indeed")
    hit = SimpleNamespace(shop=long_shop, name="Item With A Very Long Menu Name", display_name=None,
                          variants=[item(), item(price="80.5")])
    short_hit = SimpleNamespace(shop=long_shop, name="Chicken Biryani Full Plate", display_name="Biryani",
                                variants=[item(variant=None)])
    return [m.search_shop_row(long_shop, True), m.search_shop_row(long_shop, False),
            m.search_item_row(hit, False, True), m.search_item_row(short_hit, True, True),
            m.search_item_row(short_hit, True, False)]


def all_rows() -> list[dict]:
    long_names = [f"Shop With A Really Long Name {n}" for n in range(12)]
    grouped = [{"name": f"Item With A Very Long Menu Name {n}", "variants": [item(), item(price="80.5")]}
               for n in range(20)]
    shops = [SimpleNamespace(id=n, name=name) for n, name in enumerate(long_names)]
    return (m.shop_rows(shops, {0, 2, 4}, 0) + m.shop_rows(shops, {0, 2, 4}, 1) + m.picker_rows(long_names, 0)
            + m.picker_rows(long_names, 1) + m.menu_rows(grouped, 2, 3, cart_has_items=True)
            + m.variant_rows([item(variant="Extra Extra Large Party Size")] * 4)
            + [m.cart_line_row("x" * 36, "Masala Dosa With Extra Chutney (Large)", 2, Decimal("240"), False),
               m.cart_line_row("y" * 36, "Tea", 1, 0, True)] + m.CART_ROWS_END
            + search_rows()
            + [m.reorder_row(uuid.uuid4(), 1234, "Shop With A Really Long Name", "15 Jan",
                             [f"2× Item With A Very Long Menu Name {n}" for n in range(5)], Decimal("1234.50"))]
            + m.topping_rows([item(name="Double Mozzarella Cheese Burst")] * 12)
            + [m.slot_row(time(11, 45), time(12, 0), 2, True), m.earlier_times_row(time(11, 45)),
               m.more_times_row(time(16, 45))])


def test_every_message_is_at_most_three_lines():
    for text in all_texts():
        assert len(text.split("\n")) <= MAX_LINES, text


def test_no_rupee_spellings_or_filler_in_any_message():
    for text in all_texts():
        assert not BANNED_COPY.search(text), text
    for b in all_buttons():
        assert not BANNED_COPY.search(b["title"]), b
    for r in all_rows():
        assert not BANNED_COPY.search(f"{r['title']} {r.get('description', '')}"), r


def test_button_titles_fit_in_20_characters():
    for b in all_buttons():
        assert len(b["title"]) <= 20, b


def test_list_rows_fit_whatsapp_limits():
    rows = all_rows()
    for r in rows:
        assert len(r["title"]) <= 24, r
        assert len(r.get("description") or "") <= 72, r
    assert len(m.menu_rows([{"name": "x", "variants": [item()]}] * 30, 2, 5, cart_has_items=True)) <= 10
    assert len(m.picker_rows([f"s{n}" for n in range(30)], 1)) <= 10
    many = [SimpleNamespace(id=n, name=f"s{n}") for n in range(30)]
    assert all(len(m.shop_rows(many, set(), p)) <= 10 for p in range(m.shop_pages(30)))


def test_only_allowed_emoji():
    allowed = set("🟢🟡🔴⚡⏰✓")
    emoji = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿]")
    texts = all_texts() + [b["title"] for b in all_buttons()] + [
        f"{r['title']} {r.get('description', '')}" for r in all_rows()]
    for text in texts:
        assert set(emoji.findall(text)) <= allowed, text


def test_clock_is_ist():
    assert m.clock(datetime(2026, 1, 15, 7, 45, tzinfo=timezone.utc)) == "1:15 PM"


def test_no_rs_or_inr_in_student_facing_code():
    """Student copy lives in messages.py; no module that sends WhatsApp builds rupee text itself."""
    senders = ["app/bot", "app/api/orders.py", "app/jobs", "app/orders", "app/services/whatsapp.py"]
    files = []
    for target in senders:
        path = REPO / target
        files += sorted(path.rglob("*.py")) if path.is_dir() else [path]
    for path in files:
        source = path.read_text(encoding="utf-8")
        assert not re.search(r"Rs\.|\bINR\b", source), path
