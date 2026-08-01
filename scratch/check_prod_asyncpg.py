import asyncio
import asyncpg
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings

async def main():
    raw_url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    print(f"Connecting via raw asyncpg to: {raw_url[:35]}...")
    try:
        conn = await asyncpg.connect(raw_url, timeout=10)
        print("Connected successfully!")
        
        shops = await conn.fetch("SELECT id, name, is_active, is_accepting_orders FROM shops WHERE name ILIKE '%Food Factory%'")
        print(f"\nShops matching 'Food Factory': {len(shops)}")
        for s in shops:
            print(f"  * Shop ID: {s['id']} | Name: {s['name']} | Active: {s['is_active']} | Accepting: {s['is_accepting_orders']}")

            cats = await conn.fetch("SELECT id, name, is_active FROM categories WHERE shop_id = $1", s['id'])
            print(f"    Categories ({len(cats)}):")
            for c in cats:
                print(f"      - Cat ID: {c['id']} | Name: '{c['name']}' | Active: {c['is_active']}")
                
                items = await conn.fetch("SELECT id, name, current_price, is_active FROM menu_items WHERE category_id = $1", c['id'])
                print(f"        Total items: {len(items)}")
                active_count = sum(1 for i in items if i['is_active'])
                print(f"        Active items: {active_count}")
                for i in items[:5]:
                    print(f"          + Item ID: {i['id']} | Name: '{i['name']}' | Price: {i['current_price']} | Active: {i['is_active']}")

        print("\nRecent Conversation States:")
        states = await conn.fetch("SELECT phone_number, current_step, selected_shop_id, updated_at FROM conversation_states ORDER BY updated_at DESC LIMIT 10")
        for st in states:
            print(f"  * Phone: {st['phone_number']} | Step: {st['current_step']} | Shop ID: {st['selected_shop_id']} | Updated: {st['updated_at']}")

        await conn.close()
    except Exception as e:
        print(f"Asyncpg Error: {e}")

if __name__ == "__main__":
    asyncio.run(main())
