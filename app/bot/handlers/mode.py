"""Step awaiting_mode: Order Now (instant) or Schedule for Later."""
import copy

from app.bot import messages
from app.bot.catalog import list_areas
from app.bot.context import Reply, Turn, text, update_state

INSTANT_REPLIES = ("1", "1.", "order now", "instant")
SCHEDULED_REPLIES = ("2", "2.", "schedule for later", "schedule", "later")


async def handle(turn: Turn) -> Reply:
    state = turn.state
    if turn.clean_text in INSTANT_REPLIES:
        ordering_mode = "instant"
    elif turn.clean_text in SCHEDULED_REPLIES:
        ordering_mode = "scheduled"
    else:
        return text(messages.INVALID_MODE)

    cart = copy.deepcopy(state.cart_json or {})
    cart["ordering_mode"] = ordering_mode
    update_state(state, cart_json=cart)

    areas = await list_areas(turn.db)
    if not areas:
        return text(messages.NO_ACTIVE_AREAS)

    update_state(state, current_step="awaiting_area")
    return text(messages.area_list(areas, scheduled=ordering_mode == "scheduled"), commit=True)
