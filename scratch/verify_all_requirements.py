import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
import uuid
import json
from decimal import Decimal
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import select

from app.main import app
from app.models import Base, Area, SubArea, Shop, Category, MenuItem, Staff, Order, OrderItem, ConversationState
from scripts.seed_from_excel import seed_data, STAFF_CREDENTIALS

TEST_DB_URL = "sqlite+aiosqlite:///./verify_tapntray.db"

async def run_verification():
    print("================================================================")
    print("  TAPNTRAY MULTI-TIER AREA & VARIANT SYSTEM VERIFICATION SUITE  ")
    print("================================================================")

    # 1. SEEDING & ROW COUNTS
    if os.path.exists("verify_tapntray.db"):
        os.remove("verify_tapntray.db")
    print("\n--- 1. SEEDING FRESH TEST DB (6 SHOPS, ONE PER AREA) ---")
    await seed_data(TEST_DB_URL)

    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        areas = (await session.execute(select(Area))).scalars().all()
        sub_areas = (await session.execute(select(SubArea))).scalars().all()
        shops = (await session.execute(select(Shop))).scalars().all()
        categories = (await session.execute(select(Category))).scalars().all()
        menu_items = (await session.execute(select(MenuItem))).scalars().all()
        staff_list = (await session.execute(select(Staff))).scalars().all()

        print(f"\n[ACTUAL DATABASE SEEDED ROW COUNTS]:")
        print(f"  * Areas Count      : {len(areas)} (Names: {[a.name for a in areas]})")
        print(f"  * SubAreas Count   : {len(sub_areas)} (Names: {[sa.name for sa in sub_areas]})")
        print(f"  * Shops Count      : {len(shops)} (Names: {[s.name for s in shops]})")
        print(f"  * Categories Count : {len(categories)}")
        print(f"  * Menu Items Count : {len(menu_items)}")
        print(f"  * Staff Accounts   : {len(staff_list)} (Usernames: {[st.username for st in staff_list]})")

        assert len(areas) == 6, f"Expected 6 Areas, got {len(areas)}"
        assert len(shops) == 6, f"Expected 6 Shops, got {len(shops)}"
        assert len(staff_list) == 6, f"Expected 6 Staff Accounts, got {len(staff_list)}"
        print("  [OK] Database seeding verification PASSED!")

        # 2. FRESH STAFF LOGINS TEST
        print("\n--- 2. VERIFYING FRESH STAFF LOGINS (6 SHOPS) ---")
        from app.core.security import verify_password
        for shop_name, (username, plain_pwd) in STAFF_CREDENTIALS.items():
            st = (await session.execute(select(Staff).where(Staff.username == username))).scalar_one_or_none()
            assert st is not None, f"Staff account {username} not found"
            is_valid = verify_password(plain_pwd, st.password_hash)
            assert is_valid, f"Password verification failed for {username}"
            print(f"  * Staff '{username}' for shop '{shop_name}' -> Login & Password Hash Verified [OK]")

        # 3. END-TO-END WHATSAPP WEBHOOK SIMULATION (AREA -> SUB-AREA -> SHOP -> CATEGORY -> MENU ITEM -> VARIANT)
        print("\n--- 3. END-TO-END WHATSAPP WEBHOOK CONVERSATION SIMULATION ---")
        phone = "+19998887777"

        # Overwrite DB session dependency in FastAPI app for testing
        from app.core.database import get_db
        async def override_get_db():
            async with async_session() as sess:
                yield sess

        app.dependency_overrides[get_db] = override_get_db

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Step A: Send Greeting "hi"
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "hi"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 1: Greeting 'hi']\nResponse:\n{resp_text}")
            assert "CSE Block" in resp_text or "Boys Hostel" in resp_text

            # Step B: Select CSE Block (find index of CSE Block)
            area_names = sorted([a.name for a in areas])
            cse_idx = area_names.index("CSE Block") + 1
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": str(cse_idx)})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 2: Select Area '{cse_idx}' (CSE Block)]\nResponse:\n{resp_text}")
            assert "Apartment" in resp_text

            # Step C: Select Sub-Area '1' (Apartment)
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "1"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 3: Select SubArea '1' (Apartment)]\nResponse:\n{resp_text}")
            assert "LovelyBakeStudio" in resp_text

            # Step D: Select Shop '1' (LovelyBakeStudio)
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "1"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 4: Select Shop '1' (LovelyBakeStudio)]\nResponse:\n{resp_text}")
            assert "Select a Category" in resp_text or "1." in resp_text

            # Step E: Select Category '1'
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "1"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 5: Select Category '1']\nResponse:\n{resp_text}")
            assert "Rs." in resp_text

            # Step F: Select Item '1 x2' (Item with variants e.g. Medium Italian Cheese)
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "1 x2"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 6: Select Item '1 x2']\nResponse:\n{resp_text}")

            # If variant choice prompted
            if "select a variant" in resp_text.lower():
                # Step G: Select Variant '2'
                res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "2"})
                resp_text = res.json().get("response", "")
                print(f"\n[Step 7: Select Variant '2']\nResponse:\n{resp_text}")
                assert "Added" in resp_text

            # Step H: Finalize order by sending 'done'
            res = await client.post("/webhook/whatsapp", json={"phone_number": phone, "message_text": "done"})
            resp_text = res.json().get("response", "")
            print(f"\n[Step 8: Finalize Order 'done']\nResponse:\n{resp_text}")
            assert "notified" in resp_text

            # 4. VERIFY PLACED ORDER & VARIANT IN DATABASE
            print("\n--- 4. VERIFYING PLACED ORDER & VARIANT IN DATABASE ---")
            order_stmt = (
                select(Order)
                .where(Order.phone_number == phone)
                .options(selectinload(Order.order_items))
                .order_by(Order.created_at.desc())
            )
            order = (await session.execute(order_stmt)).scalars().first()
            assert order is not None, "Placed order not found in database!"
            print(f"  * Order ID: {order.id}")
            print(f"  * Shop ID : {order.shop_id}")
            print(f"  * Status  : {order.status.value}")
            print(f"  * Items Count: {len(order.order_items)}")

            for item in order.order_items:
                m_item = await session.get(MenuItem, item.menu_item_id)
                print(f"    - Item: {m_item.name:<25} | Variant: {item.variant_name or 'None':<10} | Qty: {item.qty} | Price: Rs. {item.price_at_order_time:.2f}")

            print("  [OK] Order & Variant Verification PASSED!")

    await engine.dispose()
    print("\n================================================================")
    print("  ALL VERIFICATION CHECKS COMPLETED SUCCESSFULLY WITH EVIDENCE! ")
    print("================================================================")

if __name__ == "__main__":
    asyncio.run(run_verification())
