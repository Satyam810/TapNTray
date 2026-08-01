import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models import (
    Base, Area, SubArea, Shop, Category, MenuItem, Order, OrderStatus, OrderItem,
    ConversationState, ItemSlotOverride
)
from app.api.webhook import get_open_slots_for_cart, find_nearest_open_slot, parse_time_to_minutes

TEST_DB_URL = "sqlite+aiosqlite:///./test_tapntray.db"

async def verify_stage2():
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    print("==========================================================================")
    print("        VERIFYING STAGE 2: SCHEDULING ENTRY POINT & CAPACITY ENGINE        ")
    print("==========================================================================")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        # Seed test data
        area = Area(name=f"Test Area {uuid.uuid4().hex[:6]}", is_active=True)
        session.add(area)
        await session.flush()

        sub_area = SubArea(area_id=area.id, name="Test SubArea", is_active=True)
        session.add(sub_area)
        await session.flush()

        shop = Shop(sub_area_id=sub_area.id, name="Test Bakery", is_active=True, is_accepting_orders=True)
        session.add(shop)
        await session.flush()

        category = Category(shop_id=shop.id, name="Snacks", is_active=True)
        session.add(category)
        await session.flush()

        # Item 1: Unlimited capacity
        item_unlimited = MenuItem(
            shop_id=shop.id, category_id=category.id, name="Samosa",
            current_price=Decimal("20.00"), default_slot_capacity=None
        )
        # Item 2: Limited capacity (2 per slot)
        item_limited = MenuItem(
            shop_id=shop.id, category_id=category.id, name="Limited Patty",
            current_price=Decimal("30.00"), default_slot_capacity=2
        )
        session.add_all([item_unlimited, item_limited])
        await session.flush()

        # Test 1: Time parsing & custom time matching
        print("\n--- 1. Time Parsing & Nearest Slot Match ---")
        t1 = parse_time_to_minutes("1:15")
        t2 = parse_time_to_minutes("13:15")
        print(f"  * '1:15' parsed: {t1} mins | '13:15' parsed: {t2} mins")
        assert t1 == 795 and t2 == 795, "Time parsing failed"

        open_sample = [("12:00", "12:30"), ("13:00", "13:30"), ("14:00", "14:30")]
        matched = find_nearest_open_slot("1:15", open_sample)
        print(f"  * Matched '1:15' against open slots {open_sample} -> {matched}")
        assert matched == ("13:00", "13:30"), "Nearest slot matching failed"
        print("  [OK] Time parsing and nearest slot matching passed!")

        # Test 2: Capacity check before bookings
        print("\n--- 2. Slot Capacity Calculation (Before Bookings) ---")
        tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
        cart_test = {
            "1": {"menu_item_id": str(item_limited.id), "name": item_limited.name, "price": 30.0, "qty": 2}
        }

        slots_before = await get_open_slots_for_cart(session, shop.id, cart_test, target_date=tomorrow)
        print(f"  * Open slots for 2x Limited Patty (tomorrow): {len(slots_before)} slots open.")
        assert len(slots_before) == 16, "Expected all 16 slots open tomorrow before bookings"

        # Create 1 order for 2x Limited Patty in slot 13:00 - 13:30
        start_dt = datetime.combine(tomorrow, datetime.min.time(), tzinfo=timezone.utc)
        order1 = Order(
            student_reg_no="REG123", phone_number="+19998887777", shop_id=shop.id,
            status=OrderStatus.scheduled, scheduled_date=start_dt,
            scheduled_slot_start="13:00", scheduled_slot_end="13:30", checkout_amount=Decimal("60.00")
        )
        session.add(order1)
        await session.flush()

        oi1 = OrderItem(order_id=order1.id, menu_item_id=item_limited.id, qty=2, price_at_order_time=Decimal("30.00"))
        session.add(oi1)
        await session.commit()

        # Test 3: Capacity enforcement after booking 2/2 items
        print("\n--- 3. Slot Capacity Enforcement (After Full Booking) ---")
        slots_after = await get_open_slots_for_cart(session, shop.id, cart_test, target_date=tomorrow)
        print(f"  * Open slots for another 1x Limited Patty: {len(slots_after)} slots open.")
        assert len(slots_after) == 15, "Expected 15 slots open (13:00 slot should be full)"
        slot_starts = [s[0] for s in slots_after]
        assert "13:00" not in slot_starts, "Slot 13:00 should be excluded as capacity (2/2) is reached!"
        print("  [OK] Capacity enforcement correctly blocked full slot (13:00)!")

        # Test 4: Item Slot Override
        print("\n--- 4. Per-Slot Capacity Override Test ---")
        override = ItemSlotOverride(menu_item_id=item_limited.id, slot_start_time="13:00", override_capacity=5)
        session.add(override)
        await session.commit()

        slots_with_override = await get_open_slots_for_cart(session, shop.id, cart_test, target_date=tomorrow)
        slot_starts_override = [s[0] for s in slots_with_override]
        print(f"  * After adding override_capacity=5 for slot 13:00, is 13:00 open? {'13:00' in slot_starts_override}")
        assert "13:00" in slot_starts_override, "Slot 13:00 should re-open when override capacity increases limit!"
        print("  [OK] Per-slot capacity override verified successfully!")

    await engine.dispose()
    print("\n==========================================================================")
    print("      STAGE 2 VERIFICATION COMPLETED - ALL CAPACITY TESTS PASSED!          ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(verify_stage2())
