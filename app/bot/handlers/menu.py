"""Step awaiting_menu_selection: paging, picking an item (with qty), and 'done' (see checkout)."""
import copy

from app.bot import messages
from app.bot.cart import add_to_cart, cart_totals, safe_float_price
from app.bot.catalog import (
    get_grouped_distinct_items,
    get_shop_topping_items,
    is_pizza_category,
    list_menu_items,
    unique_variants,
)
from app.bot.context import Reply, Turn, buttons, list_message, unknown, update_state
from app.bot.handlers import cart_edit, checkout, search
from app.bot.parsing import parse_item_selection
from app.models import Category, MenuItem

PAGE_SIZE = messages.PAGE_SIZE
NEXT_PAGE = (messages.NEXT_ID, "n")
PREV_PAGE = (messages.PREV_ID, "p")


def total_pages_for(grouped_items: list) -> int:
    return max(1, (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE)


async def menu_list(db, grouped_items: list, cat_name: str, page: int, total_pages: int, cart: dict,
                    commit: bool = False) -> Reply:
    """One page of a category's items; with a cart, the body ends with "Cart: 3 items · ₹140"."""
    rows = messages.menu_rows(grouped_items, page, total_pages, cart_has_items=bool(cart.get("items")))
    summary = None
    if cart.get("items"):
        count, total = await cart_totals(db, cart)
        summary = messages.cart_summary(count, total)
    return list_message(messages.menu_body(cat_name, page, total_pages, summary), messages.MENU_LIST_BUTTON, rows,
                        commit=commit, section_title=messages.short(cat_name, messages.MAX_ROW_TITLE))


async def prompt_topping_if_pizza(turn: Turn, cart: dict, item: MenuItem, qty: int, item_label: str) -> Reply | None:
    """For pizza categories with toppings: park the item as pending and ask for a topping."""
    state = turn.state
    if not await is_pizza_category(turn.db, state.selected_category_id):
        return None
    toppings = await get_shop_topping_items(state.selected_shop_id, turn.db)
    if not toppings:
        return None

    cart["pending_item_id"] = str(item.id)
    cart["pending_item_name"] = item.name
    cart["pending_variant_name"] = item.variant
    cart["pending_price"] = safe_float_price(item.current_price)
    cart["pending_qty"] = qty
    update_state(state, cart_json=cart, current_step="awaiting_topping_selection")
    return list_message(
        messages.topping_prompt(item_label),
        messages.TOPPING_LIST_BUTTON,
        messages.topping_rows(toppings),
        commit=True,
        section_title=messages.TOPPING_SECTION,
    )


def size_choice(prompt: str, variants: list, commit: bool) -> Reply:
    """Up to 3 sizes as buttons; more as a list, so every size can be tapped (bug #8)."""
    if len(variants) > 3:
        return list_message(prompt, messages.VARIANT_LIST_BUTTON, messages.variant_rows(variants), commit=commit,
                            section_title=messages.VARIANT_SECTION)
    return buttons(prompt, messages.variant_buttons(variants), commit=commit)


def add_item(cart: dict, item: MenuItem, qty: int) -> None:
    add_to_cart(cart, str(item.id), item.name, item.variant, safe_float_price(item.current_price), qty)


def added_reply(cart: dict, item: MenuItem, qty: int) -> Reply:
    body = messages.added_to_cart(qty, item.name, item.variant, safe_float_price(item.current_price),
                                  messages.cart_count(cart))
    return buttons(body, messages.ADDED_BUTTONS, commit=True)


async def handle(turn: Turn) -> Reply:
    state = turn.state
    cart = copy.deepcopy(state.cart_json or {})
    if "items" not in cart:
        cart["items"] = {}

    if turn.clean_text == messages.CHECKOUT_ID:
        return await checkout.handle_done(turn, cart)
    if turn.clean_text == messages.EDIT_CART_ID:
        return await cart_edit.cart_edit_list(turn)

    cat_obj = await turn.db.get(Category, state.selected_category_id)
    cat_name = cat_obj.name if cat_obj else "Category"
    grouped_items = get_grouped_distinct_items(await list_menu_items(turn.db, state.selected_category_id))
    total_pages = total_pages_for(grouped_items)
    current_page = cart.get("menu_page", 1)

    if turn.clean_text in NEXT_PAGE or turn.clean_text in PREV_PAGE:
        if turn.clean_text in NEXT_PAGE:
            moved = current_page < total_pages
            new_page = current_page + 1
        else:
            moved = current_page > 1
            new_page = current_page - 1
        if moved:
            current_page = new_page
            cart["menu_page"] = current_page
            update_state(state, cart_json=cart)
        return await menu_list(turn.db, grouped_items, cat_name, current_page, total_pages, cart, commit=moved)
    if turn.clean_text == messages.ADD_MORE_ID:
        return await menu_list(turn.db, grouped_items, cat_name, current_page, total_pages, cart)

    selection = parse_item_selection(turn.message_text)
    if not selection and search.looks_like_query(turn.message_text):
        return await search.run(turn, turn.message_text, shop_id=state.selected_shop_id)
    if not selection or selection[0] > len(grouped_items):
        return unknown()
    return await pick_entry(turn, cart, grouped_items[selection[0] - 1], selection[1])


async def pick_entry(turn: Turn, cart: dict, selected_entry: dict, qty: int) -> Reply:
    """An item of the selected category was picked: ask its size, or its topping, or add it."""
    state = turn.state
    variants = unique_variants(selected_entry["variants"])

    if len(variants) > 1:
        cart["pending_item_name"] = selected_entry["name"]
        cart["pending_qty"] = qty
        update_state(state, cart_json=cart, current_step="awaiting_variant_selection")
        return size_choice(messages.variant_prompt(selected_entry["name"]), variants, commit=True)

    selected_item = variants[0]
    topping_reply = await prompt_topping_if_pizza(
        turn, cart, selected_item, qty, item_label=messages.item_label(selected_item.name, selected_item.variant))
    if topping_reply:
        return topping_reply

    add_item(cart, selected_item, qty)
    update_state(state, cart_json=cart)
    return added_reply(cart, selected_item, qty)
