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

TEST_DB_URL = "sqlite+aiosqlite:///./verify_full_campus.db"

async def run_suite():
    print("==========================================================================")
    print("  VERIFICATION SUITE: FULL CAMPUS ROLLOUT (ALL 54 SHOPS, ~3,300 ITEMS)   ")
    print("==========================================================================")

    # Reset and seed full dataset into test DB
    if os.path.exists("verify_full_campus.db"):
        os.remove("verify_full_campus.db")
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

        # Query Database Counts to verify full campus seeding
        async with async_session() as session:
            area_cnt = len((await session.execute(select(Area))).scalars().all())
            sub_cnt = len((await session.execute(select(SubArea))).scalars().all())
            shop_cnt = len((await session.execute(select(Shop))).scalars().all())
            cat_cnt = len((await session.execute(select(Category))).scalars().all())
            item_cnt = len((await session.execute(select(MenuItem))).scalars().all())

            print("\n[FULL CAMPUS SEEDED COUNTS IN DATABASE]:")
            print(f"  * Total Areas      : {area_cnt}")
            print(f"  * Total Sub-Areas  : {sub_cnt}")
            print(f"  * Total Shops      : {shop_cnt}")
            print(f"  * Total Categories : {cat_cnt}")
            print(f"  * Total Menu Items : {item_cnt}")

            assert area_cnt == 6, f"Expected 6 Areas, found {area_cnt}"
            assert shop_cnt >= 54, f"Expected >=54 Shops, found {shop_cnt}"
            assert item_cnt > 3000, f"Expected >3000 menu items, found {item_cnt}"

            # Get Area indices for navigation
            areas = (await session.execute(select(Area).where(Area.is_active == True).order_by(Area.name))).scalars().all()
            area_names = [a.name for a in areas]
            unimall_idx = area_names.index("UniMall") + 1
            bh_idx = area_names.index("Boys Hostel") + 1
            hosp_idx = area_names.index("Uni-Hospital") + 1

        # -------------------------------------------------------------------------
        # UNSEEN SHOP 1: Baskin Robbins (UniMall) -> 70-item Sundaes category pagination
        # -------------------------------------------------------------------------
        print("\n--- UNSEEN SHOP 1: BASKIN ROBBINS (70-ITEM CATEGORY PAGINATION TEST) ---")
        phone_br = "+19998881111"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_br, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_br, "message_text": str(unimall_idx)}) # UniMall
        await client.post("/webhook/whatsapp", json={"phone_number": phone_br, "message_text": "1"}) # Unimall
        
        # Select Shop Baskin Robbins
        async with async_session() as session:
            br_shop = (await session.execute(select(Shop).where(Shop.name == "Baskin Robbins"))).scalar_one()
            unimall_sub = (await session.execute(select(SubArea).where(SubArea.name == "Unimall"))).scalar_one()
            shops_in_unimall = (await session.execute(select(Shop).where(Shop.sub_area_id == unimall_sub.id).order_by(Shop.name))).scalars().all()
            br_shop_idx = [s.name for s in shops_in_unimall].index("Baskin Robbins") + 1

        await client.post("/webhook/whatsapp", json={"phone_number": phone_br, "message_text": str(br_shop_idx)})

        # Select Category 1 (Favourite - 70 rows grouped into 10 items with 7 sizes each in Baskin Robbins)
        r_page1 = await client.post("/webhook/whatsapp", json={"phone_number": phone_br, "message_text": "1"})
        resp_p1 = r_page1.json()["response"]
        print(f"\n[Baskin Robbins Category 1] -> Response:\n{resp_p1}")

        assert "[7 sizes]" in resp_p1, "Expected variant grouping showing [7 sizes] for Baskin Robbins items!"
        print("  [OK] BASKIN ROBBINS TEST PASSED: 70 variant rows cleanly grouped into distinct base items with size choices!")

        # -------------------------------------------------------------------------
        # UNSEEN SHOP 2: Hungry Panda (Boys Hostel) -> 45-item Pizza category (No Toppings)
        # -------------------------------------------------------------------------
        print("\n--- UNSEEN SHOP 2: HUNGRY PANDA (45-ITEM PIZZA CATEGORY TEST) ---")
        phone_hp = "+19998882222"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": str(bh_idx)}) # Boys Hostel
        await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": "1"}) # BH1

        async with async_session() as session:
            bh1_sub = (await session.execute(select(SubArea).where(SubArea.name == "BH1"))).scalar_one()
            bh1_shops = (await session.execute(select(Shop).where(Shop.sub_area_id == bh1_sub.id).order_by(Shop.name))).scalars().all()
            hp_idx = [s.name for s in bh1_shops].index("Hungry Panda") + 1

        await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": str(hp_idx)})

        async with async_session() as session:
            hp_shop = (await session.execute(select(Shop).where(Shop.name == "Hungry Panda"))).scalar_one()
            hp_cats = (await session.execute(select(Category).where(Category.shop_id == hp_shop.id).order_by(Category.name))).scalars().all()
            hp_pizza_idx = [c.name for c in hp_cats].index("Pizza") + 1

        r_hp_menu = await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": str(hp_pizza_idx)})
        resp_hp_menu = r_hp_menu.json()["response"]
        print(f"\n[Hungry Panda Pizza Menu Page 1] -> Response:\n{resp_hp_menu}")

        assert "Page 1 of 1" in resp_hp_menu, "Expected Page 1 of 1 for Hungry Panda's 15 distinct pizza items!"

        # Select Item 1 (BBQ Paneer [3 sizes]) -> Bot prompts for variant via Interactive Buttons
        r_hp_sel = await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": "1"})
        resp_hp_sel = r_hp_sel.json()["response"]
        print(f"\n[Select Pizza Item in Hungry Panda] -> Response:\n{resp_hp_sel}")
        assert "select a variant/size" in resp_hp_sel, "Expected interactive variant prompt for BBQ Paneer!"

        # Select Variant 1 (Small)
        r_var = await client.post("/webhook/whatsapp", json={"phone_number": phone_hp, "message_text": "1"})
        resp_var = r_var.json()["response"]
        print(f"\n[Select Variant 1 (Small)] -> Response:\n{resp_var}")
        assert "Added 1 x BBQ Paneer (Small)" in resp_var, "Expected addition of Small variant to cart!"
        assert "Would you like to add a topping" not in resp_var, "Topping prompt should be skipped for shop without toppings!"
        print("  [OK] HUNGRY PANDA TEST PASSED: Interactive button variant selection & topping skip working seamlessly!")

        # -------------------------------------------------------------------------
        # UNSEEN SHOP 3: Chai Sutta Bar (Uni-Hospital) -> Order Placement & DB Verification
        # -------------------------------------------------------------------------
        print("\n--- UNSEEN SHOP 3: CHAI SUTTA BAR (ORDER PLACEMENT & DB RECORD TEST) ---")
        phone_csb = "+19998883333"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": str(hosp_idx)}) # Uni-Hospital
        await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": "1"}) # CC

        async with async_session() as session:
            cc_sub = (await session.execute(select(SubArea).where(SubArea.name == "CC"))).scalar_one()
            cc_shops = (await session.execute(select(Shop).where(Shop.sub_area_id == cc_sub.id).order_by(Shop.name))).scalars().all()
            csb_idx = [s.name for s in cc_shops].index("Chai Sutta Bar") + 1

        await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": str(csb_idx)})

        # Select Category 1
        await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": "1"})
        # Select Item 1
        r_item = await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": "1"})
        print(f"\n[Select Chai Sutta Bar Item 1] -> Response:\n{r_item.json()['response']}")

        # Finalize Order
        r_done = await client.post("/webhook/whatsapp", json={"phone_number": phone_csb, "message_text": "done"})
        print(f"\n[Finalize Order 'done'] -> Response:\n{r_done.json()['response']}")

        # Query Database Order Record
        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_csb).options(selectinload(Order.order_items))
            order = (await session.execute(stmt)).scalars().first()
            assert order is not None, "Order for Chai Sutta Bar was not found in DB!"
            o_item = order.order_items[0]
            m_item = await session.get(MenuItem, o_item.menu_item_id)

            print("\n[VERIFIED DATABASE ORDER RECORD FOR CHAI SUTTA BAR]:")
            print(f"  * Order ID            : {order.id}")
            print(f"  * Shop ID             : {order.shop_id}")
            print(f"  * Item Name           : {m_item.name}")
            print(f"  * Price at Order Time : Rs. {o_item.price_at_order_time:.2f}")

            assert o_item.price_at_order_time > 0, "Price should be greater than 0"
            print("  [OK] CHAI SUTTA BAR TEST PASSED: Full workflow holds up on unseen campus data!")

    await engine.dispose()
    print("\n==========================================================================")
    print("  FULL CAMPUS ROLLOUT VERIFICATION SUITE PASSED ON ALL UNSEEN SHOPS!     ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(run_suite())
