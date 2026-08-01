import asyncio
import os
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models import Shop, Category, MenuItem
from app.api.webhook import get_grouped_distinct_items, render_menu_page, PAGE_SIZE

async def main():
    db_url = "sqlite+aiosqlite:///./verify_full_campus.db"
    engine = create_async_engine(db_url, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        stmt_shop = select(Shop).where(Shop.name.ilike("%Food Factory%"))
        shop = (await session.execute(stmt_shop)).scalars().first()
        
        cat_stmt = select(Category).where(Category.shop_id == shop.id)
        cat = (await session.execute(cat_stmt)).scalars().first()

        item_stmt = select(MenuItem).where(MenuItem.category_id == cat.id, MenuItem.is_active == True).order_by(MenuItem.name)
        items = (await session.execute(item_stmt)).scalars().all()

        grouped_items = get_grouped_distinct_items(items)
        total_pages = (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE

        reply = render_menu_page(grouped_items, cat.name, 1, total_pages)
        print("=== RENDERED MENU PAGE 1 ===")
        print(repr(reply))
        print("===========================")
        print(reply)
        print("===========================")
        print(f"Total length: {len(reply)} chars")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())
