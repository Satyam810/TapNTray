"""
The "How it works" phone, built from the bot's real message functions (app/bot/messages.py), so
the website shows exactly what students see. Names, prices and times are examples.
"""
from datetime import time

from app.bot import messages as m
from app.core.config import settings

SHOP = "Main Canteen"
AREA = "Main Gate"


def steps() -> list[dict]:
    """Three steps; each has a title, a sentence and the chat bubbles for the phone."""
    return [
        {
            "title": "Say hi and pick a shop",
            "text": "Message the Tap N Tray number on WhatsApp. Browse by area or search for a dish.",
            "chat": [
                {"from": "me", "text": "hi"},
                {"from": "bot", "text": m.main_menu(), "buttons": [b["title"] for b in m.main_menu_buttons(True)]},
                {"from": "bot", "text": m.shop_list(AREA),
                 "rows": [f"{SHOP} · Open", "Juice Corner · Open", "Night Mess · Closed"]},
            ],
        },
        {
            "title": "Choose a pickup time",
            "text": "Add items, then take the next free time or pick a later one. Full times show as full.",
            "chat": [
                {"from": "bot", "text": m.pickup_choice(SHOP, [m.cart_line(2, "Masala Dosa", None, 120)], 123, 3),
                 "buttons": [b["title"] for b in m.pickup_buttons(m.time_label(time(13, 15)))]},
            ],
        },
        {
            "title": "Pay, then pick up with a QR code",
            "text": (f"Pay on the Razorpay link within {m.minutes(settings.PAYMENT_WINDOW_MINUTES)}. "
                     "Show the QR code at the counter when it's ready."),
            "chat": [
                {"from": "bot", "text": m.order_accepted_pay(12, time(13, 15), time(13, 30), 123, "rzp.io/i/…")},
                {"from": "bot", "text": m.payment_confirmed(12, m.time_label(time(13, 15)))},
                {"from": "bot", "text": m.order_ready(12, SHOP, m.time_label(time(13, 50)), "tapntray…/receipt")},
            ],
        },
    ]
