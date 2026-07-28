import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from app.models import Shop, Category, MenuItem

async def inspect_shops():
    engine = create_async_engine("sqlite+aiosqlite:///./verify_interactive.db")
    async_session = async_sessionmaker(engine, expire_on_commit=False)
    async with async_session() as session:
        shops = (await session.execute(select(Shop))).scalars().all()
        for shop in shops:
            cats = (await session.execute(select(Category).where(Category.shop_id == shop.id))).scalars().all()
            topping_cat = next((c for c in cats if "topping" in c.name.lower()), None)
            pizza_cats = [c for c in cats if "pizza" in c.name.lower()]
            print(f"Shop: '{shop.name}'")
            print(f"  * Topping Category: {[topping_cat.name] if topping_cat else 'None'}")
            print(f"  * Pizza Categories ({len(pizza_cats)}): {[c.name for c in pizza_cats]}")
            if topping_cat:
                t_items = (await session.execute(select(MenuItem).where(MenuItem.category_id == topping_cat.id))).scalars().all()
                print(f"  * Topping Items ({len(t_items)}): {[i.name for i in t_items]}")

if __name__ == "__main__":
    asyncio.run(inspect_shops())
