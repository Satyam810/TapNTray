"""
Vendor slot views (docs/plans/pickup-slots-v2.md section 5.2, docs/plans/vendor-dashboard-api.md
section 1): today's slot timeline, per-slot limit override, prep list and open requests.
Always the staff member's own shop (staff.shop_id); there is no shop id in the request.
Accepting or rejecting a request stays on POST /orders/{id}/accept|reject (transition_order).
"""
import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_staff
from app.core.config import settings
from app.core.database import get_db
from app.core.events import manager
from app.models import MenuItem, Order, OrderItem, OrderStatus, PickupSlot, Shop, Staff
from app.slots.availability import HOLDING, ShopDay, load_shop_day, orders_used, slot_limit
from app.slots.engine import SlotTime, fill_level, ist_now

router = APIRouter(prefix="/shop/slots", tags=["Shop slots"])

PAID_OPEN = (OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready)
PAID_ANY = frozenset({*PAID_OPEN, OrderStatus.picked_up, OrderStatus.abandoned})


def now_utc() -> datetime:
    """The clock for these routes; tests replace it."""
    return datetime.now(timezone.utc)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hhmm(t: time) -> str:
    return t.strftime("%H:%M")


async def _shop(db: AsyncSession, staff: Staff) -> Shop:
    shop = await db.get(Shop, staff.shop_id)
    if shop is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found for the current staff")
    return shop


async def _status_counts(db: AsyncSession, shop_id: uuid.UUID, day) -> dict[time, dict[OrderStatus, int]]:
    rows = await db.execute(
        select(PickupSlot.starts_at, Order.status, func.count(Order.id))
        .join(Order, Order.pickup_slot_id == PickupSlot.id)
        .where(PickupSlot.shop_id == shop_id, PickupSlot.slot_date == day)
        .group_by(PickupSlot.starts_at, Order.status)
    )
    counts: dict[time, dict[OrderStatus, int]] = {}
    for start, order_status, n in rows.all():
        counts.setdefault(start, {})[order_status] = n
    return counts


async def _day_slots(db: AsyncSession, plan: ShopDay) -> list[SlotTime]:
    """Today's slots from the opening hours, plus any booked slot the hours no longer cover."""
    booked = (await db.execute(
        select(PickupSlot.starts_at, PickupSlot.ends_at)
        .where(PickupSlot.shop_id == plan.shop.id, PickupSlot.slot_date == plan.day)
    )).all()
    return sorted(set(plan.slots) | {SlotTime(s, e) for s, e in booked})


def _slot_view(plan: ShopDay, slot: SlotTime, counts: dict[OrderStatus, int]) -> dict:
    override = plan.overrides.get(slot.start)
    stopped = override == 0
    limit = slot_limit(plan, slot, override)
    paid = sum(n for s, n in counts.items() if s in PAID_ANY)
    unpaid = counts.get(OrderStatus.awaiting_payment, 0)
    booked = sum(n for s, n in counts.items() if s in HOLDING)
    return {
        "starts_at": _hhmm(slot.start),
        "ends_at": _hhmm(slot.end),
        "limit": limit,
        "limit_override": override,
        "booked": booked,
        "accepted_paid": paid,
        "accepted_unpaid": unpaid,
        "requests": counts.get(OrderStatus.pending_vendor, 0),
        "fill": fill_level(limit, booked, settings.SLOT_FEW_LEFT_THRESHOLD, stopped=stopped),
        "over_limit_by": max(0, booked - limit),
        "stopped": stopped,
    }


@router.get("")
async def get_timeline(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    """Every slot of today (IST), past ones too, with how many orders it holds against its limit."""
    shop = await _shop(db, staff)
    plan = await load_shop_day(db, shop, ist_now(now_utc()).date())
    counts = await _status_counts(db, shop.id, plan.day)
    return [_slot_view(plan, slot, counts.get(slot.start, {})) for slot in await _day_slots(db, plan)]


class SlotLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_orders: int | None = Field(..., ge=0, le=200)


def _parse_hhmm(value: str) -> time | None:
    if len(value) != 4 or not value.isdigit():
        return None
    try:
        return time(int(value[:2]), int(value[2:]))
    except ValueError:
        return None


@router.put("/{hhmm}/limit")
async def set_slot_limit(hhmm: str, body: SlotLimit, staff: Staff = Depends(get_current_staff),
                         db: AsyncSession = Depends(get_db)):
    """0 stops online orders for that slot today; null goes back to the shop's rules."""
    shop = await _shop(db, staff)
    plan = await load_shop_day(db, shop, ist_now(now_utc()).date())
    start = _parse_hhmm(hhmm)
    slot = next((s for s in plan.slots if s.start == start), None)
    if slot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not one of today's slots")

    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(PickupSlot).values(
        id=uuid.uuid4(), shop_id=shop.id, slot_date=plan.day, starts_at=slot.start, ends_at=slot.end,
        capacity_override=body.max_orders,
    )
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[PickupSlot.shop_id, PickupSlot.slot_date, PickupSlot.starts_at],
        set_={"capacity_override": stmt.excluded.capacity_override},
    ))
    await db.commit()
    manager.notify(shop.id, "refresh")

    plan = await load_shop_day(db, shop, plan.day)
    counts = await _status_counts(db, shop.id, plan.day)
    return _slot_view(plan, slot, counts.get(slot.start, {}))


