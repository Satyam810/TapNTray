"""
Vendor actions for accept-first orders (app/orders/vendor_actions.py and the /orders endpoints):
accepting a request (even over the slot limit) starts the 2-minute pay window with a link;
rejecting it charges nothing and offers free times; cancelling a paid order refunds it in full.

Frozen moment for the direct tests: Thursday 15 Jan 2026, 12:07 IST; slot 12:30-12:45.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models import AuditLog, Order, OrderStatus, PaymentRefund
from app.bot.notify import notify_request_declined
from app.orders.vendor_actions import (
    NotARequest, RequestExpired, accept_request, after_vendor_cancel, cancel_by_vendor, decline_request,
)
from app.slots.availability import HOLDING
from app.slots.booking import book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
SLOT = SlotTime(time(12, 30), time(12, 45))


@pytest.fixture
async def shop(factory, db_session):
    shop = await factory.shop("Slot Cafe")
    shop.max_orders_per_slot = 1
    await db_session.commit()
    return shop


@pytest.fixture
async def thali(factory, shop):
    return await factory.menu_item(shop, "Veg Thali", "80.00")


async def book(db, shop, item, slot=SLOT, phone="919876500001"):
    result = await book_order(db, shop_id=shop.id, slot=slot, phone=phone, cart={item.id: 1}, now_utc=NOW)
    await db.commit()
    return result.order


async def a_request(db, shop, item) -> Order:
    """The slot's one spot is taken, so the next booking is a request."""
    await book(db, shop, item, phone="919800000000")
    order = await book(db, shop, item)
    assert order.status == OrderStatus.pending_vendor
    return order


async def fresh(db, order_id) -> Order:
    return (await db.execute(select(Order).where(Order.id == order_id).execution_options(populate_existing=True))
            ).scalar_one()


async def held(db, slot_id) -> int:
    return await db.scalar(select(func.count(Order.id)).where(Order.pickup_slot_id == slot_id,
                                                              Order.status.in_(HOLDING)))


async def actions(db, order_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all())


# ── accept ──

async def test_accept_request_over_the_limit_starts_pay_window_with_link(db_session, shop, thali, fake_razorpay):
    request = await a_request(db_session, shop, thali)

    url = await accept_request(db_session, request.id, staff_id=None, now_utc=NOW)
    await db_session.commit()

    saved = await fresh(db_session, request.id)
    assert (saved.status, saved.accept_mode) == (OrderStatus.awaiting_payment, "manual")
    assert _utc(saved.payment_expires_at) == NOW + timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
    assert url == fake_razorpay.links[0]["url"]
    assert saved.razorpay_payment_link_id == fake_razorpay.links[0]["id"]
    assert await held(db_session, saved.pickup_slot_id) == 2      # limit 1, vendor chose to go over
    assert {"accepted", "payment_link_created"} <= set(await actions(db_session, request.id))


async def test_accept_after_the_two_minutes_is_refused_even_before_the_job_runs(db_session, shop, thali,
                                                                                fake_razorpay):
    request = await a_request(db_session, shop, thali)
    later = NOW + timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)

    with pytest.raises(RequestExpired):
        await accept_request(db_session, request.id, staff_id=None, now_utc=later)

    assert (await fresh(db_session, request.id)).status == OrderStatus.pending_vendor
    assert fake_razorpay.links == []


async def test_accept_something_that_is_not_a_request_is_refused(db_session, shop, thali, fake_razorpay):
    auto = await book(db_session, shop, thali)

    with pytest.raises(NotARequest):
        await accept_request(db_session, auto.id, staff_id=None, now_utc=NOW)


# ── reject / time out ──

async def test_reject_charges_nothing_and_offers_the_nearest_free_times(db_session, shop, thali, fake_razorpay):
    request = await a_request(db_session, shop, thali)

    declined = await decline_request(db_session, request.id, timed_out=False, staff_id=None, now_utc=NOW)
    await db_session.commit()
    message = await notify_request_declined(db_session, declined, timed_out=False, now_utc=NOW)

    assert (await fresh(db_session, request.id)).status == OrderStatus.rejected
    # no waiting conversation in this test, so a Menu button rather than the free times
    assert (message.body, message.buttons) == ("Slot Cafe couldn't take this order. Not charged.",
                                               [{"id": "menu", "title": "Menu"}])
    assert fake_razorpay.links == [] and fake_razorpay.refunds == []


