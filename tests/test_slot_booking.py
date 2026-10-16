"""
Slot availability and book_order (app/slots/availability.py, app/slots/booking.py) on SQLite.
The concurrent last-spot race is in tests/test_slot_booking_postgres.py (real row locks).

Frozen moment: Thursday 15 Jan 2026, 12:07 IST. With the default 10-min lead the first
bookable 15-min slot is 12:30-12:45.
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models import (
    AuditLog, ItemSlotOverride, Order, OrderItem, OrderStatus, PickupSlot, Shop, ShopCapacityRule, ShopOpeningHours,
)
from app.orders.transitions import transition_order
from app.slots.availability import HOLDING, asap, shop_has_slots_today, slots_for_today
from app.slots.booking import NotBookable, book_order
from app.slots.engine import SlotTime

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 1, 15, 12, 7, tzinfo=IST).astimezone(timezone.utc)
DAY = date(2026, 1, 15)
PHONE = "919876500001"


def st(a: str, b: str) -> SlotTime:
    return SlotTime(time.fromisoformat(a), time.fromisoformat(b))


def utc(hh: int, mm: int) -> datetime:
    return datetime(2026, 1, 15, hh, mm, tzinfo=IST).astimezone(timezone.utc)


def aware(dt: datetime) -> datetime:
    """SQLite gives naive datetimes back; they are UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@pytest.fixture
async def shop(factory, db_session) -> Shop:
    return await factory.shop("Slot Cafe")


@pytest.fixture
async def bare_shop(factory, db_session) -> Shop:
    """A shop without any opening hours yet."""
    return await factory.shop("New Cafe", hours=False)


@pytest.fixture
async def thali(factory, shop):
    return await factory.menu_item(shop, "Veg Thali", "80.00")


@pytest.fixture
async def tea(factory, shop):
    return await factory.menu_item(shop, "Tea", "15.00", slot_capacity=1)


async def set_shop(db, shop: Shop, **values):
    for k, v in values.items():
        setattr(shop, k, v)
    await db.commit()


async def book(db, shop, slot, cart, now=NOW, phone=PHONE):
    result = await book_order(db, shop_id=shop.id, slot=slot, phone=phone, cart=cart, now_utc=now)
    await db.commit()
    return result


async def lines_of(db, order_id) -> list[OrderItem]:
    return list((await db.execute(select(OrderItem).where(OrderItem.order_id == order_id))).scalars().all())


async def holding_in(db, shop, slot) -> int:
    stmt = (select(func.count(Order.id)).join(PickupSlot, Order.pickup_slot_id == PickupSlot.id)
            .where(PickupSlot.shop_id == shop.id, PickupSlot.starts_at == slot.start, Order.status.in_(HOLDING)))
    return await db.scalar(stmt)


# ── availability ──

async def test_slots_for_today_start_after_now_plus_lead(db_session, shop):
    views = await slots_for_today(db_session, shop, None, NOW)

    assert views[0].slot == st("12:30", "12:45")
    assert views[-1].slot == st("16:45", "17:00")
    assert {(v.limit, v.used, v.fill, v.room_for_cart) for v in views} == {(10, 0, "available", True)}


async def test_holding_statuses(db_session, shop, thali):
    """Orders accepted (paid or not) hold a spot; requests, expired, rejected and cancelled don't."""
    assert HOLDING == {OrderStatus.awaiting_payment, OrderStatus.confirmed, OrderStatus.preparing,
                       OrderStatus.ready, OrderStatus.picked_up, OrderStatus.abandoned}
    slot = st("12:30", "12:45")
    statuses = [OrderStatus.awaiting_payment, OrderStatus.confirmed, OrderStatus.pending_vendor,
                OrderStatus.payment_expired, OrderStatus.rejected, OrderStatus.vendor_expired, OrderStatus.cancelled]
    for status in statuses:
        order = (await book(db_session, shop, slot, {thali.id: 1})).order
        await db_session.execute(Order.__table__.update().where(Order.id == order.id).values(status=status))
        await db_session.commit()

    view = next(v for v in await slots_for_today(db_session, shop, None, NOW) if v.slot == slot)

    assert view.used == 2


