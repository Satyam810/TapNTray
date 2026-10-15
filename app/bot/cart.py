"""The cart lives in ConversationState.cart_json; these helpers read and update it."""
from typing import Any


def safe_float_price(val: Any) -> float:
    if val is None:
        return 0.0
    try:
        return float(val)
    except Exception:
        return 0.0


def add_to_cart(cart: dict, item_id: str, name: str, variant_name: str | None, price: float, qty: int) -> None:
    """Adds qty of one menu item; a line that is already in the cart only has its qty raised."""
    if item_id in cart["items"]:
        cart["items"][item_id]["qty"] += qty
    else:
        cart["items"][item_id] = {
            "menu_item_id": item_id,
            "name": name,
            "variant_name": variant_name,
            "price": price,
            "qty": qty,
        }


PENDING_KEYS = ("pending_item_id", "pending_item_name", "pending_variant_name", "pending_price", "pending_qty")
