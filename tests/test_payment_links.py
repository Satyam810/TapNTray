"""
Payment links are created only for accepted orders (auto or manual), never for requests or
paid orders. Razorpay's expire_by can't be sooner than 15 minutes, so it is the later of the
pay window and now + 16 min; our expiry job closes the link at the end of the pay window.
"""
import asyncio
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import AuditLog, Order, OrderStatus
from app.orders.payment_links import PaymentLinkNotAllowed, issue_payment_link
from app.services.payment import calculate_checkout_amount
from app.slots.booking import book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
SLOT = SlotTime(time(12, 30), time(12, 45))


async def booked(db, factory, *, auto=True, qty=2):
    shop = await factory.shop()
    item = await factory.menu_item(shop, "Veg Thali", "80.00")
    if not auto:
        shop.auto_accept_enabled = False
        await db.commit()
    result = await book_order(db, shop_id=shop.id, slot=SLOT, phone="919876500001", cart={item.id: qty}, now_utc=NOW)
    await db.commit()
    return shop, result.order


async def fresh(db, order_id) -> Order:
    return (await db.execute(select(Order).where(Order.id == order_id).execution_options(populate_existing=True))
            ).scalar_one()


async def test_link_for_auto_accepted_order(db_session, factory, fake_razorpay):
    _, order = await booked(db_session, factory)

    url = await issue_payment_link(db_session, order.id, now_utc=NOW)
    await db_session.commit()

    [link] = fake_razorpay.links
    checkout = calculate_checkout_amount(Decimal("160.00"))
    assert url == link["url"]
    assert (link["order_id"], link["amount"], link["phone"]) == (order.id, checkout, "919876500001")
    # pay window (3 min today) is shorter than Razorpay's 15-minute minimum
    assert link["expire_by"] == NOW + timedelta(minutes=16)
    saved = await fresh(db_session, order.id)
    assert (saved.razorpay_payment_link_id, saved.checkout_amount) == (link["id"], checkout)
    actions = (await db_session.execute(select(AuditLog.action).where(AuditLog.order_id == order.id))).scalars().all()
    assert "payment_link_created" in actions


async def test_expire_by_follows_a_longer_pay_window(db_session, factory, fake_razorpay):
    _, order = await booked(db_session, factory)
    order.payment_expires_at = NOW + timedelta(minutes=30)
    await db_session.commit()

    await issue_payment_link(db_session, order.id, now_utc=NOW)

    assert fake_razorpay.links[0]["expire_by"] == NOW + timedelta(minutes=30)


@pytest.mark.parametrize("status", [OrderStatus.pending_vendor, OrderStatus.confirmed, OrderStatus.payment_expired])
async def test_no_link_unless_accepted_and_unpaid(db_session, factory, fake_razorpay, status):
    _, order = await booked(db_session, factory)
    await db_session.execute(Order.__table__.update().where(Order.id == order.id).values(status=status))
    await db_session.commit()

    with pytest.raises(PaymentLinkNotAllowed):
        await issue_payment_link(db_session, order.id, now_utc=NOW)
    assert fake_razorpay.links == []


async def test_no_link_for_a_request_before_the_vendor_accepts(db_session, factory, fake_razorpay):
    _, order = await booked(db_session, factory, auto=False)

    with pytest.raises(PaymentLinkNotAllowed):
        await issue_payment_link(db_session, order.id, now_utc=NOW)


async def test_no_link_once_the_pay_window_has_passed(db_session, factory, fake_razorpay):
    _, order = await booked(db_session, factory)

    with pytest.raises(PaymentLinkNotAllowed):
        await issue_payment_link(db_session, order.id, now_utc=NOW + timedelta(minutes=10))
    assert fake_razorpay.links == []


async def test_link_failure_raises_and_saves_nothing(db_session, factory, fake_razorpay):
    _, order = await booked(db_session, factory)
    order_id = order.id
    fake_razorpay.fail_links = True

    with pytest.raises(Exception):
        await issue_payment_link(db_session, order_id, now_utc=NOW)
    await db_session.rollback()

    saved = await fresh(db_session, order_id)
    # No link saved; the amount is the snapshot taken when the order was booked, unchanged
    assert (saved.razorpay_payment_link_id, saved.checkout_amount) == (None, order.checkout_amount)


# ── vendor accept: accept first, then the link ──

async def test_vendor_accept_moves_request_to_awaiting_payment_then_creates_link(
        make_client, factory, db_session, fake_razorpay, sent_whatsapp):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.pending_vendor, checkout_amount=None)
    order.razorpay_payment_link_id = None
    await db_session.commit()
    staff = await factory.staff(shop)
    client = await make_client()

    before = datetime.now(timezone.utc)
    resp = await client.post(f"/orders/{order.id}/accept", headers=factory.staff_headers(staff))

    assert resp.status_code == 200
    saved = await fresh(db_session, order.id)
    assert saved.status == OrderStatus.awaiting_payment
    assert saved.accept_mode == "manual"
    accepted_at = saved.accepted_at.replace(tzinfo=timezone.utc) if saved.accepted_at.tzinfo is None else saved.accepted_at
    assert accepted_at >= before - timedelta(seconds=1)
    assert saved.razorpay_payment_link_id == fake_razorpay.links[0]["id"]
    assert saved.payment_link_url == fake_razorpay.links[0]["url"]   # repeated in the bot's status line
    assert len(sent_whatsapp) == 1 and fake_razorpay.links[0]["url"] in sent_whatsapp[0][1]


async def test_vendor_accept_link_failure_leaves_the_request_untouched(
        make_client, factory, db_session, fake_razorpay, sent_whatsapp):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.pending_vendor, checkout_amount=None)
    order.razorpay_payment_link_id = None
    await db_session.commit()
    staff = await factory.staff(shop)
    fake_razorpay.fail_links = True

    resp = await (await make_client()).post(f"/orders/{order.id}/accept", headers=factory.staff_headers(staff))

    assert resp.status_code == 502
    saved = await fresh(db_session, order.id)
    assert (saved.status, saved.accepted_at, saved.razorpay_payment_link_id) == (OrderStatus.pending_vendor, None, None)
    assert sent_whatsapp == []


async def test_concurrent_link_requests_for_one_order_create_one_link(db_engine, factory, db_session, fake_razorpay):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    _, order = await booked(db_session, factory)
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)

    async def one():
        async with sessions() as s:
            try:
                await issue_payment_link(s, order.id, now_utc=NOW)
                await s.commit()
                return True
            except PaymentLinkNotAllowed:
                return False

    results = await asyncio.gather(one(), one())

    assert sorted(results) == [False, True]
    saved = await fresh(db_session, order.id)
    live = [link["id"] for link in fake_razorpay.links if link["id"] not in fake_razorpay.cancelled]
    assert live == [saved.razorpay_payment_link_id]   # a link made by the loser is cancelled again