async def test_fill_level_follows_limit(db_session, shop, thali):
    await set_shop(db_session, shop, max_orders_per_slot=3)
    slot = st("12:30", "12:45")

    fills = []
    for _ in range(3):
        fills.append(next(v.fill for v in await slots_for_today(db_session, shop, None, NOW) if v.slot == slot))
        await book(db_session, shop, slot, {thali.id: 1})
    fills.append(next(v.fill for v in await slots_for_today(db_session, shop, None, NOW) if v.slot == slot))

    assert fills == ["available", "few_left", "few_left", "full"]


async def test_peak_rule_and_slot_override_change_the_limit(db_session, shop):
    db_session.add(ShopCapacityRule(id=uuid.uuid4(), shop_id=shop.id, weekday=None,
                                    starts_at=time(12, 30), ends_at=time(13, 30), max_orders=4))
    db_session.add(PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=DAY,
                              starts_at=time(13), ends_at=time(13, 15), capacity_override=0))
    await db_session.commit()

    limits = {v.slot.start: (v.limit, v.fill) for v in await slots_for_today(db_session, shop, None, NOW)}

    assert limits[time(12, 30)] == (4, "available")
    assert limits[time(13)] == (0, "stopped")
    assert limits[time(13, 30)] == (10, "available")


async def test_opening_hours_rows_set_the_day(db_session, bare_shop):
    shop = bare_shop
    # 15 Jan 2026 is a Thursday (weekday 3)
    db_session.add_all([
        ShopOpeningHours(id=uuid.uuid4(), shop_id=shop.id, weekday=3, opens_at=time(12), closes_at=time(13)),
        ShopOpeningHours(id=uuid.uuid4(), shop_id=shop.id, weekday=0, opens_at=time(9), closes_at=time(17)),
    ])
    await db_session.commit()

    assert [v.slot for v in await slots_for_today(db_session, shop, None, NOW)] == [
        st("12:30", "12:45"), st("12:45", "13:00"),
    ]


async def test_closed_today_when_shop_has_hours_on_other_days_only(db_session, bare_shop):
    shop = bare_shop
    db_session.add(ShopOpeningHours(id=uuid.uuid4(), shop_id=shop.id, weekday=0, opens_at=time(9), closes_at=time(17)))
    await db_session.commit()

    assert await slots_for_today(db_session, shop, None, NOW) == []
    assert await shop_has_slots_today(db_session, shop, NOW) is False


async def test_nothing_bookable_before_6am_ist(db_session, shop):
    early = datetime(2026, 1, 15, 5, 59, tzinfo=IST).astimezone(timezone.utc)
    six = datetime(2026, 1, 15, 6, 0, tzinfo=IST).astimezone(timezone.utc)

    assert await slots_for_today(db_session, shop, None, early) == []
    assert (await slots_for_today(db_session, shop, None, six))[0].slot == st("09:00", "09:15")


async def test_today_is_the_ist_date_not_utc(db_session, shop, thali):
    # 19:00 UTC on the 14th is 00:30 IST on the 15th: online ordering for the 15th hasn't opened yet
    late_utc = datetime(2026, 1, 14, 19, 0, tzinfo=timezone.utc)
    after_six = datetime(2026, 1, 15, 1, 0, tzinfo=timezone.utc)   # 06:30 IST on the 15th

    assert await slots_for_today(db_session, shop, None, late_utc) == []
    result = await book(db_session, shop, st("09:00", "09:15"), {thali.id: 1}, now=after_six)
    slot = await db_session.get(PickupSlot, result.order.pickup_slot_id)
    assert slot.slot_date == date(2026, 1, 15)


async def test_shop_has_slots_today(db_session, shop):
    assert await shop_has_slots_today(db_session, shop, NOW) is True
    late = datetime(2026, 1, 15, 16, 40, tzinfo=IST).astimezone(timezone.utc)
    assert await shop_has_slots_today(db_session, shop, late) is False
    await set_shop(db_session, shop, is_accepting_orders=False)
    assert await shop_has_slots_today(db_session, shop, NOW) is False


async def test_busy_minutes_move_asap(db_session, shop):
    assert asap(await slots_for_today(db_session, shop, None, NOW)).slot == st("12:30", "12:45")
    await set_shop(db_session, shop, busy_extra_minutes=15)   # 12:07 + 25 = 12:32
    assert asap(await slots_for_today(db_session, shop, None, NOW)).slot == st("12:45", "13:00")


