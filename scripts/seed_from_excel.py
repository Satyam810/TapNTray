import os
import sys
import uuid
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import asyncio
import csv
import re
import secrets
import zipfile
import xml.etree.ElementTree as ET
import bcrypt
from decimal import Decimal
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.config import settings, validate_database_target
from app.core.database import db_connect_args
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

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def generate_shop_credentials(shop_name: str) -> tuple[str, str]:
    username = re.sub(r'[^a-zA-Z0-9]', '', shop_name).lower()
    password = secrets.token_urlsafe(12)
    return username, password

class SchemaNotMigratedError(RuntimeError):
    pass

def find_missing_tables(sync_conn) -> list[str]:
    """Names of model tables that do not exist in the database."""
    existing = set(inspect(sync_conn).get_table_names())
    return sorted(name for name in Base.metadata.tables if name not in existing)

def category_key(name: str) -> str:
    """Categories are unique per shop ignoring case (see uq_categories_shop_lower_name)."""
    return name.strip().lower()

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
DATA_FILE = os.path.join(DATA_DIR, "Project2_merged_data.xlsx")
CREDENTIALS_FILE = os.path.join(DATA_DIR, "vendor_credentials.csv")

def write_credentials_file(creds: dict[str, tuple[str, str]]) -> str:
    """Writes newly generated staff logins to a gitignored CSV and returns its path."""
    path = os.path.abspath(CREDENTIALS_FILE)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["shop", "username", "password"])
        for shop_name, (username, password) in creds.items():
            writer.writerow([shop_name, username, password])
    return path

def parse_excel():
    with zipfile.ZipFile(DATA_FILE) as z:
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
            if not r:
                continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""
            cat = r[3].strip() if len(r) > 3 else ""
            item = r[4].strip() if len(r) > 4 else ""
            variant = r[5].strip() if len(r) > 5 else ""
            price_str = r[6].strip() if len(r) > 6 else "0"
            notes = r[7].strip() if len(r) > 7 else ""
            
            # Clean single anomaly if present
            if area == "CC" or (area == "" and sub_area == "Amul IceCream Parlour"):
                area = "Uni-Hospital"
                sub_area = "CC"
                if not shop:
                    shop = "Amul IceCream Parlour"

            if area and shop and item:
                cat_val = cat if cat else "General Menu"
                try:
                    price = Decimal(price_str)
                except Exception:
                    price = Decimal("0.00")
                parsed_items.append({
                    "area": area,
                    "sub_area": sub_area,
                    "shop": shop,
                    "category": cat_val,
                    "item": item,
                    "variant": variant or None,
                    "price": price,
                    "notes": notes or None
                })
        return parsed_items

