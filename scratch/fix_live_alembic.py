import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))

from alembic.config import Config
from alembic import command
from scripts.seed_from_excel import seed_data
from app.core.config import settings

def run_fix():
    print(f"Connecting to live database URL: {settings.DATABASE_URL[:25]}...")
    
    # 1. Seed live database directly with async engine
    print("\n1. Seeding live database with 6 test shops from Excel...")
    asyncio.run(seed_data(settings.DATABASE_URL))
    print("   [OK] Seed completed on live database!")

if __name__ == "__main__":
    run_fix()
