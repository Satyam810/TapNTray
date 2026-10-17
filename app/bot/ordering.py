"""
Checkout with a pickup time (docs/plans/pickup-slots-v2.md, section 4): the ⚡ ASAP / ⏰ Pick a
time prompt, the slot list, typed times, and placing the order (accept first, then pay).

Slots and ids: a slot is chosen only by a button/list id ("slot_1315") or by a typed time
("1:15", "13:15", "1:15 pm"). A typed plain number is never read as a list row (bug #3).
Prices always come from the menu at checkout, never from the cart (bug #5).
"""
import copy
import logging
import re
import uuid
from datetime import datetime, time, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.snapshot import checkout_amount, quote_for_shop
from app.bot import messages
from app.bot.cart import cart_menu_items
from app.bot.catalog import list_categories
from app.bot.context import Reply, Turn, buttons, list_message, text, update_state, with_menu
from app.core.config import settings
from app.menu.stock import is_available
from app.models import ConversationState, MenuItem, OrderStatus, Shop
from app.orders.payment_links import PaymentLinkNotAllowed, issue_payment_link
from app.orders.transitions import transition_order
from app.services.razorpay_client import PaymentConfigError, RazorpayError
from app.slots.availability import SlotView, asap, booking_opens_at, slots_for_today
from app.slots.booking import NotBookable, book_order
from app.slots.engine import SlotTime, closest_slots, ist_now

logger = logging.getLogger("app.bot.ordering")

