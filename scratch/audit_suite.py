import asyncio
import sys
import os
import re
from collections import defaultdict
from decimal import Decimal
import datetime

from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models import Base, Area, SubArea, Shop, Category, MenuItem, Order, OrderItem, Staff, AuditLog
from app.main import app
from httpx import AsyncClient, ASGITransport

async def run_full_audit():
    print("==========================================================================")
    print("                 PRE-LAUNCH FULL SYSTEM AUDIT SUITE                       ")
    print("==========================================================================")

    # Use SQLite test DB if PostgreSQL unavailable, or PostgreSQL if available
    db_url = settings.DATABASE_URL
    connect_args = {}
    if "postgresql" in db_url:
        connect_args = {"ssl": True}

    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        # -------------------------------------------------------------------------
        # 1. DUPLICATION CHECK
        # -------------------------------------------------------------------------
        print("\n==========================================================================")
        print(" 1. DUPLICATION CHECK & DATABASE COUNTS AUDIT                             ")
        print("==========================================================================")
        
        areas = (await session.execute(select(Area))).scalars().all()
        sub_areas = (await session.execute(select(SubArea))).scalars().all()
        shops = (await session.execute(select(Shop))).scalars().all()
        categories = (await session.execute(select(Category))).scalars().all()
        menu_items = (await session.execute(select(MenuItem))).scalars().all()

        print(f"Current DB Record Counts:")
        print(f"  * Areas       : {len(areas)}")
        print(f"  * Sub-Areas   : {len(sub_areas)}")
        print(f"  * Shops       : {len(shops)}")
        print(f"  * Categories  : {len(categories)}")
        print(f"  * Menu Items  : {len(menu_items)}")

        # Check duplicate Shops
        shop_counts = defaultdict(int)
        for s in shops:
            shop_counts[s.name] += 1
        dup_shops = {name: cnt for name, cnt in shop_counts.items() if cnt > 1}
        print(f"\nDuplicate Shops Check: {len(dup_shops)} duplicates found.")
        if dup_shops:
            print(f"  [FOUND DUPLICATES]: {dup_shops}")

        # Check duplicate Categories within same shop
        cat_stmt = select(Category.shop_id, Category.name, func.count(Category.id)).group_by(Category.shop_id, Category.name).having(func.count(Category.id) > 1)
        dup_cats = (await session.execute(cat_stmt)).all()
        print(f"Duplicate Categories Check: {len(dup_cats)} duplicates found.")
        if dup_cats:
            print(f"  [FOUND DUPLICATE CATEGORIES]:")
            for shop_id, cname, cnt in dup_cats:
                s_obj = await session.get(Shop, shop_id)
                s_name = s_obj.name if s_obj else str(shop_id)
                print(f"    - Shop: '{s_name}' | Category: '{cname}' | Count: {cnt}")

        # Check duplicate Menu Items (same shop, category, name, variant, price)
        mi_stmt = select(MenuItem.shop_id, MenuItem.category_id, MenuItem.name, MenuItem.variant, MenuItem.current_price, func.count(MenuItem.id))\
            .group_by(MenuItem.shop_id, MenuItem.category_id, MenuItem.name, MenuItem.variant, MenuItem.current_price)\
            .having(func.count(MenuItem.id) > 1)
        dup_items = (await session.execute(mi_stmt)).all()
        print(f"Duplicate Menu Items Check: {len(dup_items)} duplicate item sets found.")
        if dup_items:
            print(f"  [FOUND DUPLICATE MENU ITEMS]: (showing top 5)")
            for shop_id, cat_id, iname, var, price, cnt in dup_items[:5]:
                s_obj = await session.get(Shop, shop_id)
                s_name = s_obj.name if s_obj else str(shop_id)
                c_obj = await session.get(Category, cat_id)
                c_name = c_obj.name if c_obj else str(cat_id)
                print(f"    - Shop: '{s_name}' | Category: '{c_name}' | Item: '{iname}' (Variant: {var}) | Price: {price} | Count: {cnt}")

        # -------------------------------------------------------------------------
        # 2. DEAD CODE / ORPHANED STRUCTURE CHECK
        # -------------------------------------------------------------------------
        print("\n==========================================================================")
        print(" 2. DEAD CODE / ORPHANED STRUCTURE AUDIT                                 ")
        print("==========================================================================")
        
        # Check SQLAlchemy models registered in metadata
        model_tables = list(Base.metadata.tables.keys())
        print(f"Active SQLAlchemy Models Tables ({len(model_tables)}): {sorted(model_tables)}")

        # Search python codebase for legacy food court terms
        legacy_terms = ["food_courts", "34 Food Court", "Academic Block", "Apartment Food Court", "College Cafe"]
        legacy_found = defaultdict(list)
        
        for root, _, files in os.walk("app"):
            for f in files:
                if f.endswith(".py"):
                    fpath = os.path.join(root, f)
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                        content = fh.read()
                        for term in legacy_terms:
                            if term.lower() in content.lower():
                                legacy_found[term].append(fpath)

        print(f"Legacy Codebase References Found: {len(legacy_found)} terms detected in app/")
        if legacy_found:
            for term, files in legacy_found.items():
                print(f"  * Term '{term}' found in: {files}")
        else:
            print("  [OK] Zero legacy food court references found in app/ codebase!")

        # -------------------------------------------------------------------------
        # 8. LANDING PAGE DATA ACCURACY
        # -------------------------------------------------------------------------
        print("\n==========================================================================")
        print(" 8. LANDING PAGE PUBLIC ENDPOINTS ACCURACY AUDIT                          ")
        print("==========================================================================")
        
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_status = await client.get("/api/v1/campus-status")
            print(f"GET /api/v1/campus-status HTTP Status: {r_status.status_code}")
            if r_status.status_code == 200:
                data = r_status.json()
                print(f"  * Total Shops Reported   : {data.get('total_shops')}")
                print(f"  * Total Areas Reported   : {len(data.get('areas', []))}")
                print(f"  * Open Shops Reported    : {data.get('open_shops')}")

            r_dishes = await client.get("/api/v1/featured-dishes")
            print(f"GET /api/v1/featured-dishes HTTP Status: {r_dishes.status_code}")
            if r_dishes.status_code == 200:
                dishes = r_dishes.json()
                print(f"  * Total Featured Dishes Returned : {len(dishes)}")
                if dishes:
                    shops_featured = sorted(list(set(d.get('shop_name') for d in dishes if d.get('shop_name'))))
                    print(f"  * Featured Dishes Shops Coverage : {len(shops_featured)} shops -> {shops_featured[:5]}...")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(run_full_audit())
