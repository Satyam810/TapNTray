"""
Template versions of the order messages that may go out after the 24-hour window has closed
(docs/whatsapp-templates.md has the approved wording; Meta holds the text, we send only the
parameters). Each builder takes the same values as its free-text message in messages.py.
"""
from app.bot.messages import format_inr, refund_days
from app.services.whatsapp import Template


def order_ready(order_ref, shop_name: str, receipt_url: str) -> Template:
    return Template("order_ready", (str(order_ref), shop_name, receipt_url))


def pickup_reminder(order_ref, shop_name: str, ready_time: str) -> Template:
    return Template("pickup_reminder", (str(order_ref), shop_name, ready_time))


def refund(order_ref, amount, refund_id: str | None) -> Template:
    """refund_started once Razorpay accepted the refund, refund_delayed before that."""
    if refund_id:
        return Template("refund_started", (str(order_ref), format_inr(amount), refund_days(), refund_id))
    return Template("refund_delayed", (str(order_ref),))


def order_cancelled_by_shop(order_ref, shop_name: str, amount=None, refund_id: str | None = None,
                            paid: bool = True) -> Template:
    if not paid:
        outcome = "You were not charged."
    elif refund_id:
        outcome = f"{format_inr(amount)} refund started ({refund_days()} working days), Ref {refund_id}."
    else:
        outcome = "Your refund is delayed. We're on it."
    return Template("order_cancelled_by_shop", (str(order_ref), shop_name, outcome))
