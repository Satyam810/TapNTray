import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
import uuid
from decimal import Decimal
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.main import app
from app.models import Area, SubArea, Shop, Category, MenuItem, Order, OrderItem
from scripts.seed_from_excel import seed_data

TEST_DB_URL = "sqlite+aiosqlite:///./verify_fixes.db"

async def run_verification():
    print("==========================================================================")
    print("  VERIFICATION SUITE: MULTI-VARIANT SELECTION & CATEGORY PAGINATION FIXES  ")
    print("==========================================================================")

    if os.path.exists("verify_fixes.db"):
        os.remove("verify_fixes.db")
    await seed_data(TEST_DB_URL)

    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    # Overwrite DB session dependency in FastAPI app
    from app.core.database import get_db
    async def override_get_db():
        async with async_session() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        
        # =========================================================================
        # TEST 1: MULTI-VARIANT SELECTION FLOW (CHICAGO DELIGHTS -> Caribbean Pizza)
        # =========================================================================
        print("\n--- TEST 1: MULTI-VARIANT SELECTION & DATABASE PERSISTENCE ---")
        phone_var = "+19991112222"

        # 1. Greeting
        r1 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "hi"})
        print(f"\n[1. Greeting 'hi'] -> Response snippet:\n{r1.json()['response'][:150]}...")

        # 2. Select UniMall (Area index)
        async with async_session() as session:
            areas = (await session.execute(select(Area).where(Area.is_active == True).order_by(Area.name))).scalars().all()
            area_names = [a.name for a in areas]
            unimall_idx = area_names.index("UniMall") + 1
            gh_idx = area_names.index("Girls Hostel") + 1

        r2 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": str(unimall_idx)})
        print(f"\n[2. Select Area '{unimall_idx}' (UniMall)] -> Response snippet:\n{r2.json()['response'][:150]}...")

        # 3. Select SubArea '1' (Unimall)
        r3 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "1"})
        print(f"\n[3. Select SubArea '1' (Unimall)] -> Response:\n{r3.json()['response']}")

        # 4. Select Shop '1' (CHICAGO DELIGHTS)
        r4 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "1"})
        print(f"\n[4. Select Shop '1' (CHICAGO DELIGHTS)] -> Response:\n{r4.json()['response']}")

        # 5. Select Category '14' (Simple Veg Pizza)
        r5 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "14"})
        print(f"\n[5. Select Category '14' (Simple Veg Pizza)] -> Response snippet:\n{r5.json()['response'][:200]}...")

        # 6. Select Item '1 x2' (Caribbean Pizza / Item with 4 size variants)
        r6 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "1 x2"})
        resp6 = r6.json()["response"]
        print(f"\n[6. Select Item '1 x2'] -> Bot Prompt Response:\n{resp6}")

        assert "select a variant" in resp6.lower(), "Expected bot to prompt for variant selection!"
        assert "1. Regular" in resp6, "Expected variant choices to include Regular!"
        assert "3. Large" in resp6, "Expected variant choices to include Large!"

        # 7. Select Variant '3' (Large - Rs. 577.00)
        r7 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "3"})
        resp7 = r7.json()["response"]
        print(f"\n[7. Select Variant '3' (Large)] -> Response:\n{resp7}")
        assert "Added 2 x" in resp7, "Expected confirmation of item added!"

        # 8. Finalize Order 'done'
        r8 = await client.post("/webhook/whatsapp", json={"phone_number": phone_var, "message_text": "done"})
        print(f"\n[8. Finalize Order 'done'] -> Response:\n{r8.json()['response']}")

        # 9. Verify Order & Variant recorded in DB
        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_var).options(selectinload(Order.order_items))
            order = (await session.execute(stmt)).scalars().first()
            assert order is not None, "Order was not found in database!"
            assert len(order.order_items) == 1, "Expected 1 order item"
            o_item = order.order_items[0]
            m_item = await session.get(MenuItem, o_item.menu_item_id)

            print("\n[VERIFIED DATABASE ORDER RECORD]:")
            print(f"  * Order ID            : {order.id}")
            print(f"  * Item Name           : {m_item.name}")
            print(f"  * Recorded Variant    : {o_item.variant_name}")
            print(f"  * Price at Order Time : Rs. {o_item.price_at_order_time:.2f}")
            print(f"  * Quantity            : {o_item.qty}")

            assert o_item.variant_name == "Large", f"Expected variant 'Large', got '{o_item.variant_name}'"
            assert o_item.price_at_order_time == Decimal("577.00"), f"Expected price 577.00, got {o_item.price_at_order_time}"
            print("  [OK] MULTI-VARIANT SELECTION & DB PERSISTENCE TEST PASSED!")

        # =========================================================================
        # TEST 2: LARGE CATEGORY PAGINATION (Kitchen Ette -> General: 119 items)
        # =========================================================================
        print("\n--- TEST 2: LARGE CATEGORY PAGINATION (OVERSIZED CATEGORIES) ---")
        phone_pag = "+19993334444"

        # 1. Reset to Welcome
        await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "hi"})
        # 2. Select Girls Hostel Area
        await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": str(gh_idx)})
        # 3. Select SubArea GH2
        await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "1"})
        # 4. Select Shop Kitchen Ette
        await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "1"})

        # 5. Select Category 1 (General - 119 items > 15)
        r_cat = await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "1"})
        resp_p1 = r_cat.json()["response"]
        print(f"\n[Page 1 Output (Kitchen Ette - General 119 items)]:\n{resp_p1}")

        assert "Page 1 of 8" in resp_p1, "Expected Page 1 of 8 header!"
        assert "Reply 'next' or 'n' for more" in resp_p1, "Expected pagination footer!"

        # 6. Send 'next' -> View Page 2
        r_next = await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "next"})
        resp_p2 = r_next.json()["response"]
        print(f"\n[Page 2 Output after replying 'next']:\n{resp_p2}")

        assert "Page 2 of 8" in resp_p2, "Expected Page 2 of 8 header!"

        # 7. Send 'n' -> View Page 3
        r_next2 = await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "n"})
        resp_p3 = r_next2.json()["response"]
        print(f"\n[Page 3 Output after replying 'n']:\n{resp_p3}")

        assert "Page 3 of 8" in resp_p3, "Expected Page 3 of 8 header!"

        # 8. Send 'p' -> Return to Page 2
        r_prev = await client.post("/webhook/whatsapp", json={"phone_number": phone_pag, "message_text": "p"})
        resp_prev = r_prev.json()["response"]
        print(f"\n[Page 2 Output after replying 'p']:\n{resp_prev}")

        assert "Page 2 of 8" in resp_prev, "Expected Page 2 of 8 after previous command!"

        print("  [OK] LARGE CATEGORY PAGINATION TEST PASSED!")

    await engine.dispose()
    print("\n==========================================================================")
    print("  ALL REQUESTED FIXES & VERIFICATION TESTS PASSED WITH EMPIRICAL EVIDENCE!")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(run_verification())
