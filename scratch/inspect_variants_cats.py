import asyncio
import os
import sys
sys.path.insert(0, os.path.abspath("."))
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select, func

from app.models import Shop, Category, MenuItem
from scripts.seed_from_excel import seed_data

TEST_DB_URL = "sqlite+aiosqlite:///./inspect_seeded.db"

async def inspect():
    if os.path.exists("inspect_seeded.db"):
        os.remove("inspect_seeded.db")
    await seed_data(TEST_DB_URL)

    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        # Check items with multiple variants in the 6 seeded shops
        stmt = (
            select(MenuItem.shop_id, MenuItem.name, func.count(MenuItem.id))
            .group_by(MenuItem.shop_id, MenuItem.name)
            .having(func.count(MenuItem.id) > 1)
        )
        multi_variants = (await session.execute(stmt)).all()
        print("=== ITEMS WITH MULTIPLE VARIANTS IN SEEDED SHOPS ===")
        for shop_id, name, cnt in multi_variants:
            shop = await session.get(Shop, shop_id)
            v_stmt = select(MenuItem).where(MenuItem.shop_id == shop_id, MenuItem.name == name)
            items = (await session.execute(v_stmt)).scalars().all()
            print(f"Shop: {shop.name:<20} | Item: '{name}' ({cnt} variants)")
            for it in items:
                print(f"   -- Variant: '{it.variant}' | Price: Rs. {it.current_price:.2f}")

        # Check largest categories in the 6 seeded shops
        cat_stmt = (
            select(Category.shop_id, Category.name, func.count(MenuItem.id))
            .join(MenuItem, Category.id == MenuItem.category_id)
            .group_by(Category.id, Category.shop_id, Category.name)
            .order_by(func.count(MenuItem.id).desc())
        )
        cat_counts = (await session.execute(cat_stmt)).all()
        print("\n=== LARGEST CATEGORIES IN SEEDED SHOPS ===")
        for shop_id, cat_name, cnt in cat_counts[:15]:
            shop = await session.get(Shop, shop_id)
            print(f"Shop: {shop.name:<20} | Category: '{cat_name:<25}' | Items Count: {cnt}")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(inspect())
