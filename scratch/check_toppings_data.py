import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from app.models import Shop, Category, MenuItem

async def check_toppings():
    engine = create_async_engine("sqlite+aiosqlite:///./verify_fixes.db")
    async_session = async_sessionmaker(engine, expire_on_commit=False)
    async with async_session() as session:
        # Check shops that have Toppings categories
        stmt = select(Category).where(Category.name.ilike("%topping%"))
        cats = (await session.execute(stmt)).scalars().all()
        print("Categories matching 'topping':")
        for c in cats:
            shop = await session.get(Shop, c.shop_id)
            items = (await session.execute(select(MenuItem).where(MenuItem.category_id == c.id))).scalars().all()
            print(f"  * Shop: {shop.name if shop else 'Unknown'} | Category: {c.name} | Items: {len(items)}")
            for item in items:
                print(f"      - {item.name} ({item.variant}): Rs. {item.current_price}")

if __name__ == "__main__":
    asyncio.run(check_toppings())
