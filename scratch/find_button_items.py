import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from app.models import Shop, Category, MenuItem
from app.api.webhook import get_grouped_distinct_items

async def find_2_or_3_variant_items():
    engine = create_async_engine("sqlite+aiosqlite:///./verify_interactive.db")
    async_session = async_sessionmaker(engine, expire_on_commit=False)
    async with async_session() as session:
        shops = (await session.execute(select(Shop))).scalars().all()
        for shop in shops:
            cats = (await session.execute(select(Category).where(Category.shop_id == shop.id))).scalars().all()
            for cat in cats:
                items = (await session.execute(select(MenuItem).where(MenuItem.category_id == cat.id))).scalars().all()
                grouped = get_grouped_distinct_items(items)
                for entry in grouped:
                    if len(entry["variants"]) in (2, 3):
                        print(f"  * Shop: {shop.name} | Category: {cat.name} | Item: {entry['name']} -> {len(entry['variants'])} unique variants: {[v.variant for v in entry['variants']]}")

if __name__ == "__main__":
    asyncio.run(find_2_or_3_variant_items())
