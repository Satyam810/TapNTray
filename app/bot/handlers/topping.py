"""Step awaiting_topping_selection: add the pending pizza, plus a topping if one was picked."""
import copy

from app.bot import messages
from app.bot.cart import PENDING_KEYS, add_to_cart, safe_float_price
from app.bot.catalog import get_shop_topping_items
from app.bot.context import Reply, Turn, buttons, unknown, update_state
from app.bot.parsing import parse_item_selection

SKIP_ID = "top_skip"
UNRECOGNISED = object()


def pick_topping(message_text: str, toppings: list):
    """A topping by list tap (top_<id>) or number; None for skip; UNRECOGNISED for anything else."""
    if message_text == SKIP_ID:
        return None
    if message_text.startswith("top_"):
        top_id = message_text.replace("top_", "")
        return next((t for t in toppings if str(t.id) == top_id), UNRECOGNISED)
    selection = parse_item_selection(message_text)
    if selection and 1 <= selection[0] <= len(toppings):
        return toppings[selection[0] - 1]
    if selection and selection[0] == len(toppings) + 1:
        return None
    return UNRECOGNISED


async def handle(turn: Turn) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    p_item_id = cart.get("pending_item_id")
    p_name = cart.get("pending_item_name")
    p_var = cart.get("pending_variant_name")
    p_price = cart.get("pending_price")
    p_qty = cart.get("pending_qty", 1)

    toppings = await get_shop_topping_items(state.selected_shop_id, turn.db)
    selected_topping = pick_topping(turn.message_text, toppings)
    if selected_topping is UNRECOGNISED:
        return unknown()

    add_to_cart(cart, p_item_id, p_name, p_var, p_price, p_qty)

    topping = None
    if selected_topping:
        top_price = safe_float_price(selected_topping.current_price)
        add_to_cart(cart, str(selected_topping.id), selected_topping.name, None, top_price, p_qty)
        topping = (selected_topping.name, top_price)

    for key in PENDING_KEYS:
        cart.pop(key, None)
    update_state(state, cart_json=cart, current_step="awaiting_menu_selection")
    body = messages.added_to_cart(p_qty, p_name, p_var, p_price, messages.cart_count(cart), topping)
    return buttons(body, messages.ADDED_BUTTONS, commit=True)