SLOT_ID = re.compile(r"^slot_(\d{2})(\d{2})$")
SLOTS_AFTER_ID = re.compile(r"^slots_after_(\d{2})(\d{2})$")
SLOTS_BEFORE_ID = re.compile(r"^slots_before_(\d{2})(\d{2})$")
TYPED_TIME = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?$")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def id_time(pattern: re.Pattern, message_text: str) -> time | None:
    match = pattern.match(message_text.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    return time(hour, minute) if hour < 24 and minute < 60 else None


def parse_pickup_time(message_text: str) -> time | None:
    """'1:15', '13:15', '1:15 pm', '2 pm', '9.30 am'. A bare number like '2' is not a time."""
    match = TYPED_TIME.match(message_text.strip().lower())
    if not match or (match.group(2) is None and match.group(3) is None):
        return None
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    suffix = (match.group(3) or "").replace(".", "")
    if minute > 59 or hour > 23 or (suffix and not 1 <= hour <= 12):
        return None
    if suffix == "pm" and hour < 12:
        hour += 12
    elif suffix == "am" and hour == 12:
        hour = 0
    elif not suffix and hour < 8:
        hour += 12   # shops open in the daytime: "1:15" means 1:15 PM
    return time(hour, minute)


def cart_of(state: ConversationState) -> dict[uuid.UUID, int]:
    items = (state.cart_json or {}).get("items", {}) or {}
    return {uuid.UUID(entry["menu_item_id"]): int(entry["qty"]) for entry in items.values()
            if isinstance(entry, dict) and "menu_item_id" in entry}


async def _shop(db: AsyncSession, state: ConversationState) -> Shop | None:
    stmt = select(Shop).where(Shop.id == state.selected_shop_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def _views(db: AsyncSession, shop: Shop, state: ConversationState) -> list[SlotView]:
    return [v for v in await slots_for_today(db, shop, cart_of(state), now_utc()) if v.fill != "stopped"]


async def _no_times_reply(shop: Shop) -> Reply:
    if ist_now(now_utc()).time() < booking_opens_at():
        return with_menu(messages.shop_closed(shop.name, messages.time_label(booking_opens_at())))
    return with_menu(messages.shop_no_times_left(shop.name))


async def priced_lines(db: AsyncSession, state: ConversationState) -> tuple[list[str], Decimal] | None:
    """The cart at today's menu prices; None if an item is gone or no longer sold."""
    cart = cart_of(state)
    items = {i.id: i for i in (await db.execute(select(MenuItem).where(MenuItem.id.in_(list(cart))))).scalars()}
    if len(items) != len(cart) or any(not is_available(i) for i in items.values()):
        return None
    lines, total = [], Decimal("0.00")
    for item_id, qty in cart.items():
        item = items[item_id]
        lines.append(messages.cart_line(qty, item.name, item.variant, item.current_price * qty))
        total += item.current_price * qty
    return lines, total


async def refresh_cart(db: AsyncSession, state: ConversationState) -> tuple[list[str], list[str]]:
    """
    Brings the cart in line with the menu before checkout: lines whose item is no longer sold are
    removed, and a price that changed since the item was picked is updated. Returns the labels
    removed and the "X now ₹N" notes, so the student is told about both.
    """
    cart = copy.deepcopy(state.cart_json or {})
    items = await cart_menu_items(db, cart)
    removed, changed = [], []
    for key, entry in list((cart.get("items") or {}).items()):
        label = messages.item_label(entry.get("name") or "Item", entry.get("variant_name"))
        item = items.get(key)
        if item is None or not is_available(item):
            removed.append(label)
            del cart["items"][key]
        elif Decimal(str(entry.get("price", 0))).quantize(Decimal("0.01")) != item.current_price:
            changed.append(messages.price_changed(label, item.current_price))
            entry["price"] = float(item.current_price)
    if removed or changed:
        update_state(state, cart_json=cart)
    return removed, changed


async def pickup_prompt(turn: Turn, note: str | None = None) -> Reply:
    """
    The cart with ⚡ ASAP / ⏰ Pick a time / Edit cart, after the cart is done. Sold-out items are
    taken out first and new prices used; the first line says so (with `note`, e.g. a reorder's
    "Samosa not available today").
    """
    state = turn.state
    shop = await _shop(turn.db, state)
    if shop is None or not shop.is_accepting_orders:
        return with_menu(messages.shop_closed(shop.name if shop else "This shop"))
    first = asap(await _views(turn.db, shop, state))
    if first is None:
        return await _no_times_reply(shop)
    removed, changed = await refresh_cart(turn.db, state)
    if not (state.cart_json or {}).get("items"):
        update_state(state, current_step="awaiting_category")
        categories = await list_categories(turn.db, shop.id)
        return list_message(messages.cart_sold_out(removed, shop.name), messages.CATEGORY_BUTTON,
                            messages.picker_rows([c.name for c in categories], 0), commit=True,
                            section_title=messages.CATEGORY_SECTION)
    priced = await priced_lines(turn.db, state)
    if priced is None:
        return with_menu(messages.CART_ITEMS_GONE)
    lines, total = priced
    checkout = checkout_amount(await quote_for_shop(turn.db, shop, total))   # what book_order will snapshot
    notes = [n for n in (note, messages.sold_out_removed(removed) if removed else None, *changed) if n]
    update_state(state, current_step="awaiting_pickup_choice")
    body = messages.pickup_choice(shop.name, lines, checkout, checkout - total, " · ".join(notes) or None)
    return buttons(body, messages.pickup_buttons(messages.time_label(first.slot.start)), commit=True)


async def slot_list(turn: Turn, after: time | None = None, before: time | None = None,
                    prefix: str | None = None) -> Reply:
    """One page of free times; full ones are left out. `prefix` goes on the body's first line."""
    state = turn.state
    shop = await _shop(turn.db, state)
    views = await _views(turn.db, shop, state)
    free = [v for v in views if v.room_for_cart]
    if not views:
        return await _no_times_reply(shop)
    if not free:
        update_state(state, current_step="awaiting_pickup_choice")
        first = asap(views)
        return buttons(messages.all_times_full(shop.name), [messages.asap_button(messages.time_label(first.slot.start))],
                       commit=True)

    size = settings.SLOT_LIST_PAGE_SIZE
    if after is not None:
        start = next((i for i, v in enumerate(free) if v.slot.start > after), len(free) - 1)
    elif before is not None:
        end = next((i for i, v in enumerate(free) if v.slot.start >= before), len(free))
        start = max(0, end - size)
    else:
        start = 0
    page = free[start:start + size]
    rows = [messages.earlier_times_row(page[0].slot.start)] if start > 0 else []
    rows += [messages.slot_row(v.slot.start, v.slot.end, v.limit - v.used, v.fill == "few_left") for v in page]
    if start + size < len(free):
        rows.append(messages.more_times_row(page[-1].slot.start))
    update_state(state, current_step="awaiting_slot_choice")
    return list_message(messages.slot_list_body(prefix),
                        messages.SLOT_LIST_BUTTON, rows, commit=True, section_title=messages.SLOT_SECTION)


async def typed_time(turn: Turn, wanted: time) -> Reply:
    state = turn.state
    shop = await _shop(turn.db, state)
    views = await _views(turn.db, shop, state)
    containing = next((v for v in views if v.slot.start <= wanted < v.slot.end), None)
    if containing is not None and containing.room_for_cart:
        return await place_order(turn, containing.slot)
    free = [v.slot for v in views if v.room_for_cart]
    if not free:
        return await _no_times_reply(shop)
    alternatives = closest_slots(wanted, free, k=2)
    update_state(state, current_step="awaiting_slot_choice")
    body = messages.typed_time_unavailable(messages.time_label(wanted),
                                           [messages.time_label(s.start) for s in alternatives])
    return buttons(body, [messages.book_button(s.start) for s in alternatives] + [messages.SEE_ALL_TIMES_BUTTON],
                   commit=True)


async def place_asap(turn: Turn) -> Reply:
    shop = await _shop(turn.db, turn.state)
    first = asap(await _views(turn.db, shop, turn.state))
    if first is None:
        return await _no_times_reply(shop)
    return await place_order(turn, first.slot)


async def place_slot_id(turn: Turn, start: time) -> Reply:
    """A tapped "slot_HHMM": book it if it is still one of today's times (it may have filled up)."""
    shop = await _shop(turn.db, turn.state)
    view = next((v for v in await _views(turn.db, shop, turn.state) if v.slot.start == start), None)
    if view is None:
        return await slot_list(turn, prefix=messages.TIME_NO_LONGER_BOOKABLE)
    return await place_order(turn, view.slot)


async def place_order(turn: Turn, slot: SlotTime) -> Reply:
    """
    Books the slot. Room + auto-accept on -> accepted, then the payment link (made after the
    booking is committed, so the slot lock isn't held while Razorpay is called). Otherwise the
    order goes to the shop as a request and the student waits.
    """
    db, state = turn.db, turn.state
    shop = await _shop(db, state)
    try:
        result = await book_order(db, shop_id=shop.id, slot=slot, phone=turn.phone_number,
                                  cart=cart_of(state), now_utc=now_utc())
    except NotBookable as err:
        if err.reason == "online_closed":
            return with_menu(messages.shop_closed(shop.name))
        if err.reason == "bad_cart":
            return with_menu(messages.CART_ITEMS_GONE)
        return await slot_list(turn, prefix=messages.TIME_NO_LONGER_BOOKABLE)

    order = result.order
    ref = order.order_number
    if not result.auto_accepted:
        cart = dict(state.cart_json or {})
        cart["pending_order_id"] = str(order.id)
        update_state(state, current_step="awaiting_vendor_decision", cart_json=cart)
        sent = (messages.request_sent_full(messages.time_label(slot.start), shop.name) if shop.auto_accept_enabled
                else messages.request_sent_by_hand(shop.name))
        return text(sent, commit=True)

    state_key, order_id = state.phone_number, order.id
    await db.commit()   # the order is accepted; release the slot lock before calling Razorpay
    try:
        url = await issue_payment_link(db, order_id, now_utc=now_utc())
    except (RazorpayError, PaymentConfigError, PaymentLinkNotAllowed) as err:
        logger.error(f"Payment link for order {order_id} failed: {err}")
        await db.rollback()
        await transition_order(db, order_id, OrderStatus.cancelled, expected={OrderStatus.awaiting_payment},
                               action="payment_link_failed", cancel_reason="payment_link_failed")
        fresh_state = await db.get(ConversationState, state_key)
        if fresh_state is not None:
            update_state(fresh_state, current_step="awaiting_pickup_choice")
        return buttons(messages.PAYMENT_LINK_FAILED, [messages.PICK_TIME_BUTTON], commit=True)

    await db.delete(state)
    return text(messages.order_accepted_pay(ref, slot.start, slot.end, order.checkout_amount, url), commit=True)
