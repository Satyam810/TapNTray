import asyncio
import sys
import os

from sqlalchemy import select, func, delete, update
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.config import settings
from app.models import Base, MenuItem, OrderItem

async def dedupe_target(db_url: str, label: str):
    connect_args = {}
    if "postgresql" in db_url:
        connect_args = {"ssl": True}

    print(f"\n==========================================================================")
    print(f" DEDUPLICATING MENU ITEMS ON: [{label}]")
    print(f"==========================================================================")
    try:
        engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
        async_session = async_sessionmaker(engine, expire_on_commit=False)

        async with async_session() as session:
            all_items_before = (await session.execute(select(func.count(MenuItem.id)))).scalar()
            print(f"BEFORE DEDUPLICATION: Total MenuItem rows in DB = {all_items_before}")

            items_stmt = select(MenuItem).order_by(MenuItem.id)
            all_items = (await session.execute(items_stmt)).scalars().all()

            seen_keys = {} # key -> kept_id
            duplicate_map = {} # duplicate_id -> kept_id
            duplicate_ids = []

            for item in all_items:
                key = (
                    str(item.shop_id),
                    str(item.category_id),
                    item.name.strip().lower(),
                    (item.variant or "").strip().lower(),
                    float(item.current_price or 0.0)
                )
                if key in seen_keys:
                    kept_id = seen_keys[key]
                    duplicate_ids.append(item.id)
                    duplicate_map[item.id] = kept_id
                else:
                    seen_keys[key] = item.id

            print(f"Unique Item Keys Found   : {len(seen_keys)}")
            print(f"Duplicate Items to Remove: {len(duplicate_ids)}")

            if duplicate_ids:
                # Find only duplicate IDs referenced in order_items
                referenced_stmt = select(OrderItem.menu_item_id).where(OrderItem.menu_item_id.in_(duplicate_ids)).distinct()
                referenced_dup_ids = (await session.execute(referenced_stmt)).scalars().all()
                
                if referenced_dup_ids:
                    print(f"  * Re-mapping {len(referenced_dup_ids)} referenced duplicate IDs in order_items...")
                    for dup_id in referenced_dup_ids:
                        kept_id = duplicate_map[dup_id]
                        await session.execute(
                            update(OrderItem).where(OrderItem.menu_item_id == dup_id).values(menu_item_id=kept_id)
                        )

                # Batch delete duplicate items in chunks of 500
                chunk_size = 500
                for i in range(0, len(duplicate_ids), chunk_size):
                    chunk = duplicate_ids[i:i+chunk_size]
                    await session.execute(delete(MenuItem).where(MenuItem.id.in_(chunk)))
                await session.commit()
                print("  [OK] Successfully re-mapped order items and deleted duplicate rows!")

            all_items_after = (await session.execute(select(func.count(MenuItem.id)))).scalar()
            print(f"AFTER DEDUPLICATION: Total MenuItem rows in DB = {all_items_after}")

        await engine.dispose()
    except Exception as e:
        print(f"  [ERROR] {label}: {e}")

async def dedupe():
    if os.path.exists("verify_full_campus.db"):
        await dedupe_target("sqlite+aiosqlite:///./verify_full_campus.db", "SQLite Local DB")
    if settings.DATABASE_URL:
        await dedupe_target(settings.DATABASE_URL, "PostgreSQL DB")

if __name__ == "__main__":
    asyncio.run(dedupe())
