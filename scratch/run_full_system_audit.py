import asyncio
import sys
import os
import re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.config import settings
from app.models import Base, Area, SubArea, Shop, Category, MenuItem, Order, OrderItem, Staff, AuditLog
from app.main import app
from httpx import AsyncClient, ASGITransport

async def run_audit():
    print("==========================================================================")
    print("                 PRE-LAUNCH FULL SYSTEM AUDIT REPORT                      ")
    print("==========================================================================")

    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        # -------------------------------------------------------------------------
        # ITEM 1: DUPLICATION CHECK
        # -------------------------------------------------------------------------
        print("\n--- 1. DATABASE DUPLICATION AUDIT ---")
        
        # Area counts
        areas = (await session.execute(select(Area))).scalars().all()
        area_names = [a.name for a in areas]
        print(f"Total Areas in DB: {len(areas)} -> {area_names}")

        # SubArea counts
        sub_areas = (await session.execute(select(SubArea))).scalars().all()
        print(f"Total SubAreas in DB: {len(sub_areas)}")

        # Shop counts & shop duplicates check
        shops = (await session.execute(select(Shop))).scalars().all()
        shop_names = [s.name for s in shops]
        shop_counts = defaultdict(int)
        for s in shops:
            shop_counts[s.name] += 1
        
        dup_shops = {name: cnt for name, cnt in shop_counts.items() if cnt > 1}
        print(f"Total Shop Records in DB: {len(shops)} (Unique Shop Names: {len(shop_counts)})")
        if dup_shops:
            print(f"  [WARNING] DUPLICATE SHOPS FOUND: {dup_shops}")
        else:
            print("  [OK] Zero Duplicate Shop records found!")

        # Category duplicates check (same shop_id, same category name)
        cat_stmt = select(Category.shop_id, Category.name, func.count(Category.id)).group_by(Category.shop_id, Category.name).having(func.count(Category.id) > 1)
        dup_cats = (await session.execute(cat_stmt)).all()
        total_cats = len((await session.execute(select(Category))).scalars().all())
        print(f"Total Category Records in DB: {total_cats}")
        if dup_cats:
            print(f"  [WARNING] DUPLICATE CATEGORIES FOUND: {len(dup_cats)} duplicate category pairs!")
            for shop_id, cname, cnt in dup_cats:
                s_obj = await session.get(Shop, shop_id)
                s_name = s_obj.name if s_obj else str(shop_id)
                print(f"    - Shop: '{s_name}' | Category: '{cname}' | Count: {cnt}")
        else:
            print("  [OK] Zero Duplicate Category records found!")

        # MenuItem duplicates check (same shop_id, category_id, name, variant, current_price)
        mi_stmt = select(MenuItem.shop_id, MenuItem.category_id, MenuItem.name, MenuItem.variant, MenuItem.current_price, func.count(MenuItem.id))\
            .group_by(MenuItem.shop_id, MenuItem.category_id, MenuItem.name, MenuItem.variant, MenuItem.current_price)\
            .having(func.count(MenuItem.id) > 1)
        dup_items = (await session.execute(mi_stmt)).all()
        total_items = len((await session.execute(select(MenuItem))).scalars().all())
        print(f"Total MenuItem Records in DB: {total_items}")
        if dup_items:
            print(f"  [WARNING] DUPLICATE MENU ITEMS FOUND: {len(dup_items)} duplicate item sets!")
            for shop_id, cat_id, iname, var, price, cnt in dup_items[:10]:
                s_obj = await session.get(Shop, shop_id)
                s_name = s_obj.name if s_obj else str(shop_id)
                c_obj = await session.get(Category, cat_id)
                c_name = c_obj.name if c_obj else str(cat_id)
                print(f"    - Shop: '{s_name}' | Category: '{c_name}' | Item: '{iname}' (Variant: {var}) | Price: {price} | Count: {cnt}")
            if len(dup_items) > 10:
                print(f"    ... and {len(dup_items) - 10} more duplicate item sets.")
        else:
            print("  [OK] Zero Duplicate MenuItem records found!")

        # -------------------------------------------------------------------------
        # ITEM 2: DEAD CODE / ORPHANED STRUCTURE CHECK
        # -------------------------------------------------------------------------
        print("\n--- 2. DEAD CODE / ORPHANED STRUCTURE AUDIT ---")
        
        # Check DB tables
        tables_res = await session.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public'"))
        db_tables = [r[0] for r in tables_res.all()]
        print(f"Live PostgreSQL Database Tables ({len(db_tables)}): {sorted(db_tables)}")

        # -------------------------------------------------------------------------
        # ITEM 8: LANDING PAGE DATA ACCURACY
        # -------------------------------------------------------------------------
        print("\n--- 8. LANDING PAGE DATA ACCURACY AUDIT ---")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_status = await client.get("/api/v1/campus-status")
            print(f"GET /api/v1/campus-status Status Code: {r_status.status_code}")
            if r_status.status_code == 200:
                data = r_status.json()
                print(f"  Response Data Summary: {data.keys()}")
                if "total_shops" in data:
                    print(f"  Campus Status Total Shops Reported: {data['total_shops']}")
                if "areas" in data:
                    print(f"  Campus Status Areas Count Reported: {len(data['areas'])}")

            r_dishes = await client.get("/api/v1/featured-dishes")
            print(f"GET /api/v1/featured-dishes Status Code: {r_dishes.status_code}")
            if r_dishes.status_code == 200:
                dishes = r_dishes.json()
                print(f"  Total Featured Dishes Returned: {len(dishes)}")
                if dishes:
                    sample_shops = set(d.get("shop_name") for d in dishes if "shop_name" in d)
                    print(f"  Featured Dishes Sample Shops: {list(sample_shops)[:5]}")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(run_audit())
