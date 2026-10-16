"""
Every text the bot sends to students. Handlers never build user-facing strings themselves.

The rules are in docs/bot-copy.md: at most 3 short lines, money only via format_inr(), no filler,
one message per step (text that goes with a list or buttons is its body). Button titles fit in
20 characters, list row titles in 24.

Wording here is pinned by the replay snapshots in tests/bot/snapshots/; a copy change means
re-recording them (BOT_SNAPSHOT_UPDATE=1 pytest tests/bot) and reviewing the diff.
"""
from datetime import datetime, time, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import List

from app.bot.cart import safe_float_price
from app.bot.slots import format_slot_time_ampm
from app.core.config import settings
from app.models import MenuItem
from app.slots.engine import IST

MAX_BUTTON_TITLE = 20
MAX_ROW_TITLE = 24
MAX_ROW_DESCRIPTION = 72

# Menu items per list page: 7 items + previous + next + checkout = WhatsApp's 10 rows.
PAGE_SIZE = min(settings.MENU_PAGINATION_PAGE_SIZE, 7)
# Areas, blocks, shops, categories per list page: 8 + previous + next.
PICK_PAGE_SIZE = 8


# ── formatting ──

def format_inr(amount) -> str:
    """₹120 when whole, ₹23.56 otherwise. The only way money is written."""
    value = Decimal(str(amount if amount is not None else 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value == value.to_integral_value():
        return f"₹{int(value)}"
    return f"₹{value}"


def short(name: str, limit: int) -> str:
    name = name or ""
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def time_label(t: time) -> str:
    """09:05 -> 9:05 AM"""
    return format_slot_time_ampm(t.strftime("%H:%M"))


def slot_range(start: time, end: time) -> str:
    """1:15–1:30 PM; 11:45 AM–12:00 PM when the ends differ."""
    first, last = time_label(start), time_label(end)
    if first[-2:] == last[-2:]:
        return f"{first[:-3]}–{last}"
    return f"{first}–{last}"


def hhmm(t: time) -> str:
    return t.strftime("%H%M")


def clock(dt_utc: datetime) -> str:
    """A UTC instant as an IST wall-clock time, e.g. 12:30 PM (naive values from SQLite are UTC)."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return format_slot_time_ampm(dt_utc.astimezone(IST).strftime("%H:%M"))


def item_label(name: str, variant: str | None) -> str:
    return f"{name} ({variant})" if variant else name


def minutes(n: int) -> str:
    return f"{n} min"


# ── shared buttons ──

MENU_ID = "menu"   # a greeting, so the dispatcher restarts at the main menu
MENU_BUTTON = {"id": MENU_ID, "title": "Menu"}
NEXT_ID, PREV_ID = "next", "prev"
CHECKOUT_ID = "done"
ADD_MORE_ID = "add_more"
EDIT_CART_ID = "edit_cart"
ASAP_ID = "when_asap"
CHOOSE_ID = "when_choose"
OTHER_SHOPS_ID = "other_shops"
PICK_TIME_BUTTON = {"id": CHOOSE_ID, "title": "⏰ Pick a time"}
SEE_ALL_TIMES_BUTTON = {"id": CHOOSE_ID, "title": "See all times"}
OTHER_SHOPS_BUTTON = {"id": OTHER_SHOPS_ID, "title": "Other shops"}
EDIT_CART_BUTTON = {"id": EDIT_CART_ID, "title": "Edit cart"}
CHECKOUT_BUTTON = {"id": CHECKOUT_ID, "title": "Checkout"}
ADDED_BUTTONS = [CHECKOUT_BUTTON, {"id": ADD_MORE_ID, "title": "Add more"}, EDIT_CART_BUTTON]


def asap_button(asap_time: str) -> dict:
    return {"id": ASAP_ID, "title": f"⚡ ASAP · {asap_time}"}


def pickup_buttons(asap_time: str) -> List[dict]:
    return [asap_button(asap_time), PICK_TIME_BUTTON, EDIT_CART_BUTTON]


def book_button(start: time) -> dict:
    return {"id": f"slot_{hhmm(start)}", "title": time_label(start)}


# ── errors and dead ends (sent with the Menu button) ──

UNKNOWN_INPUT = "Didn't get that. Tap an option below."
UNEXPECTED_ERROR = "Something broke on our side. Tap Menu to start again."
NO_ACTIVE_AREAS = "No areas are taking orders right now."


# ── main menu (a greeting, an unknown first message, a stale or finished conversation) ──

MAIN_MENU_BODY = "What would you like to do?"
BROWSE_ID, SEARCH_ID, REORDER_ID = "browse", "search", "reorder"
BROWSE_BUTTON = {"id": BROWSE_ID, "title": "Browse"}
SEARCH_BUTTON = {"id": SEARCH_ID, "title": "Search"}
REORDER_BUTTON = {"id": REORDER_ID, "title": "Reorder"}


def main_menu(notice: str | None = None) -> str:
    """The student's latest active order, if there is one, goes on the first line."""
    return f"{notice}\n{MAIN_MENU_BODY}" if notice else MAIN_MENU_BODY


def main_menu_buttons(can_reorder: bool) -> List[dict]:
    return [BROWSE_BUTTON, SEARCH_BUTTON] + ([REORDER_BUTTON] if can_reorder else [])


# The latest active order, one line above the main menu

def status_waiting(order_ref, shop_name: str) -> str:
    return f"Order #{order_ref} · Waiting for {shop_name} to confirm"


def status_pay(order_ref, amount, minutes_left: int, url: str | None) -> str:
    """minutes_left: what is left of the pay window, rounded up (at least 1)."""
    where = f": {url}" if url else " with the link above"
    return f"Order #{order_ref} · Pay {format_inr(amount)} within {minutes(minutes_left)}{where}"


def status_confirmed(order_ref, ready_time: str | None) -> str:
    """Paid, or paid and being prepared."""
    return f"Order #{order_ref} · Confirmed for {ready_time}" if ready_time else f"Order #{order_ref} · Confirmed"


def status_ready(order_ref, receipt_url: str) -> str:
    return f"Order #{order_ref} is ready. Show QR: {receipt_url}"


# ── area / shop / category lists ──

AREA_BODY = "Pick your area."
AREA_BUTTON, AREA_SECTION = "Areas", "Areas"
SHOP_BUTTON, SHOP_SECTION = "Shops", "Shops"
CATEGORY_BUTTON, CATEGORY_SECTION = "Categories", "Categories"


def picker_rows(names: List[str], page: int, descriptions: List[str] | None = None) -> List[dict]:
    """One page of a numbered pick list. Row ids are the 1-based position, so typing it works too."""
    start = page * PICK_PAGE_SIZE
    end = min(start + PICK_PAGE_SIZE, len(names))
    rows = [{"id": PREV_ID, "title": "Previous"}] if start > 0 else []
    for idx in range(start, end):
        row = {"id": str(idx + 1), "title": short(names[idx], MAX_ROW_TITLE)}
        description = descriptions[idx] if descriptions else ""
        if len(names[idx]) > MAX_ROW_TITLE:
            description = f"{names[idx]} · {description}" if description else names[idx]
        if description:
            row["description"] = short(description, MAX_ROW_DESCRIPTION)
        rows.append(row)
    if end < len(names):
        rows.append({"id": NEXT_ID, "title": "More"})
    return rows


def pick_pages(count: int) -> int:
    return max(1, (count + PICK_PAGE_SIZE - 1) // PICK_PAGE_SIZE)


def shop_list(area_name: str) -> str:
    return f"Shops in {area_name}"


SHOP_PAGE_ROWS = 10   # one WhatsApp list: 9 shops + "More shops", or up to 10 shops when the rest fit


def shop_page_bounds(count: int, page: int) -> tuple[int, int]:
    """[start, end) of one page of the shop list."""
    start = 0
    for _ in range(page):
        if count - start <= SHOP_PAGE_ROWS:
            break
        start += SHOP_PAGE_ROWS - 1
    end = count if count - start <= SHOP_PAGE_ROWS else start + SHOP_PAGE_ROWS - 1
    return start, end


def shop_pages(count: int) -> int:
    pages, start = 1, 0
    while count - start > SHOP_PAGE_ROWS:
        start += SHOP_PAGE_ROWS - 1
        pages += 1
    return pages


def shop_rows(shops, open_ids, page: int = 0) -> List[dict]:
    """Open shops first (the caller sorts them), each marked Open or Closed. Row id = position in the whole list."""
    start, end = shop_page_bounds(len(shops), page)
    rows = []
    for idx in range(start, end):
        shop = shops[idx]
        description = "Open" if shop.id in open_ids else "Closed"
        if len(shop.name) > MAX_ROW_TITLE:
            description = f"{shop.name} · {description}"
        rows.append({"id": str(idx + 1), "title": short(shop.name, MAX_ROW_TITLE),
                     "description": short(description, MAX_ROW_DESCRIPTION)})
    if end < len(shops):
        rows.append({"id": NEXT_ID, "title": "More shops"})
    return rows


# The admin paused ordering on the whole campus (admin panel, Settings)
ORDERING_PAUSED = "Ordering is paused for now. Try again later."


def shop_closed(shop_name: str, opens_at: str | None = None) -> str:
    return f"{shop_name} is closed. Opens {opens_at}." if opens_at else f"{shop_name} is closed."


def shop_no_times_left(shop_name: str) -> str:
    return f"{shop_name} has no pickup times left today."


def shop_has_no_categories(shop_name: str) -> str:
    return f"{shop_name} has no menu up yet."


def category_list(shop_name: str) -> str:
    return f"{shop_name}: pick a category"


def category_has_no_items(category_name: str) -> str:
    return f"Nothing in {category_name} right now. Pick another category."


# ── menu ──

MENU_LIST_BUTTON = "See items"


def _price_range(variants) -> str:
    prices = [safe_float_price(v.current_price) for v in variants]
    low, high = min(prices), max(prices)
    return format_inr(low) if low == high else f"{format_inr(low)}–{format_inr(high)}"


def cart_summary(count: int, total) -> str:
    noun = "item" if count == 1 else "items"
    return f"Cart: {count} {noun} · {format_inr(total)}"


def menu_body(cat_name: str, page: int, total_pages: int, summary: str | None = None) -> str:
    title = f"{cat_name} · page {page}/{total_pages}" if total_pages > 1 else cat_name
    body = f"{title}\nTap an item. Type 1 x2 for two."
    return f"{body}\n{summary}" if summary else body


def menu_rows(grouped_items: List[dict], page: int, total_pages: int, cart_has_items: bool) -> List[dict]:
    start = (page - 1) * PAGE_SIZE
    rows = [{"id": PREV_ID, "title": "Previous page"}] if page > 1 else []
    for idx, entry in enumerate(grouped_items[start:start + PAGE_SIZE], start + 1):
        variants = entry.get("variants", [])
        if not variants:
            continue
        if len(variants) == 1:
            size = f"{variants[0].variant} · " if variants[0].variant else ""
            description = size + format_inr(safe_float_price(variants[0].current_price))
        else:
            description = f"{len(variants)} sizes · {_price_range(variants)}"
        title = entry.get("display_name") or entry["name"]
        if len(title) > MAX_ROW_TITLE or title != entry["name"]:   # a short display_name: full name below
            description = f"{entry['name']} · {description}"
        rows.append({"id": str(idx), "title": short(title, MAX_ROW_TITLE),
                     "description": short(description, MAX_ROW_DESCRIPTION)})
    if page < total_pages:
        rows.append({"id": NEXT_ID, "title": "Next page"})
    if cart_has_items:
        rows.append({"id": CHECKOUT_ID, "title": "Checkout"})
    return rows


def cart_count(cart: dict) -> int:
    return sum(int(entry.get("qty", 0)) for entry in (cart.get("items") or {}).values() if isinstance(entry, dict))


def added_to_cart(qty: int, name: str, variant: str | None, price: float, items_in_cart: int,
                  topping: tuple[str, float] | None = None) -> str:
    line = f"Added {qty}× {item_label(name, variant)} {format_inr(price * qty)}"
    if topping:
        line += f" + {qty}× {topping[0]} {format_inr(topping[1] * qty)}"
    noun = "item" if items_in_cart == 1 else "items"
    return f"{line}\nCart: {items_in_cart} {noun}"


EMPTY_CART = "Your cart is empty. Tap an item first."


# ── edit cart: the cart's lines, then −1 / +1 / Remove for one line ──

CART_LIST_BUTTON, CART_SECTION = "Cart", "Your cart"
LINE_PREFIX = "line_"
QTY_DEC_ID, QTY_INC_ID, QTY_REMOVE_ID = "qty_dec", "qty_inc", "qty_remove"
QTY_BUTTONS = [{"id": QTY_DEC_ID, "title": "−1"}, {"id": QTY_INC_ID, "title": "+1"},
               {"id": QTY_REMOVE_ID, "title": "Remove"}]
CART_ROWS_END = [{"id": CHECKOUT_ID, "title": "Checkout"}, {"id": ADD_MORE_ID, "title": "Add items"}]
CART_LINES_SHOWN = 8   # + Checkout + Add items = WhatsApp's 10 rows


def cart_edit_body(count: int, total, note: str | None = None) -> str:
    lines = [note] if note else []
    lines += [f"Your cart · {count} {'item' if count == 1 else 'items'} · {format_inr(total)}",
              "Tap an item to change it."]
    return "\n".join(lines)


def cart_line_row(item_id: str, label: str, qty: int, line_total, sold_out: bool) -> dict:
    description = "Sold out · tap to remove" if sold_out else f"{qty}× · {format_inr(line_total)}"
    row = {"id": f"{LINE_PREFIX}{item_id}", "title": short(label, MAX_ROW_TITLE), "description": description}
    if len(label) > MAX_ROW_TITLE:
        row["description"] = short(f"{label} · {description}", MAX_ROW_DESCRIPTION)
    return row


def cart_line_prompt(qty: int, label: str, line_total) -> str:
    return f"{qty}× {label} {format_inr(line_total)}"


def line_removed(label: str) -> str:
    return f"Removed {label}."


def line_changed(label: str, qty: int) -> str:
    return f"{label}: {qty} in cart."


def cart_now_empty(shop_name: str) -> str:
    return f"Cart is empty.\n{category_list(shop_name)}"


def sold_out_removed(names: List[str]) -> str:
    return f"{', '.join(names)} sold out, removed"


def price_changed(label: str, price) -> str:
    return f"{label} now {format_inr(price)}"


def cart_sold_out(names: List[str], shop_name: str) -> str:
    return f"{', '.join(names)} sold out. Cart is empty.\n{category_list(shop_name)}"


# ── search (campus-wide from the main menu, or typed words inside a shop) ──

SEARCH_PROMPT = "Type a dish or shop name, e.g. dosa."
QUERY_TOO_SHORT = "Type a word of at least 3 letters to search."
SEARCH_LIST_BUTTON, SEARCH_SECTION = "Results", "Results"
SHOP_RESULT_PREFIX, ITEM_RESULT_PREFIX = "s_", "i_"
ITEM_SOLD_OUT = "That item just sold out. Search again or tap Menu."


def search_results(query: str, shop_name: str | None = None) -> str:
    where = f" at {shop_name}" if shop_name else ""
    return f'Results for "{query}"{where}\nTap one to order.'


def no_search_results(query: str) -> str:
    return f'No match for "{query}". Try another word.'


def no_search_results_in_shop(query: str, shop_name: str) -> str:
    return f'No match for "{query}" at {shop_name}.\n{category_list(shop_name)}'


def _sizes_and_price(variants) -> str:
    if len(variants) == 1:
        size = f"{variants[0].variant} · " if variants[0].variant else ""
        return size + format_inr(safe_float_price(variants[0].current_price))
    return f"{len(variants)} sizes · {_price_range(variants)}"


def search_shop_row(shop, is_open: bool) -> dict:
    description = f"Shop · {'Open' if is_open else 'Closed'}"
    if len(shop.name) > MAX_ROW_TITLE:
        description = f"{shop.name} · {description}"
    return {"id": f"{SHOP_RESULT_PREFIX}{shop.id}", "title": short(shop.name, MAX_ROW_TITLE),
            "description": short(description, MAX_ROW_DESCRIPTION)}


def search_item_row(hit, is_open: bool, with_shop: bool) -> dict:
    """An item result: the shop (campus-wide) and the price; sizes of one item are one row."""
    title = hit.display_name or hit.name
    parts = [hit.shop.name] if with_shop else []
    parts.append(_sizes_and_price(hit.variants))
    if not is_open:
        parts.append("Closed")
    description = " · ".join(parts)
    if len(title) > MAX_ROW_TITLE or title != hit.name:
        description = f"{hit.name} · {description}"
    return {"id": f"{ITEM_RESULT_PREFIX}{hit.variants[0].id}", "title": short(title, MAX_ROW_TITLE),
            "description": short(description, MAX_ROW_DESCRIPTION)}


# ── reorder: the last paid orders, rebuilt at today's prices ──

REORDER_BODY = "Pick an order to repeat. Today's prices apply."
REORDER_LIST_BUTTON, REORDER_SECTION = "Past orders", "Past orders"
REORDER_PREFIX = "re_"


def day_label(dt_utc: datetime) -> str:
    """A UTC instant as its IST day, e.g. 15 Jan."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    day = dt_utc.astimezone(IST)
    return f"{day.day} {day.strftime('%b')}"


def reorder_row(order_id, order_ref, shop_name: str, day: str, lines: List[str], total) -> dict:
    return {"id": f"{REORDER_PREFIX}{order_id}", "title": short(f"#{order_ref} {shop_name}", MAX_ROW_TITLE),
            "description": short(f"{day} · {', '.join(lines)} · {format_inr(total)}", MAX_ROW_DESCRIPTION)}


def not_available_today(names: List[str]) -> str:
    return f"{', '.join(names)} not available today"


def reorder_nothing_available(order_ref, shop_name: str) -> str:
    return f"Nothing from order #{order_ref} is available today.\n{category_list(shop_name)}"


# ── sizes ──

VARIANT_LIST_BUTTON = "See sizes"
VARIANT_SECTION = "Sizes"


def variant_prompt(item_name: str) -> str:
    return f"{item_name}: pick a size"


def variant_buttons(variants: List[MenuItem]) -> List[dict]:
    """Up to 3 sizes: reply buttons."""
    buttons = []
    for v in variants[:3]:
        price = format_inr(safe_float_price(v.current_price))
        size = short(v.variant or "Regular", MAX_BUTTON_TITLE - len(price) - 1)
        buttons.append({"id": f"var_{v.id}", "title": f"{size} {price}"})
    return buttons


def variant_rows(variants: List[MenuItem]) -> List[dict]:
    """More than 3 sizes: a list (at most 10 rows), so every size can be tapped."""
    return [
        {"id": f"var_{v.id}", "title": short(v.variant or "Regular", MAX_ROW_TITLE),
         "description": format_inr(safe_float_price(v.current_price))}
        for v in variants[:10]
    ]


# ── toppings ──

TOPPING_LIST_BUTTON = "Toppings"
TOPPING_SECTION = "Toppings"


def topping_prompt(item_label_text: str) -> str:
    return f"Add a topping to {item_label_text}?"


def topping_rows(toppings: List[MenuItem]) -> List[dict]:
    """WhatsApp lists allow 10 rows: up to 9 toppings plus the skip row."""
    rows = [
        {"id": f"top_{t.id}", "title": short(t.name, MAX_ROW_TITLE),
         "description": format_inr(safe_float_price(t.current_price))}
        for t in toppings[:9]
    ]
    rows.append({"id": "top_skip", "title": "No topping"})
    return rows


# ── checkout: pickup time, then accept, then pay ──

SLOT_LIST_BUTTON = "See times"
SLOT_SECTION = "Pickup times"


def cart_line(qty: int, name: str, variant: str | None, line_total) -> str:
    return f"{qty}× {item_label(name, variant)} {format_inr(line_total)}"


def pickup_choice(shop_name: str, lines: List[str], checkout_total, fee, note: str | None = None) -> str:
    """
    The cart before checkout, one line of items (3 shown at most). `note` says what changed since
    the items were picked (sold out and removed, a new price, not available on a reorder).
    """
    items = ", ".join(lines[:3]) + (f", +{len(lines) - 3} more" if len(lines) > 3 else "")
    total = f"Total {format_inr(checkout_total)}"
    if fee:
        total += f" incl. {format_inr(fee)} payment fee"
    first = f"{shop_name} · {note}" if note else shop_name
    return f"{first}\n{items}\n{total}"


def slot_list_body(prefix: str | None = None) -> str:
    lines = [prefix] if prefix else []
    lines += ["Pickup today · 🟢 open 🟡 few left", "Or type a time, e.g. 1:15 pm"]
    return "\n".join(lines)


TIME_NO_LONGER_BOOKABLE = "That time just filled up."


def slot_row(start: time, end: time, remaining: int, few_left: bool) -> dict:
    return {"id": f"slot_{hhmm(start)}", "title": slot_range(start, end),
            "description": f"🟡 {remaining} left" if few_left else "🟢 Open"}


def earlier_times_row(before: time) -> dict:
    return {"id": f"slots_before_{hhmm(before)}", "title": "Earlier times", "description": f"Before {time_label(before)}"}


def more_times_row(after: time) -> dict:
    return {"id": f"slots_after_{hhmm(after)}", "title": "Later times", "description": f"After {time_label(after)}"}


def all_times_full(shop_name: str) -> str:
    return f"Every time at {shop_name} is full for this order.\nTap ASAP to ask the shop to fit you in."


def typed_time_unavailable(typed: str, alternatives: List[str]) -> str:
    return f"{typed} isn't free. Closest: {', '.join(alternatives)}."


def booking_not_open(opens_at: str) -> str:
    return f"Ordering for today opens at {opens_at}."


def order_accepted_pay(order_ref, start: time, end: time, total, url: str) -> str:
    return (f"Order #{order_ref} accepted · Pickup {slot_range(start, end)}\n"
            f"Pay {format_inr(total)} within {minutes(settings.PAYMENT_WINDOW_MINUTES)}: {url}")


def request_sent_full(slot_time: str, shop_name: str) -> str:
    return (f"{slot_time} is full. Asked {shop_name} to fit you in. "
            f"Answer within {minutes(settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)}.")


def request_sent_by_hand(shop_name: str) -> str:
    return (f"{shop_name} is confirming orders by hand. "
            f"Answer within {minutes(settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)}.")


def waiting_for_shop(order_ref, shop_name: str) -> str:
    return (f"Order #{order_ref} is with {shop_name}. Answer within "
            f"{minutes(settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)}.\nType cancel to withdraw it.")


def request_declined(shop_name: str) -> str:
    return f"{shop_name} couldn't take this order. Not charged."


def legacy_request_declined(order_ref, timed_out: bool) -> str:
    reason = "wasn't accepted in time" if timed_out else "was declined by the shop"
    return f"Order #{order_ref} {reason}. Not charged."


PAYMENT_LINK_FAILED = "Couldn't create the payment link, so the order wasn't placed. Not charged."
CART_ITEMS_GONE = "Some items in your cart aren't sold any more."


# ── ready and picked up ──

def order_ready(order_ref, shop_name: str, deadline_time: str | None, receipt_url: str) -> str:
    first = f"Order #{order_ref} is ready at {shop_name}."
    if deadline_time:
        first += f" Pick up by {deadline_time}."
    return f"{first}\nShow QR at counter: {receipt_url}"


def picked_up(order_ref) -> str:
    return f"Order #{order_ref} picked up. Enjoy your meal."


def rescheduled(order_ref, slot_start: str, slot_end: str) -> str:
    return f"Order #{order_ref} moved to {format_slot_time_ampm(slot_start)}–{format_slot_time_ampm(slot_end)}."


def legacy_order_accepted_pay(order_ref, total, url: str) -> str:
    return (f"Order #{order_ref} accepted · Total {format_inr(total)}\n"
            f"Pay within {minutes(settings.PAYMENT_WINDOW_MINUTES)}: {url}")


# ── cancel ──

NO_ACTIVE_ORDER = "No active order to cancel."


def refund_days() -> str:
    """"5–7": how long a refund takes to reach the original payment method (also the refund policy page)."""
    return f"{settings.REFUND_DAYS_MIN}–{settings.REFUND_DAYS_MAX}"


def _refund_lines(amount, refund_id: str | None, order_ref, what: str = "refund") -> str:
    """Two lines when Razorpay has accepted the refund; the delay notice otherwise."""
    if refund_id:
        return f"{format_inr(amount)} {what} started ({refund_days()} working days).\nRef: {refund_id}"
    return f"Refund for #{order_ref} is delayed. We're on it."


def student_cancelled_paid(order_ref, amount, refund_id: str | None) -> str:
    if refund_id:
        return f"Order #{order_ref} cancelled. {_refund_lines(amount, refund_id, order_ref)}"
    return f"Order #{order_ref} cancelled.\n{_refund_lines(amount, refund_id, order_ref)}"


def cancel_too_late(shop_name: str, deadline_time: str) -> str:
    return f"Can't cancel. {shop_name} has started preparing. Pick up by {deadline_time}."


def order_cancelled(order_ref, cancellation_type: str, refund_amount, refund_id: str | None) -> str:
    """Older orders: 90% refund before preparation, eligible items after."""
    what = "refund" if cancellation_type == "pre_prep" else "refund for eligible items"
    if not refund_id:
        return f"Order #{order_ref} cancelled.\n{_refund_lines(refund_amount, None, order_ref)}"
    return f"Order #{order_ref} cancelled.\n{_refund_lines(refund_amount, refund_id, order_ref, what)}"


def order_cancelled_unpaid(order_ref) -> str:
    return f"Order #{order_ref} cancelled. Not charged."


def paid_order_cancelled_by_shop(order_ref, shop_name: str, amount, refund_id: str | None) -> str:
    return f"{shop_name} cancelled order #{order_ref}.\n{_refund_lines(amount, refund_id, order_ref)}"


# ── payment webhook (sent from app/orders/payment_events.py) ──

PICKUP_INSTRUCTIONS_MAX = 60


def _with_pickup(text: str, pickup: str | None) -> str:
    """The shop's pickup instructions as a second line of the same message (no extra message)."""
    pickup = " ".join((pickup or "").split())[:PICKUP_INSTRUCTIONS_MAX]
    return f"{text}\nPickup: {pickup}" if pickup else text


def payment_confirmed(order_ref, ready_time: str, pickup: str | None = None) -> str:
    """Accept-first orders with a pickup slot."""
    return _with_pickup(f"Paid ✓ Order #{order_ref} confirmed for {ready_time}.", pickup)


def payment_confirmed_scheduled(order_ref, slot_start: str, slot_end: str, pickup: str | None = None) -> str:
    return _with_pickup(f"Paid ✓ Order #{order_ref} confirmed for "
                        f"{format_slot_time_ampm(slot_start)}–{format_slot_time_ampm(slot_end)}.", pickup)


def payment_confirmed_instant(order_ref, pickup: str | None = None) -> str:
    return _with_pickup(f"Paid ✓ Order #{order_ref} confirmed. Preparing now.", pickup)


def already_paid(order_ref, ready_time: str | None) -> str:
    return f"Already paid ✓ Order #{order_ref} · {ready_time}" if ready_time else f"Already paid ✓ Order #{order_ref}"


def late_payment_refund(order_ref, amount, refund_id: str | None) -> str:
    return (f"Payment came after time ran out, so order #{order_ref} wasn't placed.\n"
            f"{_refund_lines(amount, refund_id, order_ref)}")


def extra_payment_refund(order_ref, amount, refund_id: str | None, ready_time: str | None = None) -> str:
    return f"{already_paid(order_ref, ready_time)}\n{_refund_lines(amount, refund_id, order_ref, 'extra payment refund')}"


def refund_started(order_ref, amount, refund_id: str) -> str:
    return f"Order #{order_ref}: {_refund_lines(amount, refund_id, order_ref)}"


# ── jobs ──

def payment_window_closed(order_ref, window_minutes: int) -> str:
    return f"Order #{order_ref} dropped: not paid in {minutes(window_minutes)}. Not charged."


def pickup_reminder(order_ref, shop_name: str, ready_time: str) -> str:
    return f"Order #{order_ref} at {shop_name} is due at {ready_time}."


def legacy_pickup_reminder(order_ref, slot_start: str) -> str:
    return f"Order #{order_ref} is due at {format_slot_time_ampm(slot_start)}."


def not_collected(order_ref) -> str:
    return f"Order #{order_ref} wasn't picked up. No refund for no-shows."