async def test_timeout_message_and_status(db_session, shop, thali, fake_razorpay):
    request = await a_request(db_session, shop, thali)

    declined = await decline_request(db_session, request.id, timed_out=True, staff_id=None, now_utc=NOW)
    await db_session.commit()
    message = await notify_request_declined(db_session, declined, timed_out=True, now_utc=NOW)

    assert (await fresh(db_session, request.id)).status == OrderStatus.vendor_expired
    assert message.body == "Slot Cafe couldn't take this order. Not charged."


async def test_no_free_times_when_auto_accept_is_paused(db_session, shop, thali, fake_razorpay):
    request = await a_request(db_session, shop, thali)
    shop.auto_accept_enabled = False
    await db_session.commit()

    declined = await decline_request(db_session, request.id, timed_out=False, staff_id=None, now_utc=NOW)
    message = await notify_request_declined(db_session, declined, timed_out=False, now_utc=NOW)

    assert message.body == "Slot Cafe couldn't take this order. Not charged."


async def test_decline_after_accept_does_nothing(db_session, shop, thali, fake_razorpay):
    request = await a_request(db_session, shop, thali)
    await accept_request(db_session, request.id, staff_id=None, now_utc=NOW)
    await db_session.commit()

    assert await decline_request(db_session, request.id, timed_out=True, staff_id=None, now_utc=NOW) is None
    assert (await fresh(db_session, request.id)).status == OrderStatus.awaiting_payment


# ── vendor cancel ──

async def paid(db, shop, item) -> Order:
    order = await book(db, shop, item)
    order.status = OrderStatus.confirmed
    order.razorpay_payment_id = "pay_1"
    order.checkout_amount = Decimal("82.05")
    await db.commit()
    return order


async def test_vendor_cancel_of_a_paid_order_refunds_in_full(db_session, shop, thali, fake_razorpay):
    order = await paid(db_session, shop, thali)

    result = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    text = await after_vendor_cancel(db_session, result)

    saved = await fresh(db_session, order.id)
    assert (saved.status, saved.cancel_reason) == (OrderStatus.cancelled, "vendor_cancelled")
    [call] = fake_razorpay.refunds
    assert (call["payment_id"], call["amount"]) == ("pay_1", Decimal("82.05"))
    [row] = (await db_session.execute(select(PaymentRefund))).scalars().all()
    assert (row.reason, row.status) == ("vendor_cancelled", "processed")
    assert text == ("Slot Cafe cancelled order #1.\n₹82.05 refund started (5–7 working days).\n"
                    f"Ref: {call['id']}")


async def test_vendor_cancel_refund_not_accepted_says_processing(db_session, shop, thali, fake_razorpay):
    order = await paid(db_session, shop, thali)
    fake_razorpay.fail_refunds = 1

    result = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    text = await after_vendor_cancel(db_session, result)

    assert "has been started" not in text
    assert text == "Slot Cafe cancelled order #1.\nRefund for #1 is delayed. We're on it."


async def test_vendor_cancel_twice_refunds_once(db_session, shop, thali, fake_razorpay):
    order = await paid(db_session, shop, thali)

    first = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    second = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)

    assert first is not None and second is None
    await after_vendor_cancel(db_session, first)
    assert len(fake_razorpay.refunds) == 1


async def test_vendor_cancel_of_an_unpaid_accepted_order_closes_its_link(db_session, shop, thali, fake_razorpay):
    order = await book(db_session, shop, thali)
    order.razorpay_payment_link_id = "plink_fake_9"
    await db_session.commit()

    result = await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW)
    await db_session.commit()
    text = await after_vendor_cancel(db_session, result)

    assert (await fresh(db_session, order.id)).status == OrderStatus.cancelled
    assert fake_razorpay.cancelled == ["plink_fake_9"] and fake_razorpay.refunds == []
    assert text == "Order #1 cancelled. Not charged."


