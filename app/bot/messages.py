"""
Every text the bot sends to students. Handlers never build user-facing strings themselves.

Wording here is pinned by the replay snapshots in tests/bot/snapshots/; a copy change means
re-recording them (BOT_SNAPSHOT_UPDATE=1 pytest tests/bot) and reviewing the diff.
"""
from datetime import datetime, time, timezone
from typing import List

from app.bot.cart import safe_float_price
from app.bot.slots import format_slot_time_ampm
from app.core.config import settings
from app.models import MenuItem
from app.slots.engine import IST

PAGE_SIZE = settings.MENU_PAGINATION_PAGE_SIZE

# ── welcome ──

NO_ACTIVE_AREAS = "Welcome to Tap N Tray! Currently, there are no active areas on campus."


def welcome(areas) -> str:
    return "Welcome to Tap N Tray!\n\n" + area_list(areas)

# ── errors ──

UNEXPECTED_ERROR = (
    "Sorry, an unexpected error occurred while processing your selection. "
    "Please reply to try again, or reply 'hi' to restart."
)


def numbered(names) -> str:
    return "".join(f"{idx}. {name}\n" for idx, name in enumerate(names, 1))


# ── area / sub-area / shop / category ──

def area_list(areas) -> str:
    return "Select an Area by replying with its number:\n\n" + numbered(a.name for a in areas)


def invalid_area(areas) -> str:
    return "Invalid selection. Please reply with a valid number from the list:\n\n" + numbered(a.name for a in areas)


def area_has_no_sub_areas(area_name: str, areas) -> str:
    return (
        f"No active blocks/sub-areas found in {area_name}. Please select another area:\n\n"
        + numbered(a.name for a in areas)
    )


def sub_area_list(area_name: str, sub_areas) -> str:
    return (
        f"Great! Select a Block/Sub-Area in {area_name} by replying with its number:\n\n"
        + numbered(s.name for s in sub_areas)
    )


def invalid_sub_area(sub_areas) -> str:
    return "Invalid selection. Please reply with a valid number from the list:\n\n" + numbered(s.name for s in sub_areas)


def sub_area_has_no_shops(sub_area_name: str, sub_areas) -> str:
    return f"No active shops found in {sub_area_name}. Select another sub-area:\n\n" + numbered(s.name for s in sub_areas)


def shop_label(shop) -> str:
    return f"{shop.name} (closed)" if not shop.is_accepting_orders else shop.name


def shop_list(sub_area_name: str, shops) -> str:
    return f"Select a shop in {sub_area_name}:\n\n" + numbered(shop_label(s) for s in shops)


def invalid_shop(shops) -> str:
    return "Invalid shop selection. Please reply with a valid number from the list:\n\n" + numbered(
        shop_label(s) for s in shops)


def shop_closed(shop_name: str, shops) -> str:
    return (f"{shop_name} isn't taking online orders right now. Please choose another shop:\n\n"
            + numbered(shop_label(s) for s in shops))


def shop_no_times_left(shop_name: str, shops) -> str:
    return (f"Sorry, {shop_name} has no pickup times left today. Please choose another shop:\n\n"
            + numbered(shop_label(s) for s in shops))


def booking_not_open(opens_at: str) -> str:
    return f"Online ordering for today opens at {opens_at}. Please message us again then."


def shop_has_no_categories(shop_name: str) -> str:
    return f"No menu categories found for {shop_name}."


def category_list(shop_name: str, categories) -> str:
    return f"Welcome to {shop_name}! Select a Category:\n\n" + numbered(c.name for c in categories)


def invalid_category(categories) -> str:
    return "Invalid category selection. Please reply with a valid number:\n\n" + numbered(c.name for c in categories)


def category_has_no_items(category_name: str, categories) -> str:
    return f"No active items in {category_name}. Select another category:\n\n" + numbered(c.name for c in categories)


# ── menu ──

