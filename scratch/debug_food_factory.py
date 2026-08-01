import asyncio
import os
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.models import Shop, Category, MenuItem, ConversationState

async def debug_shop():
    db_url = "sqlite+aiosqlite:///./verify_full_campus.db"
    engine = create_async_engine(db_url, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        # 1. Find Food Factory shop
        stmt_shop = select(Shop).where(Shop.name.ilike("%Food Factory%"))
        shops = (await session.execute(stmt_shop)).scalars().all()
        print(f"Found {len(shops)} shop(s) matching 'Food Factory':")
        for s in shops:
            print(f"  * Shop ID: {s.id} | Name: {s.name} | Active: {s.is_active} | Accepting: {s.is_accepting_orders}")

            # Find categories
            cat_stmt = select(Category).where(Category.shop_id == s.id)
            cats = (await session.execute(cat_stmt)).scalars().all()
            print(f"    Categories ({len(cats)}):")
            for c in cats:
                print(f"      - Cat ID: {c.id} | Name: '{c.name}' | Active: {c.is_active}")
                
                item_stmt = select(MenuItem).where(MenuItem.category_id == c.id)
                items = (await session.execute(item_stmt)).scalars().all()
                print(f"        Items ({len(items)}):")
                for i in items[:10]:
                    print(f"          + Item ID: {i.id} | Name: '{i.name}' | Price: {i.current_price} | Active: {i.is_active}")

        # 2. Check conversation states
        print("\nConversation States:")
        states = (await session.execute(select(ConversationState))).scalars().all()
        for st in states:
            print(f"  * Phone: {st.phone_number} | Step: {st.current_step} | Shop ID: {st.selected_shop_id}")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(debug_shop())