async def test_vendor_cancel_of_a_finished_order_is_refused(db_session, shop, thali, fake_razorpay):
    order = await book(db_session, shop, thali)
    order.status = OrderStatus.picked_up
    await db_session.commit()

    assert await cancel_by_vendor(db_session, order.id, staff_id=None, now_utc=NOW) is None


# ── endpoints ──

async def test_reject_endpoint_on_a_request(make_client, factory, db_session, shop, thali, fake_razorpay,
                                            sent_whatsapp):
    request = await a_request(db_session, shop, thali)
    staff = await factory.staff(shop)

    resp = await (await make_client()).post(f"/orders/{request.id}/reject", headers=factory.staff_headers(staff))

    assert resp.status_code == 200
    assert (await fresh(db_session, request.id)).status == OrderStatus.rejected
    [(_, text)] = sent_whatsapp
    assert text == "Slot Cafe couldn't take this order. Not charged."
    assert fake_razorpay.refunds == []


async def test_accept_endpoint_after_two_minutes_is_409(make_client, factory, db_session, shop, thali,
                                                         fake_razorpay):
    request = await a_request(db_session, shop, thali)   # request_expires_at is 12:09 IST on 15 Jan 2026
    staff = await factory.staff(shop)

    resp = await (await make_client()).post(f"/orders/{request.id}/accept", headers=factory.staff_headers(staff))

    assert resp.status_code == 409
    assert (await fresh(db_session, request.id)).status == OrderStatus.pending_vendor


async def test_staff_cancel_endpoint_refunds_a_paid_slot_order_in_full(make_client, factory, db_session, shop,
                                                                        thali, fake_razorpay, sent_whatsapp):
    order = await paid(db_session, shop, thali)
    staff = await factory.staff(shop)

    resp = await (await make_client()).post(f"/orders/{order.id}/cancel", headers=factory.staff_headers(staff))

    assert resp.status_code == 200
    assert resp.json()["refund_status"] == "processed"
    assert [c["amount"] for c in fake_razorpay.refunds] == [Decimal("82.05")]
    assert len(sent_whatsapp) == 1


@pytest.mark.parametrize("action", ["accept", "reject", "cancel"])
async def test_other_shops_staff_cannot_act_on_a_request(make_client, factory, db_session, shop, thali,
                                                         fake_razorpay, action):
    request = await a_request(db_session, shop, thali)
    outsider = await factory.staff(await factory.shop("Other"))

    resp = await (await make_client()).post(f"/orders/{request.id}/{action}", headers=factory.staff_headers(outsider))

    assert resp.status_code == 403
    assert (await fresh(db_session, request.id)).status == OrderStatus.pending_vendor


# ── helpers ──

def _utc(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── orders without a phone number ──

async def _request_without_phone(db, shop, item) -> Order:
    request = await a_request(db, shop, item)
    request.phone_number = None
    request.request_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)   # the endpoint uses the real clock
    await db.commit()
    return request


async def test_accept_endpoint_without_phone_is_200_and_sends_nothing(make_client, factory, db_session, shop, thali,
                                                                       fake_razorpay, sent_whatsapp):
    request = await _request_without_phone(db_session, shop, thali)
    staff = await factory.staff(shop)

    resp = await (await make_client()).post(f"/orders/{request.id}/accept", headers=factory.staff_headers(staff))

    assert resp.status_code == 200, resp.text
    assert (await fresh(db_session, request.id)).status == OrderStatus.awaiting_payment
    assert len(fake_razorpay.links) == 1
    assert sent_whatsapp == []


async def test_reject_endpoint_without_phone_is_200_and_sends_nothing(make_client, factory, db_session, shop, thali,
                                                                       fake_razorpay, sent_whatsapp):
    request = await _request_without_phone(db_session, shop, thali)
    staff = await factory.staff(shop)

    resp = await (await make_client()).post(f"/orders/{request.id}/reject", headers=factory.staff_headers(staff))

    assert resp.status_code == 200, resp.text
    assert (await fresh(db_session, request.id)).status == OrderStatus.rejected
    assert sent_whatsapp == []
