import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from decimal import Decimal
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.main import app
from app.models import Area, SubArea, Shop, Category, MenuItem, Order, OrderItem
from scripts.seed_from_excel import seed_data

TEST_DB_URL = "sqlite+aiosqlite:///./verify_toppings.db"

async def run_suite():
    print("==========================================================================")
    print("  VERIFICATION SUITE: PIZZA REAL-TOPPINGS ADD-ON FLOW (2 LINE ITEMS)     ")
    print("==========================================================================")

    # Reset and seed database
    if os.path.exists("verify_toppings.db"):
        os.remove("verify_toppings.db")
    await seed_data(TEST_DB_URL)

    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    from app.core.database import get_db
    async def override_get_db():
        async with async_session() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:

        # Get Area indices
        async with async_session() as session:
            areas = (await session.execute(select(Area).where(Area.is_active == True).order_by(Area.name))).scalars().all()
            area_names = [a.name for a in areas]
            bh_idx = area_names.index("Boys Hostel") + 1
            unimall_idx = area_names.index("UniMall") + 1

        # -------------------------------------------------------------------------
        # TEST A: PIZZA + TOPPING COMBINATION (Pakka Adda -> Extra Cheese Selected)
        # -------------------------------------------------------------------------
        print("\n--- TEST A: PIZZA + TOPPING COMBINATION (2 DISTINCT LINE ITEMS) ---")
        phone_combo = "+19997771111"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": str(bh_idx)}) # Boys Hostel
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # BH1
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # Pakka Adda
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "3"}) # Pizza Category

        # Select Item 1 (Fully Loaded Veg Pizza - single size Rs 150.00)
        r_pizza = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"})
        resp_topping_prompt = r_pizza.json()["response"]
        print(f"\n[Select Pizza Item] -> Bot Topping Prompt:\n{resp_topping_prompt}")

        assert "Would you like to add a topping to your Fully Loaded Veg Pizza? (Optional)" in resp_topping_prompt, "Expected Topping Prompt!"
        assert "Extra Cheese" in resp_topping_prompt, "Expected real shop topping Extra Cheese in prompt!"
        assert "None / Skip" in resp_topping_prompt, "Expected None / Skip option in prompt!"

        # Select Topping 1 (Extra Cheese - Rs. 20.00)
        r_topping_sel = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"})
        resp_added = r_topping_sel.json()["response"]
        print(f"\n[Select Topping 1 (Extra Cheese)] -> Bot Response:\n{resp_added}")

        assert "Added 1 x Fully Loaded Veg Pizza at Rs. 150.00 and 1 x Extra Cheese at Rs. 20.00 to your cart." in resp_added, "Expected confirmation for BOTH pizza and topping!"

        # Finalize Order
        r_done = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "done"})
        print(f"\n[Finalize Order 'done'] -> Bot Response:\n{r_done.json()['response']}")

        # Query Database Order Record
        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_combo).options(selectinload(Order.order_items))
            order = (await session.execute(stmt)).scalars().first()
            assert order is not None, "Order not found in DB!"
            assert len(order.order_items) == 2, f"Expected 2 order items, found {len(order.order_items)}"

            items_by_name = {}
            for item in order.order_items:
                m_item = await session.get(MenuItem, item.menu_item_id)
                items_by_name[m_item.name] = (item.price_at_order_time, item.qty)

            print("\n[VERIFIED DATABASE ORDER RECORD FOR PIZZA + TOPPING COMBINATION]:")
            print(f"  * Order ID              : {order.id}")
            print(f"  * Total Line Items in DB : {len(order.order_items)}")
            for name, (price, qty) in items_by_name.items():
                print(f"    - Line Item: {name:<25} | Price: Rs. {price:.2f} | Qty: {qty}")

            assert "Fully Loaded Veg Pizza" in items_by_name, "Fully Loaded Veg Pizza missing from DB!"
            assert items_by_name["Fully Loaded Veg Pizza"][0] == Decimal("150.00"), "Pizza price mismatch!"
            assert "Extra Cheese" in items_by_name, "Extra Cheese topping missing from DB!"
            assert items_by_name["Extra Cheese"][0] == Decimal("20.00"), "Topping price mismatch!"
            print("  [OK] TEST A PASSED: Pizza + Topping combo saved as two correctly-priced line items in DB!")

        # -------------------------------------------------------------------------
        # TEST B: PIZZA ITEM WITH TOPPING SKIPPED (Pakka Adda -> None / Skip)
        # -------------------------------------------------------------------------
        print("\n--- TEST B: PIZZA ITEM WITH TOPPING SKIPPED ---")
        phone_skip = "+19997772222"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": str(bh_idx)})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "3"}) # Pizza Category

        # Select Item 1 (Fully Loaded Veg Pizza)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "1"})
        
        # Select Option 5 (None / Skip)
        r_skip = await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "5"})
        resp_skip = r_skip.json()["response"]
        print(f"\n[Select 'None / Skip'] -> Bot Response:\n{resp_skip}")

        assert "Added 1 x Fully Loaded Veg Pizza at Rs. 150.00 to your cart." in resp_skip, "Expected pizza alone in cart!"
        assert "Extra Cheese" not in resp_skip, "Topping should not be added when skipped!"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_skip, "message_text": "done"})

        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_skip).options(selectinload(Order.order_items))
            order_b = (await session.execute(stmt)).scalars().first()
            assert len(order_b.order_items) == 1, "Expected 1 order item in DB when topping skipped!"
            m_item_b = await session.get(MenuItem, order_b.order_items[0].menu_item_id)
            assert m_item_b.name == "Fully Loaded Veg Pizza", "Expected Fully Loaded Veg Pizza"
            print("  [OK] TEST B PASSED: Skipped topping correctly added pizza alone as 1 line item!")

        # -------------------------------------------------------------------------
        # TEST C: PIZZA ITEM IN SHOP WITHOUT TOPPING CATEGORY (CHICAGO DELIGHTS)
        # -------------------------------------------------------------------------
        print("\n--- TEST C: PIZZA ITEM IN SHOP WITHOUT TOPPINGS CATEGORY ---")
        phone_no_t = "+19997773333"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": str(unimall_idx)})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "1"}) # CHICAGO DELIGHTS
        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "14"}) # Simple Veg Pizza

        # Select Item 1 (Caribbean Pizza - 4 variants)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "1"})
        # Select Size 3 (Large - Rs. 577.00)
        r_no_t = await client.post("/webhook/whatsapp", json={"phone_number": phone_no_t, "message_text": "3"})
        resp_no_t = r_no_t.json()["response"]
        print(f"\n[Select Size 3 (Large) in CHICAGO DELIGHTS] -> Response:\n{resp_no_t}")

        assert "Added 1 x Caribbean Pizza (Large) at Rs. 577.00 to your cart." in resp_no_t, "Expected direct addition to cart!"
        assert "Would you like to add a topping" not in resp_no_t, "Topping prompt should be skipped for shop without toppings!"
        print("  [OK] TEST C PASSED: Shop without toppings skipped topping prompt and added pizza directly!")

        # -------------------------------------------------------------------------
        # TEST D: DIRECT BROWSING OF STANDALONE TOPPINGS CATEGORY
        # -------------------------------------------------------------------------
        print("\n--- TEST D: DIRECT BROWSING OF STANDALONE TOPPINGS CATEGORY ---")
        phone_direct = "+19997774444"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": str(bh_idx)})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": "1"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": "6"}) # Toppings Category

        # Select Item 1 (Extra Cheese - Rs. 20.00)
        r_direct = await client.post("/webhook/whatsapp", json={"phone_number": phone_direct, "message_text": "1"})
        resp_direct = r_direct.json()["response"]
        print(f"\n[Select Standalone Topping Item] -> Response:\n{resp_direct}")

        assert "Added 1 x Extra Cheese at Rs. 20.00 to your cart." in resp_direct, "Expected direct standalone topping addition!"
        print("  [OK] TEST D PASSED: Standalone Toppings category browsable & orderable independently!")

    await engine.dispose()
    print("\n==========================================================================")
    print("  ALL PIZZA TOPPINGS ADD-ON VERIFICATION TESTS PASSED WITH DB EVIDENCE!   ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(run_suite())
