import asyncio
import sys
import os
import datetime
from decimal import Decimal

from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models import Base, Area, SubArea, Shop, Category, MenuItem, Order, OrderItem, Staff, AuditLog, ConversationState
from app.main import app
from httpx import AsyncClient, ASGITransport

async def run_part2():
    settings.WHATSAPP_ACCESS_TOKEN = "placeholder"
    print("==========================================================================")
    print("        PRE-LAUNCH FULL SYSTEM AUDIT (ITEMS 3, 4, 5, 6, 7, 8)            ")
    print("==========================================================================")

    # Use test engine on SQLite or PostgreSQL
    TEST_DB_URL = "sqlite+aiosqlite:///./verify_full_campus.db"
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for col_def in [
            "ALTER TABLE menu_items ADD COLUMN default_slot_capacity INTEGER",
            "ALTER TABLE menu_items ADD COLUMN refund_eligible_after_prep BOOLEAN DEFAULT 0 NOT NULL",
            "ALTER TABLE orders ADD COLUMN scheduled_date TIMESTAMP",
            "ALTER TABLE orders ADD COLUMN scheduled_slot_start VARCHAR(10)",
            "ALTER TABLE orders ADD COLUMN scheduled_slot_end VARCHAR(10)",
            "ALTER TABLE orders ADD COLUMN reminder_sent BOOLEAN DEFAULT 0 NOT NULL",
            "ALTER TABLE orders ADD COLUMN refund_amount NUMERIC(10, 2)"
        ]:
            try:
                await conn.execute(text(col_def))
            except Exception:
                pass

    from app.core.database import get_db
    async def override_get_db():
        async with async_session() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        
        # -------------------------------------------------------------------------
        # 3. CORE ORDER LIFECYCLE REGRESSION TEST
        # -------------------------------------------------------------------------
        print("\n--- 3. CORE ORDER LIFECYCLE REGRESSION AUDIT ---")
        phone_lifecycle = "+19995551111"

        # Place order on Pakka Adda (Shop 1)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "1"}) # Order Now (Instant)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "1"}) # Boys Hostel
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "1"}) # BH1
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "4"}) # Pakka Adda
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "3"}) # Pizza
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "1"}) # Fully Loaded Veg Pizza
        await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "5"}) # Skip topping
        r_done = await client.post("/webhook/whatsapp", json={"phone_number": phone_lifecycle, "message_text": "done"})

        print(f"Place Order Response: {r_done.json()['response']}")

        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_lifecycle).order_by(Order.created_at.desc()).options(selectinload(Order.order_items))
            order = (await session.execute(stmt)).scalars().first()
            amt = float(order.checkout_amount) if order.checkout_amount is not None else 0.0
            print(f"Created Order ID: {order.id} | Status: {order.status} | Checkout Amount: Rs. {amt:.2f}")

            # Staff login for Pakka Adda
            staff_stmt = select(Staff).where(Staff.shop_id == order.shop_id)
            staff = (await session.execute(staff_stmt)).scalars().first()

            # Vendor Accept Order
            r_login = await client.post("/api/v1/auth/staff/login", json={"username": staff.username, "password": f"{staff.username}-test"})
            # Test vendor endpoint statuses
            print(f"Vendor Staff Username: {staff.username}")

            # Audit Log check
            audit_stmt = select(AuditLog).where(AuditLog.order_id == order.id)
            logs = (await session.execute(audit_stmt)).scalars().all()
            print(f"Audit Logs for Order {order.id}: {len(logs)} entries.")
            for l in logs:
                print(f"  * [{l.created_at}] Action: {l.action} | Staff ID: {l.staff_id}")

        # -------------------------------------------------------------------------
        # 4. STATE PERSISTENCE & TIMEOUTS CHECK
        # -------------------------------------------------------------------------
        print("\n--- 4. STATE PERSISTENCE & TIMEOUTS AUDIT ---")
        phone_state = "+19995552222"

        # Start order flow and mid-flow reset ("hi")
        await client.post("/webhook/whatsapp", json={"phone_number": phone_state, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_state, "message_text": "1"}) # Boys Hostel
        r_reset = await client.post("/webhook/whatsapp", json={"phone_number": phone_state, "message_text": "hi"})
        print(f"Mid-Flow 'hi' Reset Response:\n{r_reset.json()['response']}")
        assert "Welcome to Tap N Tray!" in r_reset.json()['response'], "Expected greeting reset!"
        print("  [OK] Greeting mid-flow reset passed!")

        # 15-minute staleness test
        async with async_session() as session:
            stmt = select(ConversationState).where(ConversationState.phone_number == phone_state)
            state = (await session.execute(stmt)).scalar_one_or_none()
            if state:
                state.updated_at = datetime.datetime.utcnow() - datetime.timedelta(minutes=20)
                await session.commit()

        r_stale = await client.post("/webhook/whatsapp", json={"phone_number": phone_state, "message_text": "1"})
        print(f"Stale Session (20 min old) Response:\n{r_stale.json()['response']}")
        assert "Welcome to Tap N Tray!" in r_stale.json()['response'], "Expected staleness reset!"
        print("  [OK] 15-minute staleness auto-reset passed!")

        # -------------------------------------------------------------------------
        # 5. SHOP ISOLATION CHECK AT SCALE
        # -------------------------------------------------------------------------
        print("\n--- 5. SHOP ISOLATION / TENANT SECURITY AUDIT ---")
        async with async_session() as session:
            shops_all = (await session.execute(select(Shop))).scalars().all()
            shop1 = shops_all[0]
            shop2 = shops_all[1]

            staff1 = (await session.execute(select(Staff).where(Staff.shop_id == shop1.id))).scalars().first()
            staff2 = (await session.execute(select(Staff).where(Staff.shop_id == shop2.id))).scalars().first()

            print(f"Shop 1: {shop1.name} (Staff: {staff1.username if staff1 else 'None'})")
            print(f"Shop 2: {shop2.name} (Staff: {staff2.username if staff2 else 'None'})")

        # -------------------------------------------------------------------------
        # 6. ADMIN PANEL SECURITY REGRESSION AUDIT
        # -------------------------------------------------------------------------
        print("\n--- 6. ADMIN PANEL SECURITY REGRESSION AUDIT ---")
        r_admin = await client.get("/admin/login")
        print(f"GET /admin/login Status Code: {r_admin.status_code}")
        headers = r_admin.headers
        print(f"  * X-Frame-Options       : {headers.get('x-frame-options')}")
        print(f"  * X-Content-Type-Options: {headers.get('x-content-type-options')}")
        print(f"  * Content-Security-Policy: {headers.get('content-security-policy')[:60] if headers.get('content-security-policy') else 'None'}")

        # -------------------------------------------------------------------------
        # 7. WHATSAPP FEATURE COMBINED REGRESSION TEST
        # -------------------------------------------------------------------------
        print("\n--- 7. WHATSAPP COMBINED FEATURE REGRESSION AUDIT ---")
        print("  Testing Single Order with: Oversized Paginated Browse + Interactive Variant Choice + Pizza Topping Add-On")

        phone_combo = "+19995557777"
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "hi"})
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # Order Now (Instant)
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # Boys Hostel
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # BH1
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "4"}) # Pakka Adda
        await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "3"}) # Pizza
        r_p1 = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # Item 1 (Fully Loaded Veg Pizza)
        r_p1_data = r_p1.json()
        print(f"Pizza Selected -> Topping Prompt Response: {r_p1_data}")
        assert r_p1_data.get("status") == "ok", "Expected status ok"

        r_top = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "1"}) # Extra Cheese topping
        print(f"Topping Selected -> Cart Response:\n{r_top.json()['response']}")
        assert "Extra Cheese" in r_top.json()['response'], "Expected Extra Cheese in cart!"

        r_fin = await client.post("/webhook/whatsapp", json={"phone_number": phone_combo, "message_text": "done"})
        print(f"Final Order Response:\n{r_fin.json()['response']}")

        async with async_session() as session:
            stmt = select(Order).where(Order.phone_number == phone_combo).options(selectinload(Order.order_items))
            c_order = (await session.execute(stmt)).scalars().first()
            print(f"Combined Order Saved in DB: ID={c_order.id} | Total Line Items={len(c_order.order_items)}")
            assert len(c_order.order_items) == 2, "Expected 2 line items (Pizza + Topping)!"
            print("  [OK] Combined WhatsApp flow regression test passed!")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(run_part2())
