"""Loading, resetting and expiring the per-phone ConversationState row."""
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import messages
from app.bot.context import Reply, buttons, list_message, update_state, with_menu
from app.bot.handlers.shop import browsable_areas, shop_list
from app.bot.history import has_paid_orders, status_notice
from app.core.config import settings
from app.models import ConversationState

logger = logging.getLogger("app.bot.state")


async def _states_for_phone(db: AsyncSession, phone_number: str) -> list[ConversationState]:
    """Rows for this number stored with or without a leading +, newest first."""
    clean_num = phone_number.lstrip('+')
    stmt = (
        select(ConversationState)
        .where(ConversationState.phone_number.in_([phone_number, clean_num, f"+{clean_num}"]))
        .order_by(ConversationState.updated_at.desc())
    )
    return (await db.execute(stmt)).scalars().all()


async def load_state(db: AsyncSession, phone_number: str) -> ConversationState | None:
    """Newest state row for the number; older duplicates are deleted (flushed, not committed)."""
    states = await _states_for_phone(db, phone_number)
    if not states:
        return None
    if len(states) > 1:
        try:
            for dup in states[1:]:
                await db.delete(dup)
            await db.flush()
        except Exception as ex:
            await db.rollback()
            logger.warning(f"Could not clean duplicate conversation states: {ex}")
    return states[0]


def is_stale(state: ConversationState) -> bool:
    if not state.updated_at:
        return False
    state_time = state.updated_at
    if state_time.tzinfo is None:
        state_time = state_time.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - state_time) > timedelta(minutes=settings.SESSION_STALENESS_TIMEOUT_MINUTES)


async def reset_state(db: AsyncSession, phone_number: str, step: str) -> ConversationState:
    """The student's single state row (older duplicates deleted), emptied and set to `step`."""
    states = await _states_for_phone(db, phone_number)
    now = datetime.now(timezone.utc)
    fresh = dict(current_step=step, selected_area_id=None, selected_sub_area_id=None, selected_shop_id=None,
                 selected_category_id=None, cart_json={}, updated_at=now)
    if states:
        state = states[0]
        for dup in states[1:]:
            await db.delete(dup)
        update_state(state, **fresh)
        return state
    state = ConversationState(phone_number=phone_number, **fresh)
    db.add(state)
    return state


async def start_welcome(db: AsyncSession, phone_number: str) -> Reply:
    """Resets (or creates) the conversation at the main menu: [Browse] [Search] [Reorder]."""
    await reset_state(db, phone_number, "awaiting_main_menu")
    notice = await status_notice(db, phone_number)
    can_reorder = await has_paid_orders(db, phone_number)
    return buttons(messages.main_menu(notice), messages.main_menu_buttons(can_reorder), commit=True)


async def start_browse(db: AsyncSession, phone_number: str, state: ConversationState | None) -> Reply:
    """Browse: the area list, or straight to the shops when only one area has any."""
    areas = await browsable_areas(db)
    if not areas:
        return with_menu(messages.NO_ACTIVE_AREAS)
    if state is None:
        state = await reset_state(db, phone_number, "awaiting_area")
    cart = {**(state.cart_json or {}), "pick_page": 0}
    if len(areas) == 1:
        area, shops, open_ids = areas[0]
        update_state(state, current_step="awaiting_shop", selected_area_id=area.id, cart_json=cart)
        return shop_list(area.name, shops, open_ids, commit=True)
    update_state(state, current_step="awaiting_area", cart_json=cart)
    return list_message(messages.AREA_BODY, messages.AREA_BUTTON,
                        messages.picker_rows([a.name for a, _, _ in areas], 0), commit=True,
                        section_title=messages.AREA_SECTION)
