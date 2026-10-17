"""
Reorder. [Reorder] on the main menu lists the student's last 5 paid orders (step awaiting_reorder).
Picking one rebuilds the cart from its lines at today's prices; items not sold today are left
out and the cart's first line names them ("Samosa not available today"). Then the normal checkout.
"""
import copy
import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.bot import messages
from app.bot.cart import add_to_cart
from app.bot.catalog import list_categories
from app.bot.context import Reply, Turn, list_message, unknown, update_state, with_menu
from app.bot.handlers.shop import category_list, enter_shop, shop_unavailable
from app.bot.history import PAID, order_ref, paid_orders
from app.bot.ordering import pickup_prompt
from app.bot.state import start_welcome
from app.core.phone import phone_variants
from app.menu.stock import is_available
from app.models import Order, OrderItem


def _order_lines(order: Order) -> list[OrderItem]:
    """The order's lines with their item, by item name (the same order every time)."""
    return sorted((line for line in order.order_items if line.menu_item is not None),
                  key=lambda line: (line.menu_item.name, line.menu_item.variant or ""))


def _lines(order: Order) -> list[str]:
    return [f"{line.qty}× {line.menu_item.name}" if line.qty > 1 else line.menu_item.name
            for line in _order_lines(order)]


async def order_list(turn: Turn) -> Reply:
    orders = await paid_orders(turn.db, turn.phone_number)
    if not orders:
        return await start_welcome(turn.db, turn.phone_number)
    rows = [messages.reorder_row(o.id, order_ref(o), o.shop.name, messages.day_label(o.paid_at or o.created_at),
                                 _lines(o), o.checkout_amount or 0) for o in orders]
    update_state(turn.state, current_step="awaiting_reorder")
    return list_message(messages.REORDER_BODY, messages.REORDER_LIST_BUTTON, rows, commit=True,
                        section_title=messages.REORDER_SECTION)


async def _own_paid_order(turn: Turn, order_id: uuid.UUID) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.id == order_id, Order.phone_number.in_(phone_variants(turn.phone_number)), Order.status.in_(PAID))
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item), selectinload(Order.shop))
    )
    return (await turn.db.execute(stmt)).scalar_one_or_none()


async def rebuild(turn: Turn, order: Order) -> Reply:
    db, state, shop = turn.db, turn.state, order.shop
    if (why := await shop_unavailable(db, shop)) is not None:
        return with_menu(why)
    await enter_shop(turn, shop)
    cart = copy.deepcopy(state.cart_json)
    cart["items"] = {}
    sold_categories = {c.id for c in await list_categories(db, shop.id)}
    missing = []
    for line in _order_lines(order):
        item = line.menu_item
        if item.shop_id == shop.id and item.category_id in sold_categories and is_available(item):
            add_to_cart(cart, str(item.id), item.name, item.variant, float(item.current_price), line.qty)
        elif item.name not in missing:
            missing.append(item.name)
    update_state(state, cart_json=cart)

    if not cart["items"]:
        update_state(state, current_step="awaiting_category")
        return category_list(shop.name, await list_categories(db, shop.id),
                             body=messages.reorder_nothing_available(order_ref(order), shop.name), commit=True)
    return await pickup_prompt(turn, note=messages.not_available_today(missing) if missing else None)


async def handle(turn: Turn) -> Reply:
    reply_id = turn.message_text.strip()
    if reply_id.startswith(messages.REORDER_PREFIX):
        try:
            order = await _own_paid_order(turn, uuid.UUID(reply_id[len(messages.REORDER_PREFIX):]))
        except ValueError:
            order = None
        if order is not None:
            return await rebuild(turn, order)
    if turn.clean_text == messages.REORDER_ID:
        return await order_list(turn)
    return unknown()
