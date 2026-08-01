import asyncio
import sys
import os
import json

from app.main import app
from app.core.database import get_db
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from httpx import AsyncClient, ASGITransport

async def test_public_endpoints():
    print("==========================================================================")
    print(" TESTING PUBLIC LANDING PAGE ENDPOINTS: campus-status & featured-dishes   ")
    print("==========================================================================")

    # Use SQLite test DB if verify_full_campus.db exists
    TEST_DB_URL = "sqlite+aiosqlite:///./verify_full_campus.db"
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with async_session() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Test GET /api/v1/campus-status
        r_status = await client.get("/api/v1/campus-status")
        print(f"\n--- 1. GET /api/v1/campus-status ---")
        print(f"Status Code: {r_status.status_code}")
        if r_status.status_code == 200:
            data = r_status.json()
            print("Response JSON:")
            print(json.dumps({
                "status": data.get("status"),
                "total_areas": data.get("total_areas"),
                "total_sub_areas": data.get("total_sub_areas"),
                "total_shops": data.get("total_shops"),
                "open_shops": data.get("open_shops"),
                "total_categories": data.get("total_categories"),
                "total_dishes": data.get("total_dishes"),
                "sample_area": data.get("areas")[0] if data.get("areas") else None
            }, indent=2))

        # 2. Test GET /api/v1/featured-dishes
        r_dishes = await client.get("/api/v1/featured-dishes")
        print(f"\n--- 2. GET /api/v1/featured-dishes ---")
        print(f"Status Code: {r_dishes.status_code}")
        if r_dishes.status_code == 200:
            dishes = r_dishes.json()
            print(f"Total Dishes Returned: {len(dishes)}")
            print("Sample Dishes (Top 3):")
            print(json.dumps(dishes[:3], indent=2))

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(test_public_endpoints())
