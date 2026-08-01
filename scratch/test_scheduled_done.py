import asyncio
import uuid
from datetime import datetime, timezone
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models import Shop, MenuItem, ConversationState
from app.api.webhook import get_open_slots_for_cart

async def test_scheduled_done():
    print("==========================================================================")
    print("         TESTING SCHEDULED DONE BRANCH IN PRODUCTION DB                   ")
    print("==========================================================================")
    
    async with AsyncSessionLocal() as session:
        shop = (await session.execute(select(Shop).where(Shop.is_accepting_orders == True))).scalars().first()
        item = (await session.execute(select(MenuItem).where(MenuItem.shop_id == shop.id, MenuItem.is_active == True))).scalars().first()
        
        test_phone = "+19999998888"
        
        # Clean previous
        states = (await session.execute(select(ConversationState).where(ConversationState.phone_number == test_phone))).scalars().all()
        for s in states:
            await session.delete(s)
        await session.commit()
        
        state = ConversationState(
            phone_number=test_phone,
            current_step="awaiting_menu_selection",
            selected_shop_id=shop.id,
            cart_json={
                "menu_page": 1,
                "ordering_mode": "scheduled",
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
        print("[OK] State created for scheduled mode")
        
        try:
            active_items = state.cart_json.get("items", {})
            from zoneinfo import ZoneInfo
            from datetime import timedelta
            ist = ZoneInfo("Asia/Kolkata")
            today_date = datetime.now(ist).date()
            
            print(f"Calling get_open_slots_for_cart for shop={state.selected_shop_id}, target_date={today_date}...")
            open_slots = await get_open_slots_for_cart(session, state.selected_shop_id, active_items, target_date=today_date)
            print(f"[OK] get_open_slots_for_cart returned {len(open_slots)} slots: {open_slots}")
            
        except Exception as err:
            print(f"\n[EXCEPTION RAISED]: {err}")
            import traceback
            traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_scheduled_done())
