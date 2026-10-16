"""Step awaiting_variant_selection: pick a size by button (var_<id>) or by number."""
import copy

from app.bot import messages
from app.bot.catalog import list_item_variants
from app.bot.context import Reply, Turn, text, update_state
from app.bot.handlers.menu import add_item, added_message, prompt_topping_if_pizza, size_choice
from app.bot.parsing import parse_item_selection


async def handle(turn: Turn) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    item_name = cart.get("pending_item_name")
    qty = cart.get("pending_qty", 1)
    variants = await list_item_variants(turn.db, state.selected_category_id, item_name)

    selected_item = None
    if turn.message_text.startswith("var_"):
        var_id = turn.message_text.replace("var_", "")
        selected_item = next((v for v in variants if str(v.id) == var_id), None)
    else:
        selection = parse_item_selection(turn.message_text)
        if selection and 1 <= selection[0] <= len(variants):
            selected_item = variants[selection[0] - 1]

    if not selected_item:
        return size_choice(messages.invalid_variant(item_name), variants, commit=False)

    topping_reply = await prompt_topping_if_pizza(
        turn, cart, selected_item, qty, item_label=messages.item_label(selected_item.name, selected_item.variant)
    )
    if topping_reply:
        return topping_reply

    add_item(cart, selected_item, qty)
    cart.pop("pending_item_name", None)
    cart.pop("pending_qty", None)
    update_state(state, cart_json=cart, current_step="awaiting_menu_selection")
    return text(added_message(selected_item, qty), commit=True)
