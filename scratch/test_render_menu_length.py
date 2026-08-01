import asyncio
import os
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models import Shop, Category, MenuItem
from app.api.webhook import get_grouped_distinct_items, render_menu_page, PAGE_SIZE

async def test_menu_render():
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
        print(f"Total active items: {len(items)}, Total grouped distinct items: {len(grouped_items)}")
        total_pages = (len(grouped_items) + PAGE_SIZE - 1) // PAGE_SIZE
        print(f"Total pages with PAGE_SIZE={PAGE_SIZE}: {total_pages}")

        for page in range(1, total_pages + 1):
            text = render_menu_page(grouped_items, cat.name, page, total_pages)
            print(f"--- PAGE {page} (Length: {len(text)} chars) ---")
            if len(text) > 4096:
                print(f"  [ERROR] Page {page} EXCEEDS META 4096 CHAR LIMIT ({len(text)} chars)!")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(test_menu_render())
