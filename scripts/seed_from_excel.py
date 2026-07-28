import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import asyncio
import zipfile
import xml.etree.ElementTree as ET
import bcrypt
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.core.config import settings
from app.models import Base, Area, SubArea, Shop, Category, MenuItem, Staff

# 6 Target shops (one from each of the 6 Areas)
TARGET_SHOPS = {
    "CSE Block": "LovelyBakeStudio",
    "UniMall": "CHICAGO DELIGHTS",
    "Uni-Hospital": "Amul IceCream Parlour",
    "Food Square": "Biryani House",
    "Boys Hostel": "Pakka Adda",
    "Girls Hostel": "Kitchen Ette"
}

import re
import random
import string

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def generate_shop_credentials(shop_name: str) -> tuple[str, str]:
    username = re.sub(r'[^a-zA-Z0-9]', '', shop_name).lower()
    random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
    password = f"{username}-{random_suffix}"
    return username, password

def parse_excel():
    with zipfile.ZipFile('Project2_merged_data.xlsx') as z:
        shared_strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            ss_xml = z.read('xl/sharedStrings.xml')
            ss_root = ET.fromstring(ss_xml)
            for si in ss_root.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si'):
                text = "".join([t.text for t in si.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t') if t.text])
                shared_strings.append(text)
        
        sheet_xml = z.read('xl/worksheets/sheet1.xml')
        sheet_root = ET.fromstring(sheet_xml)
        
        rows = []
        for row in sheet_root.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
            r_cells = []
            for c in row.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
                cell_type = c.attrib.get('t')
                v = c.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v')
                cell_value = v.text if v is not None else ""
                if cell_type == 's' and cell_value.isdigit():
                    cell_value = shared_strings[int(cell_value)]
                r_cells.append(cell_value)
            rows.append(r_cells)
            
        data = rows[1:]
        
        parsed_items = []
        for r in data:
            if not r: continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""
            cat = r[3].strip() if len(r) > 3 else ""
            item = r[4].strip() if len(r) > 4 else ""
            variant = r[5].strip() if len(r) > 5 else ""
            price_str = r[6].strip() if len(r) > 6 else "0"
            notes = r[7].strip() if len(r) > 7 else ""
            
            # Clean single anomaly
            if area == "CC" or (area == "" and sub_area == "Amul IceCream Parlour"):
                area = "Uni-Hospital"
                sub_area = "CC"
                if not shop: shop = "Amul IceCream Parlour"

            # Filter only target 6 shops
            if area in TARGET_SHOPS and shop == TARGET_SHOPS[area]:
                try:
                    price = Decimal(price_str)
                except Exception:
                    price = Decimal("0.00")
                parsed_items.append({
                    "area": area,
                    "sub_area": sub_area,
                    "shop": shop,
                    "category": cat or "General",
                    "item": item,
                    "variant": variant or None,
                    "price": price,
                    "notes": notes or None
                })
        return parsed_items

async def seed_data(db_url: str = None):
    if db_url is None:
        db_url = settings.DATABASE_URL

    connect_args = {}
    if "sqlite" in db_url:
        connect_args = {}
    else:
        connect_args = {"ssl": True}

    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    items_data = parse_excel()
    print(f"Parsed {len(items_data)} items from Excel for the 6 target test shops.")

    async with async_session() as session:
        # Cache for created entities
        areas_map = {}
        sub_areas_map = {}
        shops_map = {}
        categories_map = {}

        # 1. Create Areas
        target_area_names = list(TARGET_SHOPS.keys())
        for a_name in target_area_names:
            stmt = select(Area).where(Area.name == a_name)
            res = await session.execute(stmt)
            area_obj = res.scalar_one_or_none()
            if not area_obj:
                area_obj = Area(name=a_name, is_active=True)
                session.add(area_obj)
                await session.flush()
            areas_map[a_name] = area_obj

        # 2. Process items and build hierarchy
        inserted_items_count = 0
        inserted_shops = set()
        inserted_categories = set()
        generated_staff_creds = {}

        for d in items_data:
            a_name = d["area"]
            sa_name = d["sub_area"]
            sh_name = d["shop"]
            cat_name = d["category"]

            area_obj = areas_map[a_name]

            # SubArea
            sa_key = (area_obj.id, sa_name)
            if sa_key not in sub_areas_map:
                stmt = select(SubArea).where(SubArea.area_id == area_obj.id, SubArea.name == sa_name)
                res = await session.execute(stmt)
                sa_obj = res.scalar_one_or_none()
                if not sa_obj:
                    sa_obj = SubArea(area_id=area_obj.id, name=sa_name, is_active=True)
                    session.add(sa_obj)
                    await session.flush()
                sub_areas_map[sa_key] = sa_obj
            else:
                sa_obj = sub_areas_map[sa_key]

            # Shop
            sh_key = (sa_obj.id, sh_name)
            if sh_key not in shops_map:
                stmt = select(Shop).where(Shop.sub_area_id == sa_obj.id, Shop.name == sh_name)
                res = await session.execute(stmt)
                sh_obj = res.scalar_one_or_none()
                if not sh_obj:
                    sh_obj = Shop(sub_area_id=sa_obj.id, name=sh_name, is_active=True, is_accepting_orders=True)
                    session.add(sh_obj)
                    await session.flush()
                shops_map[sh_key] = sh_obj
                inserted_shops.add(sh_name)

                # Create Staff login for this shop
                username, raw_pwd = generate_shop_credentials(sh_name)
                pwd_hash = hash_password(raw_pwd)
                stmt = select(Staff).where(Staff.username == username)
                res = await session.execute(stmt)
                staff_obj = res.scalar_one_or_none()
                if not staff_obj:
                    staff_obj = Staff(shop_id=sh_obj.id, username=username, password_hash=pwd_hash)
                    session.add(staff_obj)
                generated_staff_creds[sh_name] = (username, raw_pwd)
            else:
                sh_obj = shops_map[sh_key]

            # Category
            cat_key = (sh_obj.id, cat_name)
            if cat_key not in categories_map:
                stmt = select(Category).where(Category.shop_id == sh_obj.id, Category.name == cat_name)
                res = await session.execute(stmt)
                cat_obj = res.scalar_one_or_none()
                if not cat_obj:
                    cat_obj = Category(shop_id=sh_obj.id, name=cat_name, is_active=True)
                    session.add(cat_obj)
                    await session.flush()
                categories_map[cat_key] = cat_obj
                inserted_categories.add((sh_name, cat_name))
            else:
                cat_obj = categories_map[cat_key]

            # MenuItem (check existing to ensure idempotency)
            mi_stmt = select(MenuItem).where(
                MenuItem.shop_id == sh_obj.id,
                MenuItem.category_id == cat_obj.id,
                MenuItem.name == d["item"],
                MenuItem.variant == d["variant"],
                MenuItem.current_price == d["price"]
            )
            res = await session.execute(mi_stmt)
            existing_mi = res.scalar_one_or_none()
            if not existing_mi:
                menu_item = MenuItem(
                    shop_id=sh_obj.id,
                    category_id=cat_obj.id,
                    name=d["item"],
                    variant=d["variant"],
                    current_price=d["price"],
                    notes=d["notes"],
                    is_active=True
                )
                session.add(menu_item)
                inserted_items_count += 1

        await session.commit()

        print(f"\n--- SEEDING COMPLETED SUCCESSFULLY ---")
        print(f"Total Areas Seeded: {len(areas_map)}")
        print(f"Total SubAreas Seeded: {len(sub_areas_map)}")
        print(f"Total Shops Seeded: {len(inserted_shops)} -> {sorted(list(inserted_shops))}")
        print(f"Total Categories Seeded: {len(inserted_categories)}")
        print(f"Total Menu Items Seeded: {inserted_items_count}")
        print(f"Staff Logins Seeded ({len(generated_staff_creds)} Accounts):")
        for s_name, (u_name, p_val) in generated_staff_creds.items():
            print(f"  * Shop: {s_name:<25} | Username: {u_name:<20} | Password: {p_val}")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(seed_data())
