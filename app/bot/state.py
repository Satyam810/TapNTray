"""Loading, resetting and expiring the per-phone ConversationState row."""
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import messages
from app.bot.catalog import list_areas
from app.bot.context import Reply, list_message, text, update_state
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


async def start_welcome(db: AsyncSession, phone_number: str) -> Reply:
    """Resets (or creates) the conversation at the area list."""
    areas = await list_areas(db)
    if not areas:
        return text(messages.NO_ACTIVE_AREAS)

    states = await _states_for_phone(db, phone_number)
    now = datetime.now(timezone.utc)
    if states:
        state = states[0]
        for dup in states[1:]:
            await db.delete(dup)
        update_state(
            state,
            updated_at=now,
            current_step="awaiting_area",
            selected_area_id=None,
            selected_sub_area_id=None,
            selected_shop_id=None,
            selected_category_id=None,
            cart_json={},
        )
    else:
        db.add(ConversationState(
            phone_number=phone_number,
            current_step="awaiting_area",
            selected_area_id=None,
            selected_sub_area_id=None,
            selected_shop_id=None,
            selected_category_id=None,
            cart_json={},
            updated_at=now,
        ))
    return list_message(messages.AREA_BODY, messages.AREA_BUTTON, messages.picker_rows([a.name for a in areas], 0),
                        commit=True, section_title=messages.AREA_SECTION)