async def _item_lines(db: AsyncSession, order_ids: list[uuid.UUID]) -> list[tuple]:
    """(order_id, name, variant, qty, price) per order line."""
    if not order_ids:
        return []
    rows = await db.execute(
        select(OrderItem.order_id, MenuItem.name, func.coalesce(OrderItem.variant_name, MenuItem.variant),
               OrderItem.qty, OrderItem.price_at_order_time)
        .join(MenuItem, MenuItem.id == OrderItem.menu_item_id)
        .where(OrderItem.order_id.in_(order_ids))
        .order_by(MenuItem.name)
    )
    return list(rows.all())


@router.get("/prep-list")
async def get_prep_list(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    """What to cook for each of today's slots: paid orders only (confirmed, preparing, ready)."""
    shop = await _shop(db, staff)
    day = ist_now(now_utc()).date()
    rows = (await db.execute(
        select(PickupSlot.starts_at, PickupSlot.ends_at, Order.id, Order.order_number, Order.status)
        .join(Order, Order.pickup_slot_id == PickupSlot.id)
        .where(PickupSlot.shop_id == shop.id, PickupSlot.slot_date == day, Order.status.in_(PAID_OPEN))
        .order_by(PickupSlot.starts_at, Order.order_number)
    )).all()
    lines = await _item_lines(db, [r.id for r in rows])
    slot_of = {r.id: r.starts_at for r in rows}

    slots: dict[time, dict] = {}
    for r in rows:
        entry = slots.setdefault(r.starts_at, {"starts_at": _hhmm(r.starts_at), "ends_at": _hhmm(r.ends_at),
                                               "orders": [], "items": {}})
        entry["orders"].append({"id": str(r.id), "order_number": r.order_number, "status": r.status.value})
    for order_id, name, variant, qty, _price in lines:
        items = slots[slot_of[order_id]]["items"]
        items[(name, variant)] = items.get((name, variant), 0) + qty
    return [
        {**entry, "items": [{"name": n, "variant": v, "qty": q} for (n, v), q in entry["items"].items()]}
        for _, entry in sorted(slots.items())
    ]


@router.get("/requests")
async def get_requests(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    """Requests waiting for the vendor, oldest first, with the seconds left to answer."""
    shop = await _shop(db, staff)
    now = now_utc()
    rows = (await db.execute(
        select(Order, PickupSlot)
        .outerjoin(PickupSlot, PickupSlot.id == Order.pickup_slot_id)
        .where(Order.shop_id == shop.id, Order.status == OrderStatus.pending_vendor)
        .order_by(Order.created_at)
    )).all()
    lines_of: dict[uuid.UUID, list[tuple]] = {}
    for line in await _item_lines(db, [order.id for order, _ in rows]):
        lines_of.setdefault(line[0], []).append(line)

    plans: dict = {}
    used: dict = {}
    result = []
    for order, slot_row in rows:
        expires = order.request_expires_at or (
            order.created_at + timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES))
        own = lines_of.get(order.id, [])
        entry = {
            "id": str(order.id),
            "order_number": order.order_number,
            "slot_start": None,
            "slot_end": None,
            "expires_in_seconds": max(0, int((_utc(expires) - now).total_seconds())),
            "items": [{"name": n, "variant": v, "qty": q} for _, n, v, q, _ in own],
            "item_total": str(sum((p * q for *_, q, p in own), start=Decimal("0.00"))),
            "slot_booked": None,
            "slot_limit": None,
            "over_limit_if_accepted": None,
        }
        if slot_row is not None:
            day = slot_row.slot_date
            if day not in plans:
                plans[day] = await load_shop_day(db, shop, day)
                used[day] = await orders_used(db, shop.id, day)
            slot = SlotTime(slot_row.starts_at, slot_row.ends_at)
            limit = slot_limit(plans[day], slot, slot_row.capacity_override)
            booked = used[day].get(slot.start, 0)
            entry.update(slot_start=_hhmm(slot.start), slot_end=_hhmm(slot.end), slot_booked=booked,
                         slot_limit=limit, over_limit_if_accepted=booked + 1 > limit)
        result.append(entry)
    return result
