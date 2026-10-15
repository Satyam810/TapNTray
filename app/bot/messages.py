"""
Every text the bot sends to students. Handlers never build user-facing strings themselves.

Wording here is pinned by the replay snapshots in tests/bot/snapshots/; a copy change means
re-recording them (BOT_SNAPSHOT_UPDATE=1 pytest tests/bot) and reviewing the diff.
"""
from datetime import datetime, timezone
from typing import List

from app.bot.cart import safe_float_price
from app.bot.slots import format_slot_time_ampm
from app.core.config import settings
from app.models import MenuItem
from app.slots.engine import IST

PAGE_SIZE = settings.MENU_PAGINATION_PAGE_SIZE

# ── welcome and mode ──

NO_ACTIVE_AREAS = "Welcome to Tap N Tray! Currently, there are no active areas on campus."
WELCOME = (
    "Welcome to Tap N Tray!\n\nHow would you like to order today?\n\n"
    "1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"
)
INVALID_MODE = "Invalid choice. Please reply:\n1. Order Now (Instant)\n2. Schedule for Later (Select Slot)"

# ── errors ──

UNEXPECTED_ERROR = (
    "Sorry, an unexpected error occurred while processing your selection. "
    "Please reply to try again, or reply 'hi' to restart."
)


def numbered(names) -> str:
    return "".join(f"{idx}. {name}\n" for idx, name in enumerate(names, 1))


# ── area / sub-area / shop / category ──

def area_list(areas, scheduled: bool) -> str:
    mode_hdr = "Schedule Order - " if scheduled else ""
    return f"{mode_hdr}Select an Area by replying with its number:\n\n" + numbered(a.name for a in areas)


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


def shop_list(sub_area_name: str, shops) -> str:
    return f"Select a shop in {sub_area_name}:\n\n" + numbered(s.name for s in shops)


def invalid_shop(shops) -> str:
    return "Invalid shop selection. Please reply with a valid number from the list:\n\n" + numbered(s.name for s in shops)


def shop_paused(shop_name: str, shops) -> str:
    return (
        f"Sorry, {shop_name} is currently paused and not accepting new orders. Please select another shop:\n\n"
        + numbered(s.name for s in shops)
    )


def shop_has_no_slots(shop_name: str, shops) -> str:
    return (
        f"Sorry, {shop_name} has no open pickup slots available for scheduled orders today or tomorrow. "
        "Please select another shop:\n\n" + numbered(s.name for s in shops)
    )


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
    """WhatsApp allows 3 reply buttons; titles are capped at 20 characters."""
    return [
        {"id": f"var_{v.id}", "title": f"{(v.variant or 'Regular')[:15]} - Rs.{safe_float_price(v.current_price):.0f}"[:20]}
        for v in variants[:3]
    ]


# ── toppings ──

TOPPING_LIST_BUTTON = "Select Topping"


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


# ── checkout ──

EMPTY_CART = "Your cart is empty! Select at least one item first."
SLOTS_FULL = (
    "Sorry, all pickup slots are currently at full capacity for your selected items! "
    "You can reply 'hi' to start over or select another shop."
)
INSTANT_ORDER_PLACED = (
    "We have notified the vendor with your exact items and variants. "
    "You will receive a notification once the shop accepts your order."
)


def _slot_label(s_item: dict) -> str:
    return f"{format_slot_time_ampm(s_item['slot_start'])} - {format_slot_time_ampm(s_item['slot_end'])}"


def slot_list(all_slots: List[dict]) -> str:
    reply = "Available pickup slots:\n\n"
    current_label = None
    for idx, s_item in enumerate(all_slots, 1):
        if s_item["date_label"] != current_label:
            current_label = s_item["date_label"]
            d_fmt = datetime.strptime(s_item["date_str"], "%Y-%m-%d").strftime("%d %b")
            reply += f"--- {current_label} ({d_fmt}) ---\n"
        reply += f"{idx}. {_slot_label(s_item)}\n"
    reply += "\nReply with slot # (e.g. '1'), or reply with a specific time (e.g. '1:15' or '13:15')."
    return reply


def invalid_slot(all_slots: List[dict]) -> str:
    reply = "Invalid slot choice. Please reply with a valid slot number or a time like '1:15' or '13:15':\n\n"
    current_label = None
    for idx, s_item in enumerate(all_slots, 1):
        if s_item["date_label"] != current_label:
            current_label = s_item["date_label"]
            reply += f"--- {current_label} ---\n"
        reply += f"{idx}. {_slot_label(s_item)}\n"
    return reply


PAYMENT_SETUP_FAILED = "Your slot is saved but payment setup failed. Please reply 'hi' to try again."


def scheduled_payment_link(slot_start: str, slot_end: str, checkout_amount, short_url: str) -> str:
    slot_fmt = f"{format_slot_time_ampm(slot_start)} - {format_slot_time_ampm(slot_end)}"
    return (
        f"Slot: {slot_fmt}\n"
        f"Total: Rs. {checkout_amount:.2f}\n"
        f"Pay to confirm: {short_url} (expires in {settings.PAYMENT_WINDOW_MINUTES} mins)"
    )


# ── cancel ──

NO_ACTIVE_ORDER = "You do not have any active orders to cancel. Reply 'hi' to start a new order."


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


# ── accept-first order notices (simple wording; final copy in Task 9) ──

def clock(dt_utc: datetime) -> str:
    """A UTC instant as an IST wall-clock time, e.g. 12:30 PM (naive values from SQLite are UTC)."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return format_slot_time_ampm(dt_utc.astimezone(IST).strftime("%H:%M"))


def request_declined(shop_name: str, ready_time: str, free_times: list[str], timed_out: bool, minutes: int) -> str:
    if timed_out:
        first = (f"{shop_name} didn't reply in {minutes} minutes, so your order for {ready_time} was not placed. "
                 "Nothing was charged.")
    else:
        first = f"Sorry, {shop_name} couldn't accept your order for {ready_time}. Nothing was charged."
    if free_times:
        return f"{first}\nFree times now: {', '.join(free_times)}. Reply 'hi' to order again."
    return f"{first}\nNo free times at {shop_name} right now. Reply 'hi' to choose another shop."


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
