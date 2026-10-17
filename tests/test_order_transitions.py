"""transition_order: the one way to change an order's status (conditional UPDATE, audit row, no lost updates)."""
import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import AuditLog, Order, OrderStatus
from app.orders.transitions import TransitionNotAllowed, transition_order


async def _order(factory, status=OrderStatus.confirmed):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    return shop, await factory.order(shop, item, status=status)


async def _fresh(db_engine, order_id) -> Order:
    async with async_sessionmaker(db_engine, expire_on_commit=False)() as s:
        return await s.get(Order, order_id)


async def _actions(db_engine, order_id) -> list[tuple]:
    async with async_sessionmaker(db_engine, expire_on_commit=False)() as s:
        rows = (await s.execute(select(AuditLog).where(AuditLog.order_id == order_id))).scalars().all()
        return [(a.action, a.staff_id) for a in rows]


async def test_transition_moves_only_from_expected(factory, db_session, db_engine):
    _, order = await _order(factory)

    moved = await transition_order(db_session, order.id, OrderStatus.ready, expected={OrderStatus.confirmed})
    await db_session.commit()
    again = await transition_order(db_session, order.id, OrderStatus.ready, expected={OrderStatus.confirmed})

    assert moved is not None and moved.status == OrderStatus.ready
    assert again is None
    assert (await _fresh(db_engine, order.id)).status == OrderStatus.ready


async def test_transition_from_unexpected_status_changes_nothing(factory, db_session, db_engine):
    _, order = await _order(factory, OrderStatus.pending_vendor)

    result = await transition_order(db_session, order.id, OrderStatus.ready, expected={OrderStatus.confirmed})
    await db_session.commit()

    assert result is None
    assert (await _fresh(db_engine, order.id)).status == OrderStatus.pending_vendor
    assert await _actions(db_engine, order.id) == []


async def test_transition_writes_audit_row(factory, db_session, db_engine):
    shop, order = await _order(factory)
    staff = await factory.staff(shop)

    await transition_order(db_session, order.id, OrderStatus.ready, expected={OrderStatus.confirmed},
                           staff_id=staff.id, action="marked_ready")
    await db_session.commit()

    assert await _actions(db_engine, order.id) == [("marked_ready", staff.id)]


async def test_transition_audit_action_defaults_to_new_status(factory, db_session, db_engine):
    _, order = await _order(factory)

    await transition_order(db_session, order.id, OrderStatus.preparing, expected={OrderStatus.confirmed})
    await db_session.commit()

    assert await _actions(db_engine, order.id) == [("preparing", None)]


async def test_transition_sets_extra_fields_in_the_same_update(factory, db_session, db_engine):
    _, order = await _order(factory)

    await transition_order(db_session, order.id, OrderStatus.cancelled, expected={OrderStatus.confirmed},
                           refund_amount=Decimal("73.80"))
    await db_session.commit()

    fresh = await _fresh(db_engine, order.id)
    assert (fresh.status, fresh.refund_amount) == (OrderStatus.cancelled, Decimal("73.80"))


async def test_loaded_order_object_reflects_new_status(factory, db_session):
    _, order = await _order(factory)
    loaded = await db_session.get(Order, order.id)

    await transition_order(db_session, order.id, OrderStatus.ready, expected={OrderStatus.confirmed})

    assert loaded.status == OrderStatus.ready
    assert loaded.updated_at is not None


async def test_transition_nothing_is_written_until_caller_commits(factory, db_session, db_engine):
    _, order = await _order(factory)
    order_id = order.id

    await transition_order(db_session, order_id, OrderStatus.ready, expected={OrderStatus.confirmed})
    await db_session.rollback()

    assert (await _fresh(db_engine, order_id)).status == OrderStatus.confirmed
    assert await _actions(db_engine, order_id) == []


@pytest.mark.parametrize("start, target", [
    (OrderStatus.picked_up, OrderStatus.pending_vendor),
    (OrderStatus.cancelled, OrderStatus.confirmed),
    (OrderStatus.rejected, OrderStatus.awaiting_payment),
    (OrderStatus.pending_vendor, OrderStatus.picked_up),
])
async def test_transition_rejects_disallowed_edge(factory, db_session, start, target):
    _, order = await _order(factory, start)

    with pytest.raises(TransitionNotAllowed):
        await transition_order(db_session, order.id, target, expected={start})


async def test_transition_rejects_when_any_expected_status_cannot_reach_target(factory, db_session):
    _, order = await _order(factory)

    with pytest.raises(TransitionNotAllowed):
        await transition_order(db_session, order.id, OrderStatus.confirmed,
                               expected={OrderStatus.awaiting_payment, OrderStatus.picked_up})


async def test_concurrent_accept_and_reject_one_wins(make_client, factory, db_session, db_engine):
    shop, order = await _order(factory, OrderStatus.pending_vendor)
    order.razorpay_payment_link_id = None   # a request has no payment link until it is accepted
    await db_session.commit()
    staff = await factory.staff(shop)
    headers = factory.staff_headers(staff)
    client = await make_client()

    accept, reject = await asyncio.gather(
        client.post(f"/orders/{order.id}/accept", headers=headers),
        client.post(f"/orders/{order.id}/reject", headers=headers),
    )

    assert sorted([accept.status_code, reject.status_code]) == [200, 400]
    accepted = accept.status_code == 200
    winner = OrderStatus.awaiting_payment if accepted else OrderStatus.rejected
    assert (await _fresh(db_engine, order.id)).status == winner
    # only the winner's audit rows exist (accepting also records the payment link it made)
    expected = ["accepted", "payment_link_created"] if accepted else ["rejected"]
    assert sorted(a for a, _ in await _actions(db_engine, order.id)) == expected
