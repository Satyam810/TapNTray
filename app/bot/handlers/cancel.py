"""Global 'cancel' command: cancels the student's latest active order, from any step."""
from sqlalchemy import select

from app.api.orders import calculate_and_process_order_cancellation
from app.bot import messages
from app.bot.context import Reply, Turn, text
from app.models import Order, OrderStatus

CANCELLABLE = [
    OrderStatus.scheduled,
    OrderStatus.scheduled_awaiting_payment,
    OrderStatus.pending_vendor,
    OrderStatus.confirmed,
    OrderStatus.preparing,
]


async def handle(turn: Turn) -> Reply:
    stmt = (
        select(Order)
        .where(Order.phone_number == turn.phone_number, Order.status.in_(CANCELLABLE))
        .order_by(Order.created_at.desc())
    )
    active_order = (await turn.db.execute(stmt)).scalars().first()
    if not active_order:
        return text(messages.NO_ACTIVE_ORDER)

    # Commits on its own and sends the order's own cancellation notice first.
    cancel_result = await calculate_and_process_order_cancellation(turn.db, active_order)

    ref_str = active_order.order_number or str(active_order.id)[-6:].upper()
    reply = text(messages.order_cancelled(
        ref_str,
        cancel_result.get("cancellation_type", "pre_prep"),
        cancel_result.get("refund_amount", 0.0),
        cancel_result.get("refund_id") or "N/A",
    ))
    reply.extra["cancellation_result"] = cancel_result
    return reply
