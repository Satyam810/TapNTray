import asyncio
import os
import sys
import re
import bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.models import Shop, Staff, SubArea, Area

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("utf-8")

async def reset_passwords():
    db_url = settings.DATABASE_URL
    connect_args = {} if "sqlite" in db_url else {"ssl": True}
    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        stmt = (
            select(Staff, Shop, SubArea, Area)
            .join(Shop, Staff.shop_id == Shop.id)
            .join(SubArea, Shop.sub_area_id == SubArea.id)
            .join(Area, SubArea.area_id == Area.id)
            .order_by(Area.name, SubArea.name, Shop.name)
        )
        res = await session.execute(stmt)
        results = res.all()

        print("==========================================================================")
        print(f" UPDATING VENDOR STAFF PASSWORDS ON: {db_url}")
        print("==========================================================================")

        credentials_table = []
        for staff, shop, sub_area, area in results:
            clean_username = re.sub(r'[^a-zA-Z0-9]', '', shop.name).lower()
            if not staff.username:
                staff.username = clean_username
            
            # Predictable testing password pattern: username + '-1234'
            new_password = f"{staff.username}-1234"
            staff.password_hash = hash_password(new_password)

            credentials_table.append({
                "area": area.name,
                "sub_area": sub_area.name,
                "shop": shop.name,
                "username": staff.username,
                "password": new_password
            })

        await session.commit()
        print(f"Successfully updated credentials for {len(credentials_table)} vendor staff accounts!\n")

        print("| Area | Sub-Area / Block | Shop Outlet | Username | Password |")
        print("| :--- | :--- | :--- | :--- | :--- |")
        for cred in credentials_table:
            print(f"| {cred['area']} | {cred['sub_area']} | {cred['shop']} | `{cred['username']}` | `{cred['password']}` |")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(reset_passwords())