async def test_asap_is_first_slot_with_room_else_first_open_slot(db_session, shop, thali):
    await set_shop(db_session, shop, max_orders_per_slot=1)
    await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})

    assert asap(await slots_for_today(db_session, shop, None, NOW)).slot == st("12:45", "13:00")

    # every slot full: ASAP is still the first open slot (it will become a request)
    for v in await slots_for_today(db_session, shop, None, NOW):
        if v.room_for_cart:
            await book(db_session, shop, v.slot, {thali.id: 1})
    first = asap(await slots_for_today(db_session, shop, None, NOW))
    assert (first.slot, first.fill) == (st("12:30", "12:45"), "full")


async def test_asap_skips_stopped_slots(db_session, shop):
    db_session.add(PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=DAY,
                              starts_at=time(12, 30), ends_at=time(12, 45), capacity_override=0))
    await db_session.commit()

    assert asap(await slots_for_today(db_session, shop, None, NOW)).slot == st("12:45", "13:00")


# ── booking ──

async def test_auto_accept_when_slot_has_room(db_session, shop, thali, tea):
    result = await book(db_session, shop, st("12:30", "12:45"), {thali.id: 2, tea.id: 1})
    order = result.order

    assert result.auto_accepted is True
    assert (order.status, order.accept_mode, order.order_number) == (OrderStatus.awaiting_payment, "auto", 1)
    assert aware(order.accepted_at) == NOW
    assert aware(order.payment_expires_at) == NOW + timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
    assert order.request_expires_at is None
    assert aware(order.ready_by) == utc(12, 30)
    assert aware(order.pickup_deadline) == utc(13, 5)      # 12:45 + 20 min grace
    assert aware(order.cancel_deadline) == utc(12, 20)     # 12:30 - 10 min lead
    assert (order.phone_number, order.shop_id) == (PHONE, shop.id)
    assert (order.scheduled_slot_start, order.scheduled_slot_end) == ("12:30", "12:45")
    lines = sorted((i.menu_item_id, i.qty, i.price_at_order_time) for i in await lines_of(db_session, order.id))
    assert lines == sorted([(thali.id, 2, Decimal("80.00")), (tea.id, 1, Decimal("15.00"))])
    actions = (await db_session.execute(select(AuditLog.action).where(AuditLog.order_id == order.id))).scalars().all()
    assert actions == ["placed_auto"]


async def test_order_items_take_price_and_variant_from_the_menu(db_session, factory, shop):
    item = await factory.menu_item(shop, "Coffee", "30.00")
    item.variant = "Large"
    await db_session.commit()

    order = (await book(db_session, shop, st("12:30", "12:45"), {item.id: 1})).order
    [line] = await lines_of(db_session, order.id)

    assert (line.price_at_order_time, line.variant_name) == (Decimal("30.00"), "Large")


async def test_request_when_slot_is_full(db_session, shop, thali):
    await set_shop(db_session, shop, max_orders_per_slot=1)
    await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})

    result = await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1}, phone="919876500002")

    assert result.auto_accepted is False
    order = result.order
    assert (order.status, order.accept_mode, order.accepted_at, order.payment_expires_at) == (
        OrderStatus.pending_vendor, None, None, None)
    assert aware(order.request_expires_at) == NOW + timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)
    assert order.order_number == 2
    actions = (await db_session.execute(select(AuditLog.action).where(AuditLog.order_id == order.id))).scalars().all()
    assert actions == ["placed_request"]


async def test_request_when_auto_accept_paused_even_with_room(db_session, shop, thali):
    await set_shop(db_session, shop, auto_accept_enabled=False)

    result = await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})

    assert (result.auto_accepted, result.order.status) == (False, OrderStatus.pending_vendor)


async def test_item_cap_turns_the_order_into_a_request(db_session, shop, thali, tea):
    views = {v.slot: v for v in await slots_for_today(db_session, shop, {tea.id: 2}, NOW)}
    assert views[st("12:30", "12:45")].room_for_cart is False     # Tea: 1 per slot
    assert views[st("12:30", "12:45")].fill == "available"        # orders still have room

    result = await book(db_session, shop, st("12:30", "12:45"), {tea.id: 2, thali.id: 1})

    assert result.auto_accepted is False