def menu_page(grouped_items: List[dict], cat_name: str, page: int, total_pages: int) -> str:
    start_idx = (page - 1) * PAGE_SIZE
    end_idx = min(start_idx + PAGE_SIZE, len(grouped_items))
    page_items = grouped_items[start_idx:end_idx]

    header = f"Menu for {cat_name} (Page {page} of {total_pages}):\n"
    header += "Reply item # and optional quantity (e.g. '1' or '1 x2'), "
    if total_pages > 1:
        header += "'next' / 'n' for next page, "
    header += "or 'done' to confirm order:\n\n"

    lines = []
    for idx, entry in enumerate(page_items, start_idx + 1):
        variants = entry.get("variants", [])
        if not variants:
            continue
        if len(variants) == 1:
            var_label = f" ({variants[0].variant})" if variants[0].variant else ""
            p_val = safe_float_price(variants[0].current_price)
            lines.append(f"{idx}. {entry['name']}{var_label} - Rs. {p_val:.2f}")
        else:
            prices = [safe_float_price(v.current_price) for v in variants]
            min_price = min(prices)
            max_price = max(prices)
            if min_price == max_price:
                price_str = f"Rs. {min_price:.2f}"
            else:
                price_str = f"Rs. {min_price:.2f} - Rs. {max_price:.2f}"
            lines.append(f"{idx}. {entry['name']} [{len(variants)} sizes] - {price_str}")

    footer = ""
    if total_pages > 1:
        footer += f"\n\n--- Page {page}/{total_pages} ---"
        if page < total_pages:
            footer += " (Reply 'next' or 'n' for more)"
        if page > 1:
            footer += " (Reply 'prev' or 'p' for previous)"

    return header + "\n".join(lines) + footer


def invalid_menu_selection(page_text: str) -> str:
    return "Invalid selection.\n\n" + page_text


def added_to_cart(qty: int, name: str, variant: str | None, price: float, topping_suffix: str = "") -> str:
    var_str = f" ({variant})" if variant else ""
    return (
        f"Added {qty} x {name}{var_str} at Rs. {price:.2f}{topping_suffix} to your cart.\n"
        "Reply with another item number, 'next' for more items, or 'done' to confirm your order."
    )


def topping_suffix(qty: int, topping_name: str, topping_price: float) -> str:
    return f" and {qty} x {topping_name} at Rs. {topping_price:.2f}"


# ── variants ──

def variant_prompt(item_name: str) -> str:
    return f"Please select a variant/size for {item_name}:"


def invalid_variant(item_name: str) -> str:
    return f"Invalid choice. Please select a variant for {item_name}:"


def variant_buttons(variants: List[MenuItem]) -> List[dict]:
    """Up to 3 sizes: reply buttons (titles at most 20 characters)."""
    return [
        {"id": f"var_{v.id}", "title": f"{(v.variant or 'Regular')[:15]} - Rs.{safe_float_price(v.current_price):.0f}"[:20]}
        for v in variants[:3]
    ]


VARIANT_LIST_BUTTON = "See sizes"
VARIANT_SECTION = "Sizes"


def variant_rows(variants: List[MenuItem]) -> List[dict]:
    """More than 3 sizes: a list (at most 10 rows), so every size can be tapped."""
    return [
        {"id": f"var_{v.id}", "title": (v.variant or "Regular")[:24],
         "description": f"Rs. {safe_float_price(v.current_price):.2f}"}
        for v in variants[:10]
    ]


def item_label(name: str, variant: str | None) -> str:
    return f"{name} ({variant})" if variant else name


# ── toppings ──

TOPPING_LIST_BUTTON = "Select Topping"
TOPPING_SECTION = "Toppings"


def topping_reprompt(prompt: str) -> str:
    return "Please pick a topping from the list, or None / Skip.\n\n" + prompt


def topping_prompt(item_label: str, toppings: List[MenuItem]) -> str:
    topping_list_str = "\n".join(
        [f"{i}. {t.name} - Rs. {safe_float_price(t.current_price):.2f}" for i, t in enumerate(toppings, 1)]
    )
    return (
        f"Would you like to add a topping to your {item_label}? (Optional)\n\n"
        f"{topping_list_str}\n\n{len(toppings)+1}. None / Skip"
    )


