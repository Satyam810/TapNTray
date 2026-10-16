"""
Edit cart. Step awaiting_cart_edit: the cart's lines as a list (plus Checkout / Add items); tapping
a line goes to step awaiting_cart_line: [−1] [+1] [Remove] for that line, then back to the list.
Prices are today's menu prices; a line whose item is no longer sold says so and can be removed.
"""
import copy

from app.bot import messages
from app.bot.cart import cart_menu_items, cart_totals
from app.bot.catalog import list_categories
from app.bot.context import Reply, Turn, buttons, list_message, unknown, update_state
from app.bot.handlers import checkout
from app.bot.handlers.shop import category_list
from app.menu.stock import is_available
from app.models import Shop


def _label(entry: dict) -> str:
    return messages.item_label(entry.get("name") or "Item", entry.get("variant_name"))


async def back_to_categories(turn: Turn, body: str | None = None) -> Reply:
    state = turn.state
    shop = await turn.db.get(Shop, state.selected_shop_id)
    update_state(state, current_step="awaiting_category")
    return category_list(shop.name, await list_categories(turn.db, shop.id), body=body, commit=True)


async def cart_edit_list(turn: Turn, note: str | None = None) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    cart.pop("edit_line", None)
    lines = cart.get("items") or {}
    if not lines:
        shop = await turn.db.get(Shop, state.selected_shop_id)
        update_state(state, cart_json=cart)
        return await back_to_categories(turn, messages.cart_now_empty(shop.name))

    items = await cart_menu_items(turn.db, cart)
    rows = []
    for key, entry in list(lines.items())[:messages.CART_LINES_SHOWN]:
        item = items.get(key)
        sold_out = item is None or not is_available(item)
        line_total = item.current_price * int(entry["qty"]) if item is not None else 0
        rows.append(messages.cart_line_row(key, _label(entry), int(entry["qty"]), line_total, sold_out))
    count, total = await cart_totals(turn.db, cart)
    update_state(state, cart_json=cart, current_step="awaiting_cart_edit")
    return list_message(messages.cart_edit_body(count, total, note), messages.CART_LIST_BUTTON,
                        rows + messages.CART_ROWS_END, commit=True, section_title=messages.CART_SECTION)


async def _line_prompt(turn: Turn, key: str) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    entry = cart["items"][key]
    item = (await cart_menu_items(turn.db, {"items": {key: entry}})).get(key)
    price = item.current_price if item is not None else entry.get("price", 0)
    cart["edit_line"] = key
    update_state(state, cart_json=cart, current_step="awaiting_cart_line")
    body = messages.cart_line_prompt(int(entry["qty"]), _label(entry), price * int(entry["qty"]))
    return buttons(body, messages.QTY_BUTTONS, commit=True)


def _tapped_line(turn: Turn) -> str | None:
    reply_id = turn.message_text.strip()
    if not reply_id.startswith(messages.LINE_PREFIX):
        return None
    key = reply_id[len(messages.LINE_PREFIX):]
    return key if key in ((turn.state.cart_json or {}).get("items") or {}) else None


async def handle(turn: Turn) -> Reply:
    if (key := _tapped_line(turn)) is not None:
        return await _line_prompt(turn, key)
    if turn.clean_text == messages.CHECKOUT_ID:
        return await checkout.handle_done(turn, copy.deepcopy(turn.state.cart_json or {}))
    if turn.clean_text == messages.ADD_MORE_ID:
        return await back_to_categories(turn)
    if turn.clean_text == messages.EDIT_CART_ID:
        return await cart_edit_list(turn)
    return unknown()


async def handle_line(turn: Turn) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    key = cart.get("edit_line")
    reply_id = turn.message_text.strip()
    if key not in (cart.get("items") or {}) or reply_id not in (
            messages.QTY_DEC_ID, messages.QTY_INC_ID, messages.QTY_REMOVE_ID):
        return await handle(turn)   # a tap on the cart list sent earlier still works

    entry = cart["items"][key]
    label = _label(entry)
    qty = int(entry["qty"]) + (1 if reply_id == messages.QTY_INC_ID else -1)
    if reply_id == messages.QTY_REMOVE_ID or qty <= 0:
        del cart["items"][key]
        note = messages.line_removed(label)
    else:
        entry["qty"] = qty
        note = messages.line_changed(label, qty)
    update_state(state, cart_json=cart)
    return await cart_edit_list(turn, note)
