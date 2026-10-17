"""The cart lives in ConversationState.cart_json; these helpers read and update it."""
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.menu.stock import is_available
from app.models import MenuItem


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


async def cart_menu_items(db, cart: dict) -> dict:
    """The cart's menu items as they are in the menu now, by cart key (a line whose item is gone has none)."""
    keys = [k for k, entry in (cart.get("items") or {}).items() if isinstance(entry, dict)]
    if not keys:
        return {}
    rows = (await db.execute(select(MenuItem).where(MenuItem.id.in_([uuid.UUID(k) for k in keys])))).scalars()
    by_id = {str(item.id): item for item in rows}
    return {k: by_id[k] for k in keys if k in by_id}


async def cart_totals(db, cart: dict) -> tuple[int, Any]:
    """Items and total at today's menu prices, counting only what can still be ordered."""
    items = await cart_menu_items(db, cart)
    count, total = 0, Decimal("0.00")
    for key, entry in (cart.get("items") or {}).items():
        item = items.get(key)
        if item is not None and is_available(item):
            count += int(entry["qty"])
            total += item.current_price * int(entry["qty"])
    return count, total
