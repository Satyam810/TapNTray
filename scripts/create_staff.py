import sys
import os
import argparse
import asyncio
import uuid
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# Append project root to sys.path so we can import app modules
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models import Staff
from app.core.security import get_password_hash
from app.core.config import settings

async def create_staff(shop_id: str, username: str, plain_password: str):
    # Establish connection
    engine = create_async_engine(settings.DATABASE_URL)
    AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    
    async with AsyncSessionLocal() as session:
        try:
            shop_uuid = uuid.UUID(shop_id)
        except ValueError:
            print("Error: shop_id is not a valid UUID format.")
            return

        # Hash plain text password
        hashed_password = get_password_hash(plain_password)
        
        # Instantiate staff row
        new_staff = Staff(
            shop_id=shop_uuid,
            username=username,
            password_hash=hashed_password
        )
        
        session.add(new_staff)
        try:
            await session.commit()
            print(f"Success: Staff user '{username}' created. (ID: {new_staff.id})")
        except Exception as e:
            await session.rollback()
            print(f"Error: Could not insert staff. Details: {e}")
            
    await engine.dispose()

def main():
    parser = argparse.ArgumentParser(description="Create a shop staff account with bcrypt hashed password.")
    parser.add_argument("shop_id", help="UUID of the shop this staff member belongs to")
    parser.add_argument("username", help="Unique username for the staff member")
    parser.add_argument("password", help="Plain text password to be hashed")
    
    args = parser.parse_args()
    asyncio.run(create_staff(args.shop_id, args.username, args.password))

if __name__ == "__main__":
    main()
