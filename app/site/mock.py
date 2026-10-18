"""
The website's example order, built from the bot's real message functions (app/bot/messages.py) and the
real checkout maths (app/services/payment.py), so the site shows exactly what students see. The shop,
dish and price are real (campus menu data); the order number and times are examples.

- conversation(): the whole chat, hi to "ready", one entry per message; `stage` says how far the
  order is (start, cart, time, paid, ready).
- steps(): the three "How it works" steps, each with its slice of the chat.
"""
from datetime import time
from decimal import Decimal

from app.bot import messages as m
from app.core.config import settings
from app.services.payment import calculate_checkout_amount

SHOP = "South City Cafe"
AREA = "CSE Block"
ORDER = 12
ITEMS = [(2, "Masala Dosa", Decimal("70"))]
PICKUP = time(13, 15)
PICKUP_END = time(13, 30)
PICKUP_BY = time(13, 50)
PAY_LINK = "rzp.io/i/…"
QR_LINK = "tapntray…/receipt"


def totals() -> tuple[Decimal, Decimal, Decimal]:
    items = sum(qty * price for qty, _, price in ITEMS)
    total = calculate_checkout_amount(items)
    return items, total, total - items


def conversation() -> list[dict]:
    """Every message of one order, in order. `from` is me (the student) or bot; `at` is the time it was sent."""
    _, total, fee = totals()
    asap = m.time_label(PICKUP)
    lines = [m.cart_line(q, n, None, q * p) for q, n, p in ITEMS]
    first_item = ITEMS[0]
    chat = [
        {"from": "me", "text": "hi", "stage": "start"},
        {"from": "bot", "text": m.main_menu(), "buttons": [b["title"] for b in m.main_menu_buttons(False)],
         "stage": "start"},
        {"from": "me", "text": "Browse", "stage": "start"},
        {"from": "bot", "text": m.shop_list(AREA), "rows": [f"{SHOP} · Open", "Chennai Express · Open",
                                                            "Chaap Express · Closed"], "stage": "start"},
        {"from": "me", "text": SHOP, "stage": "start"},
        {"from": "bot", "text": m.added_to_cart(first_item[0], first_item[1], None, float(first_item[2]), 2),
         "buttons": [b["title"] for b in m.ADDED_BUTTONS], "stage": "cart"},
        {"from": "me", "text": "Checkout", "stage": "cart"},
        {"from": "bot", "text": m.pickup_choice(SHOP, lines, total, fee),
         "buttons": [b["title"] for b in m.pickup_buttons(asap)], "stage": "cart"},
        {"from": "me", "text": m.asap_button(asap)["title"], "stage": "time"},
        {"from": "bot", "text": m.order_accepted_pay(ORDER, PICKUP, PICKUP_END, total, PAY_LINK), "stage": "time"},
        {"from": "bot", "text": m.payment_confirmed(ORDER, asap), "stage": "paid"},
        {"from": "bot", "text": m.order_ready(ORDER, SHOP, m.time_label(PICKUP_BY), QR_LINK), "stage": "ready"},
    ]
    # when each message arrived, as WhatsApp shows it under the bubble
    sent = [time(13, 2)] * 4 + [time(13, 3)] * 6 + [time(13, 4), time(13, 14)]
    for msg, at in zip(chat, sent):
        msg["at"] = m.time_label(at)
    return chat


def steps() -> list[dict]:
    """Three steps that together cover the whole chat, in order; each has a title, a sentence and its messages."""
    chat = conversation()
    return [
        {
            "title": "Say hi, pick a shop",
            "text": "Message the Tap N Tray number on WhatsApp. Browse your block's shops or search for a dish.",
            "chat": chat[0:6],
        },
        {
            "title": "Choose a pickup time",
            "text": "Take the next free time, or a later one before class ends. Full times show as full.",
            "chat": chat[6:9],
        },
        {
            "title": "Pay, then walk up",
            "text": (f"Pay by UPI on the Razorpay link within {m.minutes(settings.PAYMENT_WINDOW_MINUTES)}. "
                     "When it's ready, show the QR at the counter."),
            "chat": chat[9:12],
        },
    ]

