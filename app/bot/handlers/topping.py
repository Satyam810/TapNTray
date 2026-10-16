"""Step awaiting_topping_selection: add the pending pizza, plus a topping if one was picked."""
import copy

from app.bot import messages
from app.bot.cart import PENDING_KEYS, add_to_cart, safe_float_price
from app.bot.catalog import get_shop_topping_items
from app.bot.context import Reply, Turn, list_message, text, update_state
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
        prompt = messages.topping_prompt(messages.item_label(p_name, p_var), toppings)
        return list_message(messages.topping_reprompt(prompt), messages.TOPPING_LIST_BUTTON,
                            messages.topping_rows(toppings), section_title=messages.TOPPING_SECTION)

    add_to_cart(cart, p_item_id, p_name, p_var, p_price, p_qty)

    topping_added_msg = ""
    if selected_topping:
        top_price = safe_float_price(selected_topping.current_price)
        add_to_cart(cart, str(selected_topping.id), selected_topping.name, None, top_price, p_qty)
        topping_added_msg = messages.topping_suffix(p_qty, selected_topping.name, top_price)

    for key in PENDING_KEYS:
        cart.pop(key, None)
    update_state(state, cart_json=cart, current_step="awaiting_menu_selection")
    return text(messages.added_to_cart(p_qty, p_name, p_var, p_price, topping_added_msg), commit=True)
