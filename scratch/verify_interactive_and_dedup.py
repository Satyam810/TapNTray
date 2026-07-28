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
from app.api.webhook import parse_whatsapp_payload
from scripts.seed_from_excel import seed_data

TEST_DB_URL = "sqlite+aiosqlite:///./verify_interactive.db"

async def run_suite():
    print("==========================================================================")
    print("  VERIFICATION SUITE: INTERACTIVE BUTTONS, LISTS, & VARIANT DEDUPLICATION ")
    print("==========================================================================")

    # -------------------------------------------------------------------------
    # TEST A: PAYLOAD PARSING FOR BUTTON_REPLY vs LIST_REPLY (META CLOUD API SHAPES)
    # -------------------------------------------------------------------------
    print("\n--- TEST A: META CLOUD API INTERACTIVE PAYLOAD PARSER VERIFICATION ---")
    
    # 1. Meta Button Reply Payload Shape
    button_payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": "19998887777",
                        "type": "interactive",
                        "interactive": {
                            "type": "button_reply",
                            "button_reply": {
                                "id": "2",
                                "title": "2. Medium - Rs. 213"
                            }
                        }
                    }]
                }
            }]
        }]
    }
    phone_b, text_b = parse_whatsapp_payload(button_payload)
    print(f"  * Button Reply Payload -> Extracted Phone: {phone_b}, Text/ID: '{text_b}'")
    assert "19998887777" in phone_b, "Failed to extract phone from button_reply payload!"
    assert text_b == "2", f"Expected extracted button ID '2', got '{text_b}'"

    # 2. Meta List Reply Payload Shape
    list_payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": "19998887777",
                        "type": "interactive",
                        "interactive": {
                            "type": "list_reply",
                            "list_reply": {
                                "id": "3",
                                "title": "Large",
                                "description": "Rs. 364.00"
                            }
                        }
                    }]
                }
            }]
        }]
    }
    phone_l, text_l = parse_whatsapp_payload(list_payload)
    print(f"  * List Reply Payload   -> Extracted Phone: {phone_l}, Text/ID: '{text_l}'")
    assert "19998887777" in phone_l, "Failed to extract phone from list_reply payload!"
    assert text_l == "3", f"Expected extracted list ID '3', got '{text_l}'"
    print("  [OK] TEST A PASSED: Meta Cloud API Button and List reply payloads correctly parsed!")

    # Setup database
    if os.path.exists("verify_interactive.db"):
        os.remove("verify_interactive.db")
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
        # TEST B: VARIANT DEDUPLICATION (Pakka Adda -> Extra Veggies)
        # -------------------------------------------------------------------------
        print("\n--- TEST B: VARIANT DEDUPLICATION & REDUNDANT PROMPT REMOVAL ---")
        phone_dedup = "+19991110000"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": str(bh_idx)}) # Boys Hostel
        await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": "1"}) # BH1
        await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": "1"}) # Pakka Adda
        
        # Category selection for Pakka Adda (Category 6 = Toppings)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": "6"})

        # Select Item 2 (Extra Veggies - has 2 identical 'Standard' rows in database)
        r_item = await client.post("/webhook/whatsapp", json={"phone_number": phone_dedup, "message_text": "2"})
        resp_item = r_item.json()["response"]
        print(f"\n[Select Item 2 (Extra Veggies)] -> Bot Response:\n{resp_item}")

        assert "Added 1 x Extra Veggies" in resp_item, "Expected item to be auto-added without variant prompt!"
        assert "Please select a variant" not in resp_item, "Variant prompt should be skipped for duplicate variants!"
        print("  [OK] TEST B PASSED: Duplicate variants deduplicated & auto-added cleanly!")

        # -------------------------------------------------------------------------
        # TEST C: NATIVE INTERACTIVE BUTTON-BASED SELECTION (3 Variants)
        # -------------------------------------------------------------------------
        print("\n--- TEST C: NATIVE INTERACTIVE BUTTON VARIANT SELECTION (3 VARIANTS) ---")
        phone_btn = "+19992220000"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": str(unimall_idx)}) # UniMall
        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "1"}) # Unimall
        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "1"}) # CHICAGO DELIGHTS
        
        # Select Category 15 (Single Veg Pizza - items have 3 variants: Regular, Medium, Large)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "15"})

        # Select Item 1 (Onion - 3 variants: Regular, Medium, Large)
        r_btn_prompt = await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "1"})
        resp_btn = r_btn_prompt.json()["response"]
        print(f"\n[Select Capsicum Pizza (3 variants)] -> Interactive Button Prompt:\n{resp_btn}")

        assert "Please select a variant/size for Capsicum:" in resp_btn, "Expected variant prompt for Capsicum pizza!"

        # Send Meta Button Reply Payload (User clicked Button 2 = Medium - Rs. 213.00)
        button_reply_payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{
                            "from": phone_btn.lstrip("+"),
                            "type": "interactive",
                            "interactive": {
                                "type": "button_reply",
                                "button_reply": {
                                    "id": "2",
                                    "title": "2. Medium - Rs. 213"
                                }
                            }
                        }]
                    }
                }]
            }]
        }
        r_btn_selected = await client.post("/webhook/whatsapp", json=button_reply_payload)
        resp_btn_sel = r_btn_selected.json()["response"]
        print(f"\n[Send Meta button_reply payload for '2' (Medium)] -> Response:\n{resp_btn_sel}")
        assert "Added 1 x Capsicum (Medium)" in resp_btn_sel, "Expected cart confirmation for Medium variant!"

        # Finalize order
        await client.post("/webhook/whatsapp", json={"phone_number": phone_btn, "message_text": "done"})

        # Query Database Order Record for Button Test
        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_btn).options(selectinload(Order.order_items))
            order_c = (await session.execute(stmt)).scalars().first()
            assert order_c is not None, "Order for Button Test was not found in DB!"
            o_item_c = order_c.order_items[0]
            m_item_c = await session.get(MenuItem, o_item_c.menu_item_id)

            print("\n[VERIFIED DATABASE ORDER RECORD FOR BUTTON-BASED SELECTION]:")
            print(f"  * Order ID            : {order_c.id}")
            print(f"  * Item Name           : {m_item_c.name}")
            print(f"  * Saved Variant Name  : {o_item_c.variant_name}")
            print(f"  * Price at Order Time : Rs. {o_item_c.price_at_order_time:.2f}")

            assert o_item_c.variant_name == "Medium", f"Expected 'Medium', got '{o_item_c.variant_name}'"
            assert o_item_c.price_at_order_time == Decimal("213.00"), f"Expected 213.00, got {o_item_c.price_at_order_time}"
            print("  [OK] TEST C PASSED: Meta Cloud API button_reply correctly processed & saved to DB!")

        # -------------------------------------------------------------------------
        # TEST D: NATIVE INTERACTIVE LIST-BASED SELECTION (4 VARIANTS)
        # -------------------------------------------------------------------------
        print("\n--- TEST D: NATIVE INTERACTIVE LIST VARIANT SELECTION (4 VARIANTS) ---")
        phone_list = "+19994440000"

        await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": str(unimall_idx)}) # UniMall
        await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "1"}) # Unimall
        await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "1"}) # CHICAGO DELIGHTS
        
        # Select Category 14 (Simple Veg Pizza - items have 4 variants: Regular, Medium, Large, Extra Large)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "14"})

        # Select Item 1 (Caribbean Pizza - 4 variants)
        r_pizza = await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "1"})
        resp_list_prompt = r_pizza.json()["response"]
        print(f"\n[Select Caribbean Pizza (4 variants)] -> Interactive List Prompt:\n{resp_list_prompt}")

        assert "Please select a variant/size for Caribbean Pizza:" in resp_list_prompt, "Expected variant prompt!"

        # Send Meta List Reply Payload (User selected Option 3 = Large)
        list_reply_payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{
                            "from": phone_list.lstrip("+"),
                            "type": "interactive",
                            "interactive": {
                                "type": "list_reply",
                                "list_reply": {
                                    "id": "3",
                                    "title": "3. Large",
                                    "description": "Rs. 577.00"
                                }
                            }
                        }]
                    }
                }]
            }]
        }
        r_selected = await client.post("/webhook/whatsapp", json=list_reply_payload)
        resp_selected = r_selected.json()["response"]
        print(f"\n[Send Meta list_reply payload for '3' (Large)] -> Response:\n{resp_selected}")
        assert "Added 1 x Caribbean Pizza (Large)" in resp_selected, "Expected cart confirmation for Large variant!"

        # Finalize order
        r_done = await client.post("/webhook/whatsapp", json={"phone_number": phone_list, "message_text": "done"})
        print(f"\n[Finalize Order 'done'] -> Response:\n{r_done.json()['response']}")

        # Query Database Order Record for List Test
        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_list).options(selectinload(Order.order_items))
            order = (await session.execute(stmt)).scalars().first()
            assert order is not None, "Order was not found in DB!"
            assert len(order.order_items) == 1, "Expected 1 order item"
            o_item = order.order_items[0]
            m_item = await session.get(MenuItem, o_item.menu_item_id)

            print("\n[VERIFIED DATABASE ORDER RECORD FOR LIST-BASED SELECTION]:")
            print(f"  * Order ID            : {order.id}")
            print(f"  * Item Name           : {m_item.name}")
            print(f"  * Saved Variant Name  : {o_item.variant_name}")
            print(f"  * Price at Order Time : Rs. {o_item.price_at_order_time:.2f}")

            assert o_item.variant_name == "Large", f"Expected 'Large', got '{o_item.variant_name}'"
            assert o_item.price_at_order_time == Decimal("577.00"), f"Expected 577.00, got {o_item.price_at_order_time}"
            print("  [OK] TEST D PASSED: Meta Cloud API list_reply correctly processed & saved to DB!")

    await engine.dispose()
    print("\n==========================================================================")
    print("  ALL INTERACTIVE & DEDUPLICATION VERIFICATION TESTS PASSED WITH EVIDENCE! ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(run_suite())