def topping_rows(toppings: List[MenuItem]) -> List[dict]:
    """WhatsApp lists allow 10 rows: up to 9 toppings plus the skip row."""
    rows = [
        {"id": f"top_{t.id}", "title": f"{t.name[:18]}", "description": f"Rs. {safe_float_price(t.current_price):.2f}"}
        for t in toppings[:9]
    ]
    rows.append({"id": "top_skip", "title": "None / Skip", "description": "No extra topping"})
    return rows


# ── checkout: pickup time, then accept, then pay ──

EMPTY_CART = "Your cart is empty! Select at least one item first."
ASAP_ID = "when_asap"
CHOOSE_ID = "when_choose"
OTHER_SHOPS_ID = "other_shops"
PICKUP_BUTTONS = [{"id": ASAP_ID, "title": "⚡ ASAP"}, {"id": CHOOSE_ID, "title": "⏰ Choose a time"}]
SEE_ALL_TIMES_BUTTON = {"id": CHOOSE_ID, "title": "See all times"}
OTHER_SHOPS_BUTTON = {"id": OTHER_SHOPS_ID, "title": "Other shops"}
SLOT_LIST_BUTTON = "See times"
SLOT_SECTION = "Pickup times"


def time_label(t: time) -> str:
    """09:05 -> 9:05 AM"""
    return format_slot_time_ampm(t.strftime("%H:%M"))


def hhmm(t: time) -> str:
    return t.strftime("%H%M")


def slot_range(start: time, end: time) -> str:
    return f"{time_label(start)}–{time_label(end)}"


def cart_line(qty: int, name: str, variant: str | None, line_total) -> str:
    return f"{qty} x {item_label(name, variant)} - Rs. {line_total:.2f}"


def pickup_choice(shop_name: str, lines: list[str], item_total, asap_time: str, needs_approval: bool) -> str:
    asap = f"⚡ ASAP: ready by {asap_time}" + (", if the shop approves" if needs_approval else "")
    return (f"Your order from {shop_name}:\n" + "\n".join(lines) + f"\nItems total: Rs. {item_total:.2f}\n\n"
            f"{asap}\n⏰ Or choose a later pickup time.")


PICKUP_CHOICE_INVALID = "Please tap ⚡ ASAP or ⏰ Choose a time, or type a pickup time like 1:15 pm."
SLOT_CHOICE_INVALID = "Please tap a time from the list, or type one like 1:15 pm."


def slot_list_body(shop_name: str, full_times: list[str], auto_accept: bool) -> str:
    lines = [f"Pickup times at {shop_name} today:", "🟢 Available · 🟡 Few left · 🔴 Full (can't be picked)"]
    if full_times:
        shown = full_times[:6] + (["and more"] if len(full_times) > 6 else [])
        lines.append("🔴 Full now: " + ", ".join(shown))
    if not auto_accept:
        lines.append(f"{shop_name} is approving every order by hand right now, so it can take up to "
                     f"{settings.VENDOR_ACCEPT_TIMEOUT_MINUTES} minutes to confirm.")
    lines.append("Or type a time, like 1:15 pm.")
    return "\n".join(lines)


def slot_row(start: time, end: time, remaining: int, few_left: bool) -> dict:
    return {"id": f"slot_{hhmm(start)}", "title": slot_range(start, end),
            "description": f"🟡 Only {remaining} left" if few_left else "🟢 Available"}


def earlier_times_row(before: time) -> dict:
    return {"id": f"slots_before_{hhmm(before)}", "title": "Earlier times", "description": f"Before {time_label(before)}"}


def more_times_row(after: time) -> dict:
    return {"id": f"slots_after_{hhmm(after)}", "title": "More times", "description": f"After {time_label(after)}"}


def all_times_full(shop_name: str) -> str:
    return (f"All pickup times at {shop_name} today are full for this order. "
            "Tap ⚡ ASAP and we'll ask the shop to fit you in.")


