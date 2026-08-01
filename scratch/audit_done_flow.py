import asyncio
import uuid
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models import Shop, MenuItem, Order, OrderItem, AuditLog, OrderStatus, ConversationState

async def test_done_flow():
    print("==========================================================================")
    print("         AUDITING INSTANT ORDER 'DONE' FLOW IN PRODUCTION DATABASE        ")
    print("==========================================================================")
    
    async with AsyncSessionLocal() as session:
        # Find a shop and an item
        shop = (await session.execute(select(Shop).where(Shop.is_accepting_orders == True))).scalars().first()
        if not shop:
            print("[ERROR] No accepting shop found!")
            return
        
        item = (await session.execute(select(MenuItem).where(MenuItem.shop_id == shop.id, MenuItem.is_active == True))).scalars().first()
        if not item:
            print("[ERROR] No active item found for shop!")
            return
            
        print(f"Testing with Shop: '{shop.name}' ({shop.id}), Item: '{item.name}' ({item.id})")
        
        test_phone = "+19998887777"
        
        # 1. Clean previous state
        existing_states = (await session.execute(select(ConversationState).where(ConversationState.phone_number == test_phone))).scalars().all()
        for s in existing_states:
            await session.delete(s)
        await session.commit()
        
        # 2. Create state as if user added item to cart
        state = ConversationState(
            phone_number=test_phone,
            current_step="awaiting_menu_selection",
            selected_shop_id=shop.id,
            cart_json={
                "menu_page": 1,
                "ordering_mode": "instant",
                "items": {
                    str(item.id): {
                        "menu_item_id": str(item.id),
                        "name": item.name,
                        "variant_name": item.variant,
                        "price": float(item.current_price or 0.0),
                        "qty": 1
                    }
                }
            },
            updated_at=datetime.now(timezone.utc)
        )
        session.add(state)
        await session.commit()
        print(f"[OK] Created mock state for {test_phone}")
        
        # 3. Simulate executing 'done' logic
        try:
            active_items = state.cart_json.get("items", {})
            from app.api.webhook import get_next_order_number
            next_num = await get_next_order_number(session, state.selected_shop_id)
            print(f"[OK] Next order number: {next_num}")
            
            new_order = Order(
                student_reg_no="PLACEHOLDER_REG_NO",
                phone_number=test_phone,
                shop_id=state.selected_shop_id,
                status=OrderStatus.pending_vendor,
                order_number=next_num,
                pickup_token=secrets.token_urlsafe(32)
            )
            session.add(new_order)
            await session.flush()
            print(f"[OK] Flushed new order: ID={new_order.id}")
            
            placement_audit = AuditLog(
                order_id=new_order.id,
                staff_id=None,
                action="placed"
            )
            session.add(placement_audit)
            print(f"[OK] Added placement audit")
            
            for item_key, entry in active_items.items():
                item_uuid = uuid.UUID(entry["menu_item_id"])
                order_item = OrderItem(
                    order_id=new_order.id,
                    menu_item_id=item_uuid,
                    variant_name=entry.get("variant_name"),
                    qty=int(entry["qty"]),
                    price_at_order_time=Decimal(str(entry["price"]))
                )
                session.add(order_item)
            print(f"[OK] Added order items")
            
            await session.delete(state)
            await session.commit()
            print(f"[SUCCESS] Order successfully created in DB with ID: {new_order.id}")
            
        except Exception as err:
            print(f"\n[CRITICAL ERROR] Failed during 'done' order creation: {err}")
            import traceback
            traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_done_flow())
