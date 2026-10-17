"""
One refund path for every reason (docs/plans/pickup-slots-v2.md, section 3.4).

1. start_refund claims the refund: one payment_refunds row per Razorpay payment (the unique
   payment id makes a second claim a no-op). Same transaction as whatever caused it.
2. execute_refund calls Razorpay outside that transaction. Only when Razorpay accepts the
   refund does the row become "processed" with the Razorpay refund id; only then may the
   student be told the refund has started. A failure keeps the row "pending" (attempts and
   last_error recorded) for retry_pending_refunds; after MAX_ATTEMPTS it becomes "failed"
   and needs a person.
3. A refund of an order's Route payment (orders.route_account_id set, same payment id) is sent
   with reverse_all, so the shop's transfer comes back first. If the linked account is short of
   money Razorpay refuses; the row stays pending and is retried like any other failure.
4. Before creating a refund, Razorpay is asked whether one with our reference already exists,
   so a crash after Razorpay accepted but before we saved can't refund twice.
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.config import load_costs
from app.billing.pricing import gateway_fee_for
from app.bot import messages, templates
from app.models import AuditLog, Order, PaymentRefund
from app.services import razorpay_client
from app.services.razorpay_client import to_paise
from app.services.whatsapp import send_order_whatsapp

logger = logging.getLogger("app.orders.refunds")

REASONS = frozenset({"late_payment", "duplicate_payment", "student_cancelled", "vendor_cancelled", "admin_cancelled"})
MAX_ATTEMPTS = 5
RETRY_AFTER = timedelta(minutes=2)


@dataclass(frozen=True)
class RefundOutcome:
    refund_id: uuid.UUID
    order_id: uuid.UUID
    amount: Decimal
    status: str                      # pending | processed | failed
    razorpay_refund_id: str | None
    became_processed: bool           # this call is the one that saw Razorpay accept it


def _outcome(row: PaymentRefund, became_processed: bool = False) -> RefundOutcome:
    return RefundOutcome(row.id, row.order_id, row.amount, row.status, row.razorpay_refund_id, became_processed)


async def _row(db: AsyncSession, refund_id: uuid.UUID) -> PaymentRefund:
    stmt = select(PaymentRefund).where(PaymentRefund.id == refund_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


async def start_refund(db: AsyncSession, *, order_id: uuid.UUID, payment_id: str, amount: Decimal,
                       reason: str) -> PaymentRefund | None:
    """Claims a full refund of one payment. Returns None if that payment already has a refund. No commit."""
    if reason not in REASONS:
        raise ValueError(f"unknown refund reason {reason!r}")
    if amount is None or amount <= 0:
        raise ValueError("refund amount must be positive")
    now = datetime.now(timezone.utc)
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(PaymentRefund)
        .values(id=uuid.uuid4(), order_id=order_id, razorpay_payment_id=payment_id, amount=amount, reason=reason,
                status="pending", attempts=0, created_at=now, updated_at=now)
        .on_conflict_do_nothing(index_elements=[PaymentRefund.razorpay_payment_id])
        .returning(PaymentRefund.id)
    )
    refund_id = (await db.execute(stmt)).scalar_one_or_none()
    if refund_id is None:
        return None
    db.add(AuditLog(order_id=order_id, staff_id=None, action=f"refund_started_{reason}"))
    return await _row(db, refund_id)


async def execute_refund(db: AsyncSession, refund_id: uuid.UUID) -> RefundOutcome:
    """Asks Razorpay to refund a pending claim and records the answer. Commits. Safe to call repeatedly."""
    row = await _row(db, refund_id)
    if row.status != "pending":
        return _outcome(row)

    ref = str(row.id)
    notes = {"order_id": str(row.order_id), "refund_ref": ref, "reason": row.reason}
    order = (await db.execute(select(Order.razorpay_payment_id, Order.route_account_id, Order.checkout_amount,
                                     Order.gateway_fee_estimate_paise)
                              .where(Order.id == row.order_id))).one_or_none()
    reverse = bool(order and order.route_account_id and order.razorpay_payment_id == row.razorpay_payment_id)
    try:
        client = razorpay_client.get_razorpay_client()
        razorpay_refund_id = await client.find_refund(row.razorpay_payment_id, ref)
        if razorpay_refund_id is None:
            extra = {"reverse_all": True} if reverse else {}
            razorpay_refund_id = await client.create_refund(row.razorpay_payment_id, row.amount, notes, **extra)
    except Exception as err:
        attempts = row.attempts + 1
        status = "failed" if attempts >= MAX_ATTEMPTS else "pending"
        moved = (await db.execute(
            update(PaymentRefund)
            .where(PaymentRefund.id == row.id, PaymentRefund.status == "pending", PaymentRefund.attempts == row.attempts)
            .values(attempts=attempts, status=status, last_error=str(err)[:500], updated_at=datetime.now(timezone.utc))
            .returning(PaymentRefund.id)
        )).scalar_one_or_none()
        if moved:
            db.add(AuditLog(order_id=row.order_id, staff_id=None,
                            action="refund_failed" if status == "failed" else "refund_attempt_failed"))
        await db.commit()
        log = logger.error if status == "failed" else logger.warning
        log(f"Refund {row.id} of order {row.order_id} attempt {attempts}/{MAX_ATTEMPTS} failed: {err}")
        return _outcome(await _row(db, refund_id))

    lost = await refund_loss_paise(db, row.amount, order)
    won = (await db.execute(
        update(PaymentRefund)
        .where(PaymentRefund.id == row.id, PaymentRefund.status == "pending")
        .values(status="processed", razorpay_refund_id=razorpay_refund_id, attempts=PaymentRefund.attempts + 1,
                last_error=None, updated_at=datetime.now(timezone.utc), gateway_fee_lost_paise=lost)
        .returning(PaymentRefund.id)
    )).scalar_one_or_none()
    if won:
        db.add(AuditLog(order_id=row.order_id, staff_id=None, action="refund_processed"))
    await db.commit()
    return _outcome(await _row(db, refund_id), became_processed=won is not None)


async def refund_loss_paise(db: AsyncSession, amount: Decimal, order) -> int:
    """
    The gateway fee the platform loses on a refund (Razorpay keeps it). A full refund of the order's
    payment uses the order's snapshot; any other payment, today's gateway percent.
    """
    if order is not None and order.gateway_fee_estimate_paise is not None and order.checkout_amount == amount:
        return order.gateway_fee_estimate_paise
    return gateway_fee_for(to_paise(amount), (await load_costs(db)).gateway_fee_percent)


async def retry_pending_refunds(db: AsyncSession, now_utc: datetime) -> int:
    """
    Retries refunds still pending RETRY_AFTER after their last attempt. When Razorpay accepts
    one, the student gets the "refund has started" message (they were told earlier that it
    was still being processed). Returns how many refunds were tried.
    """
    ids = (await db.execute(
        select(PaymentRefund.id)
        .where(PaymentRefund.status == "pending", PaymentRefund.updated_at < now_utc - RETRY_AFTER)
        .order_by(PaymentRefund.updated_at)
        .limit(50)
    )).scalars().all()
    for refund_id in ids:
        outcome = await execute_refund(db, refund_id)
        if outcome.became_processed:
            order = await db.get(Order, outcome.order_id)
            try:
                ref = order.order_number or str(order.id)[-6:].upper()
                await send_order_whatsapp(order, messages.refund_started(ref, outcome.amount, outcome.razorpay_refund_id),
                                          templates.refund(ref, outcome.amount, outcome.razorpay_refund_id))
            except Exception as err:
                logger.error(f"Refund {refund_id} processed but the student message failed: {err}")
    return len(ids)