async def seed_data(db_url: str = None):
    if db_url is None:
        db_url = settings.DATABASE_URL
    validate_database_target(settings, db_url)

    engine = create_async_engine(db_url, echo=False, connect_args=db_connect_args(db_url))
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    # The seed never creates tables: the schema comes only from `alembic upgrade head`.
    async with engine.connect() as conn:
        missing = await conn.run_sync(find_missing_tables)
    if missing:
        await engine.dispose()
        raise SchemaNotMigratedError(
            f"Database is missing tables {missing}. Run `alembic upgrade head` first, then re-run the seed."
        )

    items_data = parse_excel()
    print(f"Parsed {len(items_data)} items from Excel for full campus rollout.")

    async with async_session() as session:
        # Cache for created entities
        areas_map = {}
        sub_areas_map = {}
        shops_map = {}
        categories_map = {}
        inserted_shops = set()
        inserted_categories = set()
        inserted_items_count = 0
        generated_staff_creds = {}

        # 1. Create Areas
        all_area_names = sorted(list(set(d["area"] for d in items_data)))
        for a_name in all_area_names:
            stmt = select(Area).where(Area.name == a_name)
            res = await session.execute(stmt)
            area_obj = res.scalar_one_or_none()
            if not area_obj:
                area_obj = Area(name=a_name, is_active=True)
                session.add(area_obj)
                await session.flush()
            areas_map[a_name] = area_obj

        # Batch preload existing SubAreas, Shops, Categories, MenuItems to eliminate all N+1 loop queries
        all_subs = (await session.execute(select(SubArea))).scalars().all()
        for sa in all_subs:
            sub_areas_map[(sa.area_id, sa.name)] = sa

        all_shops = (await session.execute(select(Shop))).scalars().all()
        for sh in all_shops:
            shops_map[(sh.sub_area_id, sh.name)] = sh

        all_cats = (await session.execute(select(Category))).scalars().all()
        for c in all_cats:
            categories_map[(c.shop_id, category_key(c.name))] = c

        existing_items_stmt = select(MenuItem.shop_id, MenuItem.category_id, MenuItem.name, MenuItem.variant, MenuItem.current_price)
        existing_items_res = await session.execute(existing_items_stmt)
        existing_menu_items = set(
            (r[0], r[1], str(r[2]).strip().lower(), (str(r[3]).strip().lower() if r[3] else None), float(r[4]))
            for r in existing_items_res.all()
        )

        all_staff = (await session.execute(select(Staff))).scalars().all()
        existing_staff_usernames = set(s.username for s in all_staff)

        for d in items_data:
            a_name = d["area"]
            sa_name = d["sub_area"]
            sh_name = d["shop"]
            cat_name = d["category"]

            area_obj = areas_map[a_name]

            # SubArea
            sa_key = (area_obj.id, sa_name)
            if sa_key not in sub_areas_map:
                sa_obj = SubArea(id=uuid.uuid4(), area_id=area_obj.id, name=sa_name, is_active=True)
                session.add(sa_obj)
                sub_areas_map[sa_key] = sa_obj
            else:
                sa_obj = sub_areas_map[sa_key]

            # Shop
            sh_key = (sa_obj.id, sh_name)
            if sh_key not in shops_map:
                sh_obj = Shop(id=uuid.uuid4(), sub_area_id=sa_obj.id, name=sh_name, is_active=True, is_accepting_orders=True)
                session.add(sh_obj)
                shops_map[sh_key] = sh_obj
                inserted_shops.add(sh_name)

                # Create Staff login for this shop
                username, raw_pwd = generate_shop_credentials(sh_name)
                if username not in existing_staff_usernames:
                    pwd_hash = hash_password(raw_pwd)
                    staff_obj = Staff(id=uuid.uuid4(), shop_id=sh_obj.id, username=username, password_hash=pwd_hash)
                    session.add(staff_obj)
                    existing_staff_usernames.add(username)
                    generated_staff_creds[sh_name] = (username, raw_pwd)
            else:
                sh_obj = shops_map[sh_key]

            # Category
            # Case-insensitive, like the uq_categories_shop_lower_name index
            cat_key = (sh_obj.id, category_key(cat_name))
            if cat_key not in categories_map:
                cat_obj = Category(id=uuid.uuid4(), shop_id=sh_obj.id, name=cat_name, is_active=True)
                session.add(cat_obj)
                categories_map[cat_key] = cat_obj
                inserted_categories.add((sh_name, cat_name))
            else:
                cat_obj = categories_map[cat_key]

            # MenuItem (check batch cache for fast idempotency)
            var_val = str(d["variant"]).strip().lower() if d["variant"] else None
            p_val = float(d["price"])
            mi_key = (sh_obj.id, cat_obj.id, str(d["item"]).strip().lower(), var_val, p_val)
            if mi_key not in existing_menu_items:
                existing_menu_items.add(mi_key)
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

        print("\n--- SEEDING COMPLETED SUCCESSFULLY ---")
        print(f"Total Areas Seeded: {len(areas_map)}")
        print(f"Total SubAreas Seeded: {len(sub_areas_map)}")
        print(f"Total Shops Seeded: {len(inserted_shops)} -> {sorted(list(inserted_shops))}")
        print(f"Total Categories Seeded: {len(inserted_categories)}")
        print(f"Total Menu Items Seeded: {inserted_items_count}")
        if generated_staff_creds:
            creds_path = write_credentials_file(generated_staff_creds)
            print(f"Staff Logins Seeded: {len(generated_staff_creds)} accounts. Credentials written to {creds_path}")
        else:
            print("Staff Logins Seeded: 0 new accounts.")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(seed_data())