async def test_item_cap_counts_units_already_held(db_session, shop, thali, tea):
    first = await book(db_session, shop, st("12:30", "12:45"), {tea.id: 1})
    second = await book(db_session, shop, st("12:30", "12:45"), {tea.id: 1}, phone="919876500002")
    elsewhere = await book(db_session, shop, st("12:45", "13:00"), {tea.id: 1}, phone="919876500003")

    assert (first.auto_accepted, second.auto_accepted, elsewhere.auto_accepted) == (True, False, True)


async def test_item_slot_override_beats_item_default(db_session, shop, tea):
    db_session.add(ItemSlotOverride(id=uuid.uuid4(), menu_item_id=tea.id, slot_start_time="12:30", override_capacity=3))
    await db_session.commit()

    result = await book(db_session, shop, st("12:30", "12:45"), {tea.id: 3})

    assert result.auto_accepted is True


async def test_manual_accept_may_exceed_limit_and_next_booking_is_a_request(db_session, shop, thali):
    await set_shop(db_session, shop, max_orders_per_slot=1)
    slot = st("12:30", "12:45")
    await book(db_session, shop, slot, {thali.id: 1})
    request = (await book(db_session, shop, slot, {thali.id: 1}, phone="919876500002")).order

    accepted = await transition_order(db_session, request.id, OrderStatus.awaiting_payment,
                                      expected={OrderStatus.pending_vendor}, action="accepted", accept_mode="manual")
    await db_session.commit()
    assert accepted is not None
    assert await holding_in(db_session, shop, slot) == 2      # over the limit of 1, on purpose

    after = await book(db_session, shop, slot, {thali.id: 1}, phone="919876500003")
    view = next(v for v in await slots_for_today(db_session, shop, None, NOW) if v.slot == slot)

    assert after.auto_accepted is False
    assert (view.used, view.fill) == (2, "full")


async def test_bookings_share_one_pickup_slot_row(db_session, shop, thali):
    a = (await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})).order
    b = (await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})).order

    assert a.pickup_slot_id == b.pickup_slot_id
    assert await db_session.scalar(select(func.count(PickupSlot.id))) == 1


async def test_online_closed_is_not_bookable(db_session, shop, thali):
    await set_shop(db_session, shop, is_accepting_orders=False)

    with pytest.raises(NotBookable) as err:
        await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})
    assert err.value.reason == "online_closed"


async def test_campus_pause_makes_every_shop_not_bookable(db_session, shop, thali):
    from app.admin.platform import set_ordering_paused
    await set_ordering_paused(db_session, True)
    await db_session.commit()

    with pytest.raises(NotBookable) as err:
        await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})
    assert err.value.reason == "online_closed"
    assert shop.is_accepting_orders is True          # the shop's own switch is untouched


async def test_stopped_slot_is_not_bookable_even_as_request(db_session, shop, thali):
    db_session.add(PickupSlot(id=uuid.uuid4(), shop_id=shop.id, slot_date=DAY,
                              starts_at=time(12, 30), ends_at=time(12, 45), capacity_override=0))
    await db_session.commit()

    with pytest.raises(NotBookable) as err:
        await book(db_session, shop, st("12:30", "12:45"), {thali.id: 1})
    assert err.value.reason == "slot_stopped"


@pytest.mark.parametrize("slot", [
    st("12:15", "12:30"),   # starts before now + lead
    st("12:20", "12:35"),   # not one of the shop's slots
    st("17:00", "17:15"),   # after closing
])
async def test_slot_must_be_bookable_now(db_session, shop, thali, slot):
    with pytest.raises(NotBookable) as err:
        await book(db_session, shop, slot, {thali.id: 1})
    assert err.value.reason == "not_bookable"
    assert await db_session.scalar(select(func.count(Order.id))) == 0


async def test_cart_must_hold_active_items_of_this_shop(db_session, factory, shop, thali):
    other_shop = await factory.shop("Other")
    foreign = await factory.menu_item(other_shop, "Foreign", "10.00")
    gone = await factory.menu_item(shop, "Gone", "10.00")
    gone.is_active = False
    await db_session.commit()

    for cart in ({}, {thali.id: 0}, {foreign.id: 1}, {gone.id: 1}, {uuid.uuid4(): 1}):
        with pytest.raises(NotBookable) as err:
            await book(db_session, shop, st("12:30", "12:45"), cart)
        assert err.value.reason == "bad_cart"
    assert await db_session.scalar(select(func.count(Order.id))) == 0