def typed_time_unavailable(typed: str, alternatives: list[str]) -> str:
    if len(alternatives) == 1:
        return f"{typed} isn't available. The closest free time is {alternatives[0]}."
    return f"{typed} isn't available. The closest free times are {alternatives[0]} and {alternatives[1]}."


def no_free_times_today(shop_name: str) -> str:
    return f"There are no free pickup times left today at {shop_name}. Reply 'hi' to choose another shop."


def book_button(start: time) -> dict:
    return {"id": f"slot_{hhmm(start)}", "title": f"Book {time_label(start)}"}


def order_accepted_pay(order_ref, start: time, end: time, total, url: str) -> str:
    return (f"Order #{order_ref} accepted · Pickup {slot_range(start, end)} · "
            f"Pay ₹{total:.2f} within {settings.PAYMENT_WINDOW_MINUTES} minutes: {url}")


def request_sent_full() -> str:
    return ("This slot's limit is full. We've sent your order to the shop for approval "
            f"— please wait up to {settings.VENDOR_ACCEPT_TIMEOUT_MINUTES} minutes.")


def request_sent_by_hand(shop_name: str) -> str:
    return (f"{shop_name} is approving orders by hand right now. We've sent your order for approval "
            f"— please wait up to {settings.VENDOR_ACCEPT_TIMEOUT_MINUTES} minutes.")


def waiting_for_shop(order_ref, shop_name: str) -> str:
    return (f"Your order #{order_ref} is waiting for {shop_name} to accept it. You'll hear back within "
            f"{settings.VENDOR_ACCEPT_TIMEOUT_MINUTES} minutes. Reply 'cancel' to withdraw it.")


REQUEST_DECLINED = "The shop couldn't take this order. Nothing was charged."


def request_declined(shop_name: str, free_times: list[str], can_book_here: bool) -> str:
    second = f"Free times now: {', '.join(free_times)}." if free_times else f"No free times at {shop_name} right now."
    text = f"{REQUEST_DECLINED}\n{second}"
    return text if can_book_here else f"{text} Reply 'hi' to order again."


PAYMENT_LINK_FAILED = ("We couldn't create the payment link, so the order was not placed and nothing was charged. "
                       "Your cart is still here: reply 'done' to try again.")
TIME_NO_LONGER_BOOKABLE = "That pickup time can't be booked any more. Please pick another one."
CART_ITEMS_GONE = "Some items in your cart are no longer available. Reply 'hi' to start a new order."


def shop_closed_now(shop_name: str) -> str:
    return f"{shop_name} isn't taking online orders right now. Reply 'hi' to choose another shop."


def order_ready(order_ref, deadline_time: str, receipt_url: str) -> str:
    return f"Your order #{order_ref} is ready! Please pick up by {deadline_time}.\nShow this QR code at the counter:\n{receipt_url}"


# ── cancel ──

NO_ACTIVE_ORDER = "You do not have any active orders to cancel. Reply 'hi' to start a new order."


def student_cancelled_paid(order_ref, amount, refund_id: str | None) -> str:
    refund = _refund_started_line(amount, refund_id) if refund_id else _refund_pending_line(amount)
    return f"Order #{order_ref} is cancelled. {refund}"


def cancel_too_late(order_ref, shop_name: str, cancel_by: str, deadline_time: str) -> str:
    return (f"Sorry, order #{order_ref} can't be cancelled now because {shop_name} has started preparing it. "
            f"Cancellations closed at {cancel_by}. Please pick it up by {deadline_time}.")


def order_cancelled(ref_str, cancellation_type: str, refund_amount, refund_id: str) -> str:
    if cancellation_type == "pre_prep":
        return (
            f"Order #{ref_str} has been successfully cancelled.\n\n"
            f"Automatic 90% Refund: Rs. {refund_amount:.2f}\n"
            f"Razorpay Refund ID: {refund_id}\n\n"
            f"Reply 'hi' if you wish to place a new order."
        )
    return (
        f"Order #{ref_str} has been cancelled post-preparation.\n\n"
        f"Automatic Refund (Eligible items): Rs. {refund_amount:.2f}\n"
        f"Razorpay Refund ID: {refund_id}\n\n"
        f"Reply 'hi' if you wish to place a new order."
    )


