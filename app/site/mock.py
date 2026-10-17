"""
The website's example order, built from the bot's real message functions (app/bot/messages.py) and the
real checkout maths (app/services/payment.py), so the site shows exactly what students see. Names,
prices and times are examples.

- conversation(): the hero chat, hi to "ready", one entry per message; `stage` tells the receipt
  next to the phone what to print (cart, time, paid, ready).
- steps(): the three "How it works" steps, each with its slice of the chat.
- receipt(): the token slip the hero prints.
"""
from datetime import time
from decimal import Decimal

from app.bot import messages as m
from app.core.config import settings
from app.services.payment import calculate_checkout_amount

SHOP = "Main Canteen"
AREA = "CSE Block"
ORDER = 12
ITEMS = [(2, "Masala Dosa", Decimal("60")), (1, "Chai", Decimal("15"))]
PICKUP = time(13, 15)
PICKUP_END = time(13, 30)
PICKUP_BY = time(13, 50)
PAY_LINK = "rzp.io/i/…"
QR_LINK = "tapntray…/receipt"


def totals() -> tuple[Decimal, Decimal, Decimal]:
    items = sum(qty * price for qty, _, price in ITEMS)
    total = calculate_checkout_amount(items)
    return items, total, total - items


def receipt() -> dict:
    items, total, fee = totals()
    return {
        "order": ORDER, "shop": SHOP,
        "lines": [{"qty": q, "name": n, "amount": m.format_inr(q * p)} for q, n, p in ITEMS],
        "fee": m.format_inr(fee), "total": m.format_inr(total),
        "pickup": m.slot_range(PICKUP, PICKUP_END), "pickup_by": m.time_label(PICKUP_BY),
    }


def conversation() -> list[dict]:
    """Every message of one order, in order. `from` is me (the student) or bot."""
    _, total, fee = totals()
    asap = m.time_label(PICKUP)
    lines = [m.cart_line(q, n, None, q * p) for q, n, p in ITEMS]
    first_item = ITEMS[0]
    return [
        {"from": "me", "text": "hi", "stage": "start"},
        {"from": "bot", "text": m.main_menu(), "buttons": [b["title"] for b in m.main_menu_buttons(False)],
         "stage": "start"},
        {"from": "me", "text": "Browse", "stage": "start"},
        {"from": "bot", "text": m.shop_list(AREA), "rows": [f"{SHOP} · Open", "Juice Corner · Open",
                                                            "Night Mess · Closed"], "stage": "start"},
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


def steps() -> list[dict]:
    """Three steps; each has a title, a sentence, the receipt stage and its part of the chat."""
    chat = conversation()
    return [
        {
            "title": "Say hi and pick a shop",
            "text": "Message the Tap N Tray number on WhatsApp. Browse your block's shops or search for a dish.",
            "stage": "start",
            "chat": chat[0:4],
        },
        {
            "title": "Choose a pickup time",
            "text": "Take the next free time, or pick a later one before class ends. Full times show as full.",
            "stage": "time",
            "chat": chat[7:9],
        },
        {
            "title": "Pay, then show the QR",
            "text": (f"Pay on the Razorpay link within {m.minutes(settings.PAYMENT_WINDOW_MINUTES)}. "
                     "When the shop marks it ready, show the QR at the counter."),
            "stage": "ready",
            "chat": chat[9:12],
        },
    ]
