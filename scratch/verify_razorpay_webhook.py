import asyncio
import sys
import os
import json
import hmac
import hashlib
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core.config import settings
from app.core.database import get_db
from app.models import Base, Order, OrderStatus, AuditLog, Shop, SubArea, Area

async def verify_razorpay_webhook():
    print("==========================================================================")
    print(" EMPIRICAL VERIFICATION: RESTORED POST /webhook/razorpay ENDPOINT TEST    ")
    print("==========================================================================")

    # 1. Verify OpenAPI Route Registration
    openapi_paths = app.openapi().get("paths", {})
    razorpay_route = openapi_paths.get("/webhook/razorpay")
    print(f"1. OpenAPI Route Check: '/webhook/razorpay' registered = {razorpay_route is not None}")
    assert razorpay_route is not None, "POST /webhook/razorpay MUST be in OpenAPI schema!"
    print("   [OK] POST /webhook/razorpay route successfully registered in FastAPI!")

    # Setup SQLite test database
    TEST_DB_URL = "sqlite+aiosqlite:///./verify_full_campus.db"
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with async_session() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_get_db

    settings.WHATSAPP_ACCESS_TOKEN = "placeholder"
    settings.RAZORPAY_WEBHOOK_SECRET = "test_webhook_secret_key"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        
        # 2. Test Invalid Signature -> Expect HTTP 400 Bad Request
        print("\n2. Testing Invalid Signature Security Check...")
        bad_resp = await client.post(
            "/webhook/razorpay",
            content=json.dumps({"event": "payment_link.paid"}).encode("utf-8"),
            headers={"X-Razorpay-Signature": "invalid_bogus_signature", "Content-Type": "application/json"}
        )
        print(f"   Invalid Signature HTTP Status: {bad_resp.status_code} (Expected 400)")
        assert bad_resp.status_code == 400, "Invalid signature MUST return HTTP 400!"
        print("   [OK] Signature verification security check rejected bad signature!")

        # 3. Create a real Order in awaiting_payment status
        async with async_session() as session:
            shop = (await session.execute(select(Shop))).scalars().first()
            test_order = Order(
                id=uuid.uuid4(),
                student_reg_no="12104829",
                phone_number="+19995558888",
                shop_id=shop.id,
                status=OrderStatus.awaiting_payment,
                order_number=999,
                razorpay_payment_link_id="plink_test_12345"
            )
            session.add(test_order)
            await session.commit()
            test_order_id = test_order.id
            print(f"\n3. Created Test Order ID: {test_order_id} | Status: {test_order.status.value}")

        # Construct valid webhook payload
        payload_dict = {
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {
                    "entity": {
                        "id": "plink_test_12345",
                        "reference_id": str(test_order_id)
                    }
                }
            }
        }
        body_bytes = json.dumps(payload_dict).encode("utf-8")
        
        # Compute valid HMAC SHA256 signature
        valid_signature = hmac.new(
            settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
            body_bytes,
            hashlib.sha256
        ).hexdigest()

        # 4. Send Valid Webhook Request
        print("\n4. Posting Valid Signature Webhook Payload...")
        good_resp = await client.post(
            "/webhook/razorpay",
            content=body_bytes,
            headers={"X-Razorpay-Signature": valid_signature, "Content-Type": "application/json"}
        )
        print(f"   Valid Webhook HTTP Status: {good_resp.status_code} (Expected 200)")
        print(f"   Response Body: {good_resp.json()}")
        assert good_resp.status_code == 200, "Valid webhook MUST return HTTP 200!"

        # 5. Verify Database State Transition and Audit Log
        async with async_session() as session:
            updated_order = await session.get(Order, test_order_id)
            print(f"\n5. Verifying DB Order Status After Webhook: {updated_order.status.value}")
            assert updated_order.status == OrderStatus.confirmed, "Order status MUST transition to 'confirmed'!"

            audit_stmt = select(AuditLog).where(AuditLog.order_id == test_order_id)
            audit = (await session.execute(audit_stmt)).scalars().first()
            print(f"   Audit Log Action Created: '{audit.action}' | Order ID: {audit.order_id}")
            assert audit.action == "payment_confirmed", "Audit log action MUST be 'payment_confirmed'!"
            print("\n  [PASS] RESTORED POST /webhook/razorpay FULLY VERIFIED WITH EMPIRICAL EVIDENCE!")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(verify_razorpay_webhook())
