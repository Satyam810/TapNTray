"""
Background jobs (app/jobs): each order is changed by a conditional transition, committed, and
only then messaged; running a job again changes and messages nothing more. Two app instances
racing is covered on Postgres in tests/test_jobs_postgres.py (advisory locks).
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.jobs import orders as jobs
from app.jobs.scheduler import build_scheduler
from app.models import (
    AuditLog, Order, OrderStatus, PaymentEvent, PickupSlot, ProcessedWhatsAppMessage,
)
from app.orders.no_shows import count_no_shows
from app.orders.refunds import start_refund

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)


@pytest.fixture
def sessions(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def shop(factory):
    return await factory.shop("Job Cafe")


async def slot_order(factory, db, shop, status, phone="919876500001", **fields) -> Order:
    """An accept-first order for the 12:30-12:45 slot of 15 Jan 2026 (IST)."""
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=status, phone=phone, checkout_amount="82.05")
    slot = (await db.execute(select(PickupSlot).where(PickupSlot.shop_id == shop.id))).scalar_one_or_none()
    if slot is None:
        slot = PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=date(2026, 1, 15),
                          starts_at=time(12, 30), ends_at=time(12, 45))
        db.add(slot)
    defaults = {
        "pickup_slot_id": slot.id,
        "ready_by": datetime(2026, 1, 15, 12, 30, tzinfo=IST).astimezone(timezone.utc),
        "pickup_deadline": datetime(2026, 1, 15, 13, 5, tzinfo=IST).astimezone(timezone.utc),
        "scheduled_slot_start": "12:30", "scheduled_slot_end": "12:45",
        "razorpay_payment_link_id": None,
    }
    for k, v in {**defaults, **fields}.items():
        setattr(order, k, v)
    await db.commit()
    return order


async def status_of(db, order_id) -> OrderStatus:
    stmt = select(Order.status).where(Order.id == order_id).execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def actions(db, order_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all())


# ── unanswered requests ──

async def test_expire_requests_after_two_minutes_once(sessions, db_session, factory, shop, sent_whatsapp, fake_razorpay):
    expired = await slot_order(factory, db_session, shop, OrderStatus.pending_vendor,
                               request_expires_at=NOW - timedelta(seconds=1))
    waiting = await slot_order(factory, db_session, shop, OrderStatus.pending_vendor, phone="919800000002",
                               request_expires_at=NOW + timedelta(seconds=30))

    first = await jobs.expire_requests(sessions, NOW)
    second = await jobs.expire_requests(sessions, NOW)

    assert (first, second) == (1, 0)
    assert await status_of(db_session, expired.id) == OrderStatus.vendor_expired
    assert await status_of(db_session, waiting.id) == OrderStatus.pending_vendor
    assert "auto_expired" in await actions(db_session, expired.id)
    [(phone, text)] = sent_whatsapp
    assert phone == "919876500001"
    assert text == "Job Cafe couldn't take this order. Not charged."
    assert fake_razorpay.refunds == [] and fake_razorpay.links == []


async def test_expire_requests_old_flow_by_age(sessions, db_session, factory, shop, sent_whatsapp):
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.pending_vendor)
    later = datetime.now(timezone.utc) + timedelta(minutes=3)

    assert await jobs.expire_requests(sessions, later) == 1

    assert await status_of(db_session, order.id) == OrderStatus.vendor_expired
    assert sent_whatsapp == [(order.phone_number,
                              "Order #1 wasn't accepted in time. Not charged.")]


async def test_one_failing_message_does_not_stop_the_rest(sessions, db_session, factory, shop, monkeypatch):
    import app.services.whatsapp as whatsapp_module
    from tests.bot.harness import patch_everywhere
    a = await slot_order(factory, db_session, shop, OrderStatus.pending_vendor, phone="919800000001",
                         request_expires_at=NOW - timedelta(seconds=5))
    b = await slot_order(factory, db_session, shop, OrderStatus.pending_vendor, phone="919800000002",
                         request_expires_at=NOW - timedelta(seconds=1))
    delivered = []

    async def flaky(phone_number, text, buttons=None):
        if phone_number == "919800000001":
            raise RuntimeError("WhatsApp down")
        delivered.append(phone_number)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_message, flaky)
    patch_everywhere(monkeypatch, whatsapp_module.send_whatsapp_interactive_buttons, flaky)

    assert await jobs.expire_requests(sessions, NOW) == 2
    assert {await status_of(db_session, a.id), await status_of(db_session, b.id)} == {OrderStatus.vendor_expired}
    assert delivered == ["919800000002"]


# ── unpaid accepted orders ──

async def test_expire_unpaid_after_the_pay_window_closes_link_and_messages_once(
        sessions, db_session, factory, shop, sent_whatsapp, fake_razorpay):
    order = await slot_order(factory, db_session, shop, OrderStatus.awaiting_payment,
                             payment_expires_at=NOW - timedelta(seconds=1), razorpay_payment_link_id="plink_fake_7")
    paying = await slot_order(factory, db_session, shop, OrderStatus.awaiting_payment, phone="919800000002",
                              payment_expires_at=NOW + timedelta(minutes=1), razorpay_payment_link_id="plink_fake_8")

    assert (await jobs.expire_unpaid(sessions, NOW), await jobs.expire_unpaid(sessions, NOW)) == (1, 0)

    assert await status_of(db_session, order.id) == OrderStatus.payment_expired
    assert await status_of(db_session, paying.id) == OrderStatus.awaiting_payment
    assert fake_razorpay.cancelled == ["plink_fake_7"]
    assert sent_whatsapp == [("919876500001", "Order #1 dropped: not paid in 2 min. Not charged.")]


async def test_expire_unpaid_old_flow_by_last_update(sessions, db_session, factory, shop, sent_whatsapp, fake_razorpay):
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.scheduled_awaiting_payment)
    later = datetime.now(timezone.utc) + timedelta(minutes=4)

    assert await jobs.expire_unpaid(sessions, later) == 1

    assert await status_of(db_session, order.id) == OrderStatus.payment_expired
    assert sent_whatsapp == [(order.phone_number, "Order #1 dropped: not paid in 2 min. Not charged.")]


# ── reminders ──

async def test_reminder_sent_once_ten_minutes_before(sessions, db_session, factory, shop, sent_whatsapp):
    order = await slot_order(factory, db_session, shop, OrderStatus.confirmed)
    early = datetime(2026, 1, 15, 12, 19, tzinfo=IST).astimezone(timezone.utc)
    due = datetime(2026, 1, 15, 12, 20, tzinfo=IST).astimezone(timezone.utc)

    assert await jobs.send_reminders(sessions, early) == 0
    assert [await jobs.send_reminders(sessions, due) for _ in range(3)] == [1, 0, 0]

    assert sent_whatsapp == [("919876500001", "Order #1 at Job Cafe is due at 12:30 PM.")]
    saved = (await db_session.execute(select(Order).where(Order.id == order.id)
                                      .execution_options(populate_existing=True))).scalar_one()
    assert saved.reminder_sent is True and saved.reminder_sent_at is not None


async def test_reminder_is_saved_before_sending_so_a_failed_send_never_repeats(sessions, db_session, factory, shop,
                                                                               monkeypatch):
    import app.services.whatsapp as whatsapp_module
    from tests.bot.harness import patch_everywhere
    await slot_order(factory, db_session, shop, OrderStatus.confirmed)
    attempts = []

    async def down(order, text, template=None):
        attempts.append(text)
        raise RuntimeError("WhatsApp down")
    patch_everywhere(monkeypatch, whatsapp_module.send_order_whatsapp, down)
    due = datetime(2026, 1, 15, 12, 25, tzinfo=IST).astimezone(timezone.utc)

    await jobs.send_reminders(sessions, due)
    await jobs.send_reminders(sessions, due)

    assert len(attempts) == 1   # the old job resent every 30 s; now it's marked first, then sent once


async def test_no_reminder_after_the_pickup_deadline_or_for_unpaid(sessions, db_session, factory, shop, sent_whatsapp):
    await slot_order(factory, db_session, shop, OrderStatus.awaiting_payment)
    await slot_order(factory, db_session, shop, OrderStatus.confirmed, phone="919800000002")
    too_late = datetime(2026, 1, 15, 13, 6, tzinfo=IST).astimezone(timezone.utc)

    assert await jobs.send_reminders(sessions, too_late) == 0
    assert sent_whatsapp == []


async def test_old_flow_reminder_keeps_its_rule_and_text(sessions, db_session, factory, shop, sent_whatsapp):
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.scheduled, slot=("12:30", "13:00"))
    order.scheduled_date = datetime(2026, 1, 15, tzinfo=timezone.utc)
    await db_session.commit()
    due = datetime(2026, 1, 15, 12, 21, tzinfo=IST).astimezone(timezone.utc)

    assert await jobs.send_reminders(sessions, due) == 1
    assert sent_whatsapp == [(order.phone_number, "Order #1 is due at 12:30 PM.")]


async def test_no_reminder_for_an_order_that_is_already_ready(sessions, db_session, factory, shop, sent_whatsapp):
    """READY or later: the student already has the ready message, so the reminder is skipped."""
    order = await slot_order(factory, db_session, shop, OrderStatus.ready)
    due = datetime(2026, 1, 15, 12, 20, tzinfo=IST).astimezone(timezone.utc)

    assert await jobs.send_reminders(sessions, due) == 0
    assert sent_whatsapp == []
    saved = (await db_session.execute(select(Order).where(Order.id == order.id)
                                      .execution_options(populate_existing=True))).scalar_one()
    assert saved.reminder_sent is False


# ── no-shows ──

async def test_no_show_after_slot_end_plus_grace_and_counted_per_phone(sessions, db_session, factory, shop,
                                                                       sent_whatsapp, fake_razorpay):
    gone = await slot_order(factory, db_session, shop, OrderStatus.ready)
    collected_soon = await slot_order(factory, db_session, shop, OrderStatus.ready, phone="919800000002",
                                      pickup_deadline=datetime(2026, 1, 15, 13, 20, tzinfo=IST).astimezone(timezone.utc))
    after = datetime(2026, 1, 15, 13, 6, tzinfo=IST).astimezone(timezone.utc)

    assert (await jobs.mark_no_shows(sessions, after), await jobs.mark_no_shows(sessions, after)) == (1, 0)

    assert await status_of(db_session, gone.id) == OrderStatus.abandoned
    assert await status_of(db_session, collected_soon.id) == OrderStatus.ready
    assert "no_show" in await actions(db_session, gone.id)
    assert sent_whatsapp == [("919876500001", "Order #1 wasn't picked up. No refund for no-shows.")]
    assert fake_razorpay.refunds == []
    assert await count_no_shows(db_session, "919876500001", since=NOW - timedelta(days=30)) == 1
    assert await count_no_shows(db_session, "919800000002", since=NOW - timedelta(days=30)) == 0


async def test_old_flow_ready_order_abandoned_after_pickup_timeout(sessions, db_session, factory, shop, sent_whatsapp):
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.ready)
    later = datetime.now(timezone.utc) + timedelta(minutes=31)

    assert await jobs.mark_no_shows(sessions, later) == 1
    assert await status_of(db_session, order.id) == OrderStatus.abandoned
    assert sent_whatsapp[0][1] == "Order #1 wasn't picked up. No refund for no-shows."


# ── refunds, old scheduled orders, cleanup ──

async def test_refund_retry_job(sessions, db_session, factory, shop, fake_razorpay, sent_whatsapp):
    order = await slot_order(factory, db_session, shop, OrderStatus.payment_expired)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.05"),
                                reason="late_payment")
    refund.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()

    assert await jobs.retry_refunds(sessions, datetime.now(timezone.utc)) == 1
    assert len(fake_razorpay.refunds) == 1 and len(sent_whatsapp) == 1


async def test_old_scheduled_orders_activate_twenty_minutes_before(sessions, db_session, factory, shop):
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=OrderStatus.scheduled, slot=("12:30", "13:00"))
    order.scheduled_date = datetime(2026, 1, 15, tzinfo=timezone.utc)
    await db_session.commit()

    assert await jobs.activate_old_scheduled(sessions, datetime(2026, 1, 15, 12, 9, tzinfo=IST)) == 0
    assert await jobs.activate_old_scheduled(sessions, datetime(2026, 1, 15, 12, 10, tzinfo=IST)) == 1
    assert await status_of(db_session, order.id) == OrderStatus.confirmed


async def test_cleanup_drops_dedup_rows_older_than_two_days(sessions, db_session):
    now = datetime.now(timezone.utc)
    db_session.add_all([
        ProcessedWhatsAppMessage(message_id="old", received_at=now - timedelta(days=3)),
        ProcessedWhatsAppMessage(message_id="new", received_at=now - timedelta(hours=1)),
        PaymentEvent(event_id="evt_old", event_type="payment.captured", received_at=now - timedelta(days=3)),
        PaymentEvent(event_id="evt_new", event_type="payment.captured", received_at=now - timedelta(hours=1)),
    ])
    await db_session.commit()

    await jobs.cleanup(sessions, now)

    db_session.expire_all()
    assert (await db_session.execute(select(ProcessedWhatsAppMessage.message_id))).scalars().all() == ["new"]
    assert (await db_session.execute(select(PaymentEvent.event_id))).scalars().all() == ["evt_new"]


# ── one scheduler ──

def test_one_scheduler_registers_every_job_once():
    scheduler = build_scheduler()

    jobs_by_id = {job.id: job for job in scheduler.get_jobs()}

    assert set(jobs_by_id) == {"expire_requests", "expire_unpaid", "send_reminders", "mark_no_shows",
                               "retry_refunds", "activate_old_scheduled", "cleanup", "run_billing"}
    assert {job.max_instances for job in jobs_by_id.values()} == {1}
