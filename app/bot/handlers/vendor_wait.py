"""Step awaiting_vendor_decision: the order is with the shop as a request; anything the student sends gets a status."""
import uuid

from app.bot import messages
from app.bot.context import Reply, Turn, text
from app.bot.state import start_welcome
from app.models import Order, OrderStatus, Shop


async def handle(turn: Turn) -> Reply:
    order_id = (turn.state.cart_json or {}).get("pending_order_id")
    order = await turn.db.get(Order, uuid.UUID(order_id)) if order_id else None
    if order is None or order.status != OrderStatus.pending_vendor:
        return await start_welcome(turn.db, turn.phone_number)
    shop = await turn.db.get(Shop, order.shop_id)
    return text(messages.waiting_for_shop(order.order_number, shop.name))
