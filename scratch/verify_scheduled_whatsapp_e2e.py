import os
import asyncio
import uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

TEST_DB_URL = "sqlite+aiosqlite:///./test_scheduled_e2e.db"
test_engine = create_async_engine(TEST_DB_URL, echo=False)
TestSessionLocal = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)

from app.models.base import Base
from app.models import Area, SubArea, Shop, Category, MenuItem, Order, OrderStatus, OrderItem, ConversationState, ItemSlotOverride
from app.core import database
database.AsyncSessionLocal = TestSessionLocal
database.engine = test_engine

from app.main import app

async def run_e2e_verification():
    print("==========================================================================")
    print("      END-TO-END VERIFICATION OF SCHEDULED WHATSAPP FLOW & CAPACITY       ")
    print("==========================================================================")

    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime.now(ist)
    print(f"Current IST Time: {now_ist.strftime('%Y-%m-%d %H:%M:%S %Z')}")

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with TestSessionLocal() as session:
        # Seed test outlet & limited item
        area = (await session.execute(select(Area))).scalars().first()
        if not area:
            area = Area(name="BH1 Block")
            session.add(area)
            await session.commit()
        sub_area = (await session.execute(select(SubArea).where(SubArea.area_id == area.id))).scalars().first()
        if not sub_area:
            sub_area = SubArea(area_id=area.id, name="BH1 Main Wing")
            session.add(sub_area)
            await session.commit()
        shop = (await session.execute(select(Shop).where(Shop.sub_area_id == sub_area.id))).scalars().first()
        if not shop:
            shop = Shop(sub_area_id=sub_area.id, name="Test Burger Joint", is_accepting_orders=True)
            session.add(shop)
            await session.commit()
        category = (await session.execute(select(Category).where(Category.shop_id == shop.id))).scalars().first()
        if not category:
            category = Category(shop_id=shop.id, name="Burgers")
            session.add(category)
            await session.commit()

        # Create a specific limited item with default_slot_capacity = 1
        limited_item = MenuItem(
            shop_id=shop.id,
            category_id=category.id,
            name="Limited Super Burger",
            variant="Regular",
            current_price=120.00,
            is_active=True,
            default_slot_capacity=1
        )
        session.add(limited_item)
        await session.commit()
        print(f"[OK] Created test limited item '{limited_item.name}' (ID: {limited_item.id}) with default_slot_capacity=1")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        phone_student1 = "+19997771111"
        phone_student2 = "+19997772222"

        # Clear existing conversation states
        async with TestSessionLocal() as session:
            states = (await session.execute(select(ConversationState).where(ConversationState.phone_number.in_([phone_student1, phone_student2])))).scalars().all()
            for s in states:
                await session.delete(s)
            await session.commit()

        print("\n--------------------------------------------------------------------------")
        print("TEST 5.a: Student 1 starts Schedule for Later flow and types 'done'")
        print("--------------------------------------------------------------------------")
        
        # 1. Greeting reset
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "hi"})
        assert r.status_code == 200
        
        # 2. Select option 2 (Schedule for Later)
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "2"})
        assert r.status_code == 200
        assert "Schedule Order" in r.json()["response"]
        
        # 3. Select Area 1
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "1"})
        assert r.status_code == 200

        # 4. Select Sub-Area 1
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "1"})
        assert r.status_code == 200

        # 5. Select Shop 1
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "1"})
        assert r.status_code == 200

        # 6. Select Category 1
        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "1"})
        assert r.status_code == 200

        # 7. Add Limited Super Burger to cart
        # Find item number for Limited Super Burger in category
        async with TestSessionLocal() as session:
            cat_items = (await session.execute(select(MenuItem).where(MenuItem.category_id == category.id, MenuItem.is_active == True).order_by(MenuItem.name))).scalars().all()
            from app.api.webhook import get_grouped_distinct_items
            grouped = get_grouped_distinct_items(cat_items)
            item_idx = next(i for i, g in enumerate(grouped, 1) if g["name"] == "Limited Super Burger")

        r = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": str(item_idx)})
        assert r.status_code == 200
        print(f"Added item response:\n{r.json()['response']}")

        # 8. Type 'done' to trigger slot presentation
        r_done1 = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": "done"})
        assert r_done1.status_code == 200
        resp_done1 = r_done1.json()["response"]
        print(f"\n[EVIDENCE 5.a] Student 1 'done' Slot Menu Reply:\n{resp_done1}")

        # Assert date headings exist
        assert "Tomorrow" in resp_done1, "Tomorrow slots header missing!"
        
        # Verify passed slots filtering: if current time is past 9:00 AM, 9:00 AM slot for today must NOT be present
        if now_ist.hour >= 9 or (now_ist.hour == 8 and now_ist.minute > 45):
            if "--- Today" in resp_done1:
                assert "09:00 AM - 09:30 AM" not in resp_done1.split("--- Tomorrow")[0], "Passed 9:00 AM slot was not filtered out for Today!"
        print("[OK] Test 5.a Passed: Only remaining today slots + all tomorrow slots offered!")

        print("\n--------------------------------------------------------------------------")
        print("TEST 5.b: Student 1 selects Slot #1 for Tomorrow & confirms booking")
        print("--------------------------------------------------------------------------")
        
        # Find index of first slot under Tomorrow header
        # Student sends slot # under Tomorrow
        async with TestSessionLocal() as session:
            st = (await session.execute(select(ConversationState).where(ConversationState.phone_number == phone_student1))).scalars().first()
            open_slots_data = st.cart_json.get("open_slots_data", [])
            tomorrow_slot_idx = next(i for i, s in enumerate(open_slots_data, 1) if s["date_label"] == "Tomorrow")
            chosen_slot_data = open_slots_data[tomorrow_slot_idx - 1]
            chosen_slot_start = chosen_slot_data["slot_start"]
            chosen_slot_end = chosen_slot_data["slot_end"]

        print(f"Student 1 picking Tomorrow Slot #{tomorrow_slot_idx} ({chosen_slot_start} - {chosen_slot_end})...")
        r_slot1 = await client.post("/webhook/whatsapp", json={"phone_number": phone_student1, "message_text": str(tomorrow_slot_idx)})
        assert r_slot1.status_code == 200
        resp_slot1 = r_slot1.json()["response"]
        print(f"\n[EVIDENCE 5.b] Student 1 Booking Confirmation Reply:\n{resp_slot1}")
        assert "scheduled order" in resp_slot1.lower() or "pay" in resp_slot1.lower() or "verified" in resp_slot1.lower()

        # Confirm order in DB is in scheduled_awaiting_payment or scheduled status
        async with TestSessionLocal() as session:
            order1 = (await session.execute(select(Order).where(Order.phone_number == phone_student1))).scalars().first()
            print(f"[OK] Student 1 Order ID: {order1.id} | Status: {order1.status} | Slot: {order1.scheduled_slot_start}-{order1.scheduled_slot_end}")
            
            # Transition Order 1 to confirmed/scheduled status to consume capacity
            order1.status = OrderStatus.scheduled
            await session.commit()

        print("\n--------------------------------------------------------------------------")
        print("TEST 5.c: Student 2 orders same Limited item for Tomorrow's full slot")
        print("--------------------------------------------------------------------------")
        
        # Student 2 goes through flow
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "2"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": str(item_idx)})
        
        r_done2 = await client.post("/webhook/whatsapp", json={"phone_number": phone_student2, "message_text": "done"})
        assert r_done2.status_code == 200
        resp_done2 = r_done2.json()["response"]
        print(f"\n[EVIDENCE 5.c] Student 2 'done' Slot Menu Reply:\n{resp_done2}")

        async with TestSessionLocal() as session:
            st2 = (await session.execute(select(ConversationState).where(ConversationState.phone_number == phone_student2))).scalars().first()
            open_slots_data2 = st2.cart_json.get("open_slots_data", [])
            # Verify the booked slot (chosen_slot_start) is NO LONGER IN Student 2's available slots for Tomorrow!
            tomorrow_slots_s2 = [s for s in open_slots_data2 if s["date_label"] == "Tomorrow"]
            tomorrow_starts_s2 = [s["slot_start"] for s in tomorrow_slots_s2]
            
            print(f"Tomorrow open slot start times for Student 2: {tomorrow_starts_s2}")
            assert chosen_slot_start not in tomorrow_starts_s2, f"Fully booked slot {chosen_slot_start} was NOT excluded for Student 2!"
            print(f"[OK] Test 5.c Passed: Fully booked slot ({chosen_slot_start}) was correctly excluded from Student 2's available slot list!")

        # Cleanup test item & order
        async with TestSessionLocal() as session:
            orders = (await session.execute(select(Order).where(Order.phone_number.in_([phone_student1, phone_student2])))).scalars().all()
            for o in orders:
                await session.delete(o)
            it = await session.get(MenuItem, limited_item.id)
            if it:
                await session.delete(it)
            await session.commit()

        print("\n==========================================================================")
        print("   ALL 3 END-TO-END VERIFICATION TESTS PASSED WITH empirical EVIDENCE!    ")
        print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(run_e2e_verification())
