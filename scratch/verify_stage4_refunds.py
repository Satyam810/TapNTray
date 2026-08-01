import asyncio
import os
import sys
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models import Shop, MenuItem, Order, OrderStatus, OrderItem
from app.api.orders import calculate_and_process_order_cancellation

TEST_DB_URL = "sqlite+aiosqlite:///./test_tapntray.db"

async def verify_stage4():
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    print("==========================================================================")
    print("    VERIFYING STAGE 4: AUTOMATED REFUNDS ENGINE, RESCHEDULE & POLICY      ")
    print("==========================================================================")

    async with async_session() as session:
        shop = (await session.execute(select(Shop))).scalars().first()
        assert shop is not None, "Shop required"

        # Create two items: one refund-eligible after prep, one not eligible
        item_eligible = MenuItem(
            shop_id=shop.id, name="Packaged Juice (Eligible)", current_price=Decimal("100.00"),
            refund_eligible_after_prep=True
        )
        item_perishable = MenuItem(
            shop_id=shop.id, name="Hot Paratha (Perishable)", current_price=Decimal("200.00"),
            refund_eligible_after_prep=False
        )
        session.add_all([item_eligible, item_perishable])
        await session.flush()

        # --- Test 1: Pre-Prep Cancellation (90% Refund) ---
        print("\n--- 1. Pre-Prep Cancellation (90% Refund) ---")
        order_pre = Order(
            student_reg_no="REG_PRE", phone_number="+19991112222", shop_id=shop.id,
            status=OrderStatus.scheduled, checkout_amount=Decimal("300.00"),
            razorpay_payment_link_id="plink_mock_stage4_pre"
        )
        session.add(order_pre)
        await session.flush()

        oi1 = OrderItem(order_id=order_pre.id, menu_item_id=item_eligible.id, qty=1, price_at_order_time=Decimal("100.00"))
        oi2 = OrderItem(order_id=order_pre.id, menu_item_id=item_perishable.id, qty=1, price_at_order_time=Decimal("200.00"))
        session.add_all([oi1, oi2])
        await session.commit()

        res_pre = await calculate_and_process_order_cancellation(session, order_pre)
        print(f"  * Pre-prep Cancellation Result: {res_pre}")
        assert res_pre["cancellation_type"] == "pre_prep", "Expected pre_prep cancellation"
        assert res_pre["refund_amount"] == 270.0, f"Expected 90% of 300 = 270.0, got {res_pre['refund_amount']}"
        print("  [OK] Pre-prep 90% refund verified successfully!")

        # --- Test 2: Post-Prep Cancellation (Mixed Cart: 50% eligible, 0% ineligible) ---
        print("\n--- 2. Post-Prep Cancellation (50% Eligible Item Only) ---")
        order_post = Order(
            student_reg_no="REG_POST", phone_number="+19993334444", shop_id=shop.id,
            status=OrderStatus.preparing, checkout_amount=Decimal("300.00"),
            razorpay_payment_link_id="plink_mock_stage4_post"
        )
        session.add(order_post)
        await session.flush()

        oi3 = OrderItem(order_id=order_post.id, menu_item_id=item_eligible.id, qty=1, price_at_order_time=Decimal("100.00"))
        oi4 = OrderItem(order_id=order_post.id, menu_item_id=item_perishable.id, qty=1, price_at_order_time=Decimal("200.00"))
        session.add_all([oi3, oi4])
        await session.commit()

        res_post = await calculate_and_process_order_cancellation(session, order_post)
        print(f"  * Post-prep Cancellation Result: {res_post}")
        assert res_post["cancellation_type"] == "post_prep", "Expected post_prep cancellation"
        # 50% of 100 (eligible) = 50.0; 0% of 200 (ineligible) = 0. Total = 50.0
        assert res_post["refund_amount"] == 50.0, f"Expected 50.0 refund for 1 eligible item, got {res_post['refund_amount']}"
        print("  [OK] Post-prep 50% eligible-item refund verified successfully!")

        # --- Test 3: Pickup Abandonment No-Show Refund ---
        print("\n--- 3. Pickup Abandonment No-Show Refund ---")
        order_abandoned = Order(
            student_reg_no="REG_NOSHOW", phone_number="+19995556666", shop_id=shop.id,
            status=OrderStatus.ready, checkout_amount=Decimal("300.00"),
            razorpay_payment_link_id="plink_mock_stage4_abandoned"
        )
        session.add(order_abandoned)
        await session.flush()

        oi5 = OrderItem(order_id=order_abandoned.id, menu_item_id=item_eligible.id, qty=2, price_at_order_time=Decimal("100.00"))
        oi6 = OrderItem(order_id=order_abandoned.id, menu_item_id=item_perishable.id, qty=1, price_at_order_time=Decimal("100.00"))
        session.add_all([oi5, oi6])
        await session.commit()

        res_ab = await calculate_and_process_order_cancellation(session, order_abandoned)
        print(f"  * Abandoned No-Show Result: {res_ab}")
        # 2x 100 eligible item = 200; 50% of 200 = 100.0
        assert res_ab["refund_amount"] == 100.0, f"Expected 100.0 refund for 2x eligible items, got {res_ab['refund_amount']}"
        print("  [OK] Pickup abandonment 50% eligible refund verified successfully!")

    await engine.dispose()
    print("\n==========================================================================")
    print("      STAGE 4 VERIFICATION COMPLETED - ALL REFUND TESTS PASSED!           ")
    print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(verify_stage4())