# ── payment webhook (sent from app/api/razorpay_webhook.py) ──

def payment_confirmed_scheduled(order_ref, slot_start: str, slot_end: str) -> str:
    slot_fmt = f"{format_slot_time_ampm(slot_start)} - {format_slot_time_ampm(slot_end)}"
    return f"Your payment has been successfully verified! Your scheduled order #{order_ref} for {slot_fmt} is confirmed."


def payment_confirmed_instant(order_ref) -> str:
    return f"Your payment has been successfully verified! Your order #{order_ref} is now confirmed and being prepared."


def payment_confirmed(order_ref, ready_time: str) -> str:
    """Accept-first orders with a pickup slot."""
    return f"Payment received. Order #{order_ref} is confirmed for {ready_time}. We'll message you when it's ready."


# ── refunds: "started" only once Razorpay has accepted the refund ──

def _refund_started_line(amount, refund_id: str) -> str:
    return (f"A full refund of Rs. {amount:.2f} has been started (refund ID {refund_id}). "
            "It usually reaches your account in 5-7 working days.")


def _refund_pending_line(amount) -> str:
    return f"A full refund of Rs. {amount:.2f} is being processed, and we'll message you as soon as it has started."


def late_payment_refund(order_ref, amount, refund_id: str | None) -> str:
    refund = _refund_started_line(amount, refund_id) if refund_id else _refund_pending_line(amount)
    return (f"Your payment for order #{order_ref} arrived after the payment time ran out, so the order was not "
            f"placed. {refund} Reply 'hi' to order again.")


def extra_payment_refund(order_ref, amount, refund_id: str | None) -> str:
    if refund_id:
        refund = (f"A refund of that extra Rs. {amount:.2f} has been started (refund ID {refund_id}). "
                  "It usually reaches your account in 5-7 working days.")
    else:
        refund = (f"A refund of that extra Rs. {amount:.2f} is being processed, and we'll message you as soon as "
                  "it has started.")
    return f"We received a second payment for order #{order_ref}. {refund}"


def refund_started(order_ref, amount, refund_id: str) -> str:
    return (f"The refund of Rs. {amount:.2f} for order #{order_ref} has now started (refund ID {refund_id}). "
            "It usually reaches your account in 5-7 working days.")


# ── accept-first order notices ──

def clock(dt_utc: datetime) -> str:
    """A UTC instant as an IST wall-clock time, e.g. 12:30 PM (naive values from SQLite are UTC)."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return format_slot_time_ampm(dt_utc.astimezone(IST).strftime("%H:%M"))


def order_cancelled_unpaid(order_ref) -> str:
    return f"Order #{order_ref} is cancelled. Nothing was charged."


def paid_order_cancelled_by_shop(order_ref, shop_name: str, amount, refund_id: str | None) -> str:
    refund = _refund_started_line(amount, refund_id) if refund_id else _refund_pending_line(amount)
    return f"Sorry, {shop_name} had to cancel order #{order_ref}. {refund}"


def payment_window_closed(order_ref, ready_time: str, minutes: int) -> str:
    return (f"You didn't pay for order #{order_ref} within {minutes} minutes, so it was not confirmed and the "
            f"{ready_time} pickup time was released. Nothing was charged. Reply 'hi' to order again.")


def pickup_reminder(order_ref, shop_name: str, ready_time: str, deadline_time: str) -> str:
    return f"Reminder: order #{order_ref} from {shop_name} will be ready at {ready_time}. Please pick up by {deadline_time}."


def not_collected(order_ref, deadline_time: str) -> str:
    return (f"Order #{order_ref} was not picked up by {deadline_time}, so it has been marked as not collected. "
            "Orders that are not collected are not refunded.")
