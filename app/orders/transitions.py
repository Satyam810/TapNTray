"""
The one way to change an order's status (CLAUDE.md: a single transition function with a
conditional update, so concurrent requests can't overwrite each other).

transition_order runs `UPDATE orders SET status = :to ... WHERE id = :id AND status IN (:expected)`.
If another request moved the order first, no row matches and it returns None: the caller
treats that as "already handled" and sends no message. On Postgres the UPDATE also holds the
row lock until the caller commits, so a second writer waits and then sees the new status.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key

from app.models import AuditLog, Order, OrderStatus

S = OrderStatus

# Every status change the app is allowed to make. Old scheduled-flow edges stay until the
# legacy flow is removed (docs/plans/pickup-slots-v2.md, Task 14).
ALLOWED: dict[OrderStatus, frozenset[OrderStatus]] = {
    S.pending_vendor: frozenset({S.awaiting_payment, S.rejected, S.vendor_expired, S.cancelled}),
    S.awaiting_payment: frozenset({S.confirmed, S.payment_expired, S.cancelled}),
    S.scheduled_awaiting_payment: frozenset({S.scheduled, S.payment_expired, S.cancelled}),
    S.scheduled: frozenset({S.confirmed, S.cancelled}),
    S.confirmed: frozenset({S.preparing, S.ready, S.abandoned, S.cancelled}),
    S.preparing: frozenset({S.ready, S.abandoned, S.cancelled}),
    S.ready: frozenset({S.picked_up, S.abandoned, S.cancelled}),
    S.abandoned: frozenset({S.cancelled}),
    S.picked_up: frozenset(),
    S.rejected: frozenset(),
    S.vendor_expired: frozenset(),
    S.payment_expired: frozenset(),
    S.cancelled: frozenset(),
}


class TransitionNotAllowed(ValueError):
    """Raised for a status change that is never valid (a programming error, not a race)."""


async def transition_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    to: OrderStatus,
    *,
    expected: set[OrderStatus] | frozenset[OrderStatus],
    staff_id: uuid.UUID | None = None,
    action: str | None = None,
    **fields,
) -> Order | None:
    """
    Moves the order to `to` only if its current status is in `expected`, setting `fields` in
    the same UPDATE and adding an AuditLog row (action defaults to the new status). Does not
    commit. Returns the order (with the new values) or None when the status had already moved.
    """
    expected = frozenset(expected)
    if not expected:
        raise TransitionNotAllowed("expected must name at least one status")
    bad = sorted(s.value for s in expected if to not in ALLOWED[s])
    if bad:
        raise TransitionNotAllowed(f"{', '.join(bad)} -> {to.value} is not an allowed order status change")

    values = {"status": to, "updated_at": datetime.now(timezone.utc), **fields}
    stmt = (
        update(Order)
        .where(Order.id == order_id, Order.status.in_(expected))
        .values(**values)
        .returning(Order.id)
        .execution_options(synchronize_session=False)
    )
    if (await db.execute(stmt)).scalar_one_or_none() is None:
        return None

    db.add(AuditLog(order_id=order_id, staff_id=staff_id, action=action or to.value))

    # Keep an already-loaded Order object in step with the row, without marking it dirty
    # and without reloading relationships the caller eager-loaded.
    loaded = db.sync_session.identity_map.get(identity_key(Order, order_id))
    if loaded is None:
        return await db.get(Order, order_id)
    for name, value in values.items():
        set_committed_value(loaded, name, value)
    return loaded
