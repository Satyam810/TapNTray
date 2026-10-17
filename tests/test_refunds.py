"""
app/orders/refunds.py: one refund path for every reason. A refund row is claimed once per
Razorpay payment (unique payment id), Razorpay is called outside the claim, and a refund is
only "processed" once Razorpay accepted it. Failures stay pending and are retried.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, OrderStatus, PaymentRefund
from app.orders.refunds import MAX_ATTEMPTS, REASONS, execute_refund, retry_pending_refunds, start_refund

NOW = datetime(2026, 1, 15, 7, 0, tzinfo=timezone.utc)


async def paid_order(factory, phone="919876500001"):
    shop = await factory.shop()
    item = await factory.menu_item(shop)
    return await factory.order(shop, item, status=OrderStatus.payment_expired, phone=phone, checkout_amount="82.00")


async def refund_row(db, refund_id) -> PaymentRefund:
    stmt = select(PaymentRefund).where(PaymentRefund.id == refund_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


async def actions(db, order_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.order_id == order_id))).scalars().all())


def test_reasons_are_exactly_the_four_cases_plus_duplicate():
    assert REASONS == {"late_payment", "duplicate_payment", "student_cancelled", "vendor_cancelled", "admin_cancelled"}


async def test_start_refund_claims_once_per_payment(db_session, factory):
    order = await paid_order(factory)

    first = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                               reason="late_payment")
    second = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()

    assert first is not None and second is None
    assert await db_session.scalar(select(func.count(PaymentRefund.id))) == 1
    assert (first.status, first.attempts, first.razorpay_refund_id) == ("pending", 0, None)
    assert await actions(db_session, order.id) == ["refund_started_late_payment"]


@pytest.mark.parametrize("amount, reason", [(Decimal("0"), "late_payment"), (Decimal("10"), "no_show")])
async def test_start_refund_rejects_bad_input(db_session, factory, amount, reason):
    order = await paid_order(factory)

    with pytest.raises(ValueError):
        await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=amount, reason=reason)


async def test_execute_refund_records_the_razorpay_refund(db_session, factory, fake_razorpay):
    order = await paid_order(factory)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()

    outcome = await execute_refund(db_session, refund.id)

    [call] = fake_razorpay.refunds
    assert (call["payment_id"], call["amount"]) == ("pay_1", Decimal("82.00"))
    assert call["notes"] == {"order_id": str(order.id), "refund_ref": str(refund.id), "reason": "late_payment"}
    assert (outcome.status, outcome.razorpay_refund_id, outcome.became_processed) == ("processed", call["id"], True)
    saved = await refund_row(db_session, refund.id)
    assert (saved.status, saved.razorpay_refund_id, saved.attempts) == ("processed", call["id"], 1)
    assert "refund_processed" in await actions(db_session, order.id)


async def test_failed_call_stays_pending_and_is_not_reported_as_started(db_session, factory, fake_razorpay):
    order = await paid_order(factory)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()
    fake_razorpay.fail_refunds = 1

    outcome = await execute_refund(db_session, refund.id)

    assert (outcome.status, outcome.razorpay_refund_id, outcome.became_processed) == ("pending", None, False)
    saved = await refund_row(db_session, refund.id)
    assert (saved.status, saved.attempts) == ("pending", 1)
    assert "refund failed" in saved.last_error
    assert "refund_attempt_failed" in await actions(db_session, order.id)


async def test_gives_up_after_max_attempts(db_session, factory, fake_razorpay):
    order = await paid_order(factory)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()
    fake_razorpay.fail_refunds = MAX_ATTEMPTS

    outcomes = [await execute_refund(db_session, refund.id) for _ in range(MAX_ATTEMPTS + 1)]

    assert [o.status for o in outcomes] == ["pending"] * (MAX_ATTEMPTS - 1) + ["failed", "failed"]
    assert len(fake_razorpay.refunds) == 0
    assert (await refund_row(db_session, refund.id)).attempts == MAX_ATTEMPTS


async def test_existing_razorpay_refund_is_adopted_not_repeated(db_session, factory, fake_razorpay):
    order = await paid_order(factory)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()
    fake_razorpay.existing_refunds["pay_1"] = [{"id": "rfnd_earlier", "notes": {"refund_ref": str(refund.id)}}]

    outcome = await execute_refund(db_session, refund.id)

    assert (outcome.status, outcome.razorpay_refund_id) == ("processed", "rfnd_earlier")
    assert fake_razorpay.refunds == []


async def test_execute_is_idempotent(db_session, factory, fake_razorpay):
    order = await paid_order(factory)
    refund = await start_refund(db_session, order_id=order.id, payment_id="pay_1", amount=Decimal("82.00"),
                                reason="late_payment")
    await db_session.commit()

    first = await execute_refund(db_session, refund.id)
    second = await execute_refund(db_session, refund.id)

    assert (first.became_processed, second.became_processed) == (True, False)
    assert second.status == "processed"
    assert len(fake_razorpay.refunds) == 1


async def test_retry_job_retries_old_pending_and_tells_student_only_on_success(
        db_session, factory, fake_razorpay, sent_whatsapp):
    ok_order = await paid_order(factory, phone="919800000001")
    bad_order = await paid_order(factory, phone="919800000002")
    fresh_order = await paid_order(factory, phone="919800000003")
    done_order = await paid_order(factory, phone="919800000004")
    ids = {}
    for name, order, pay in (("ok", ok_order, "pay_ok"), ("bad", bad_order, "pay_bad"),
                             ("fresh", fresh_order, "pay_fresh"), ("done", done_order, "pay_done")):
        ids[name] = (await start_refund(db_session, order_id=order.id, payment_id=pay, amount=Decimal("82.00"),
                                        reason="late_payment")).id
    await db_session.commit()
    await execute_refund(db_session, ids["done"])
    sent_whatsapp.clear()
    old = NOW - timedelta(minutes=5)
    for name in ("ok", "bad"):
        await db_session.execute(PaymentRefund.__table__.update().where(PaymentRefund.id == ids[name])
                                 .values(updated_at=old))
    await db_session.execute(PaymentRefund.__table__.update().where(PaymentRefund.id == ids["fresh"])
                             .values(updated_at=NOW - timedelta(seconds=30)))
    await db_session.commit()

    async def create_refund_failing_for_bad(payment_id, amount, notes):
        if payment_id == "pay_bad":
            from app.services.razorpay_client import RazorpayError
            raise RazorpayError("still down")
        return f"rfnd_{payment_id}"
    fake_razorpay.create_refund = create_refund_failing_for_bad

    retried = await retry_pending_refunds(db_session, now_utc=NOW)

    assert retried == 2
    assert (await refund_row(db_session, ids["ok"])).status == "processed"
    assert (await refund_row(db_session, ids["bad"])).status == "pending"
    assert (await refund_row(db_session, ids["fresh"])).attempts == 0
    assert [phone for phone, _ in sent_whatsapp] == ["919800000001"]
    assert "rfnd_pay_ok" in sent_whatsapp[0][1]
    assert "₹82 refund started" in sent_whatsapp[0][1]


async def test_refund_row_requires_known_status(db_session, factory):
    from sqlalchemy.exc import IntegrityError
    order = await paid_order(factory)
    db_session.add(PaymentRefund(id=uuid.uuid4(), order_id=order.id, razorpay_payment_id="pay_x",
                                 amount=Decimal("1.00"), reason="late_payment", status="done"))

    with pytest.raises(IntegrityError):
        await db_session.commit()
