import asyncio
import os
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.models import Shop

async def check_rzp_ids():
    db_url = settings.DATABASE_URL
    connect_args = {} if "sqlite" in db_url else {"ssl": True}
    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async with async_session() as session:
        shops = (await session.execute(select(Shop))).scalars().all()
        print("Shops with razorpay_account_id:")
        for s in shops:
            if s.razorpay_account_id:
                print(f"  * Shop: {s.name:<25} | razorpay_account_id: '{s.razorpay_account_id}'")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(check_rzp_ids())
