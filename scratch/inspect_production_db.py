import asyncio
import os
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.models import Shop, Category, MenuItem, ConversationState

import psycopg2
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

async def inspect_prod():
    db_url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    print(f"Connecting to production database: {db_url[:40]}...")
    engine = create_engine(db_url, echo=False)
    Session = sessionmaker(bind=engine)

    try:
        with Session() as session:
            stmt_shop = select(Shop).where(Shop.name.ilike("%Food Factory%"))
            shops = session.execute(stmt_shop).scalars().all()
            print(f"\nFound {len(shops)} shop(s) matching 'Food Factory' in Prod DB:")
            for s in shops:
                print(f"  * Shop ID: {s.id} | Name: {s.name} | Active: {s.is_active} | Accepting: {s.is_accepting_orders}")

                cat_stmt = select(Category).where(Category.shop_id == s.id)
                cats = session.execute(cat_stmt).scalars().all()
                print(f"    Categories ({len(cats)}):")
                for c in cats:
                    print(f"      - Cat ID: {c.id} | Name: '{c.name}' | Active: {c.is_active}")
                    
                    item_stmt = select(MenuItem).where(MenuItem.category_id == c.id)
                    items = session.execute(item_stmt).scalars().all()
                    print(f"        Items total ({len(items)}):")
                    active_items = [i for i in items if i.is_active]
                    print(f"        Active Items count: {len(active_items)}")
                    for i in items[:5]:
                        print(f"          + Item ID: {i.id} | Name: '{i.name}' | Price: {i.current_price} | Active: {i.is_active}")

            print("\nRecent Conversation States in Prod DB:")
            states = session.execute(select(ConversationState).order_by(ConversationState.updated_at.desc()).limit(10)).scalars().all()
            for st in states:
                print(f"  * Phone: {st.phone_number} | Step: {st.current_step} | Shop ID: {st.selected_shop_id} | Updated: {st.updated_at}")
    except Exception as err:
        print(f"Error inspecting production DB: {err}")
    finally:
        engine.dispose()

if __name__ == "__main__":
    asyncio.run(inspect_prod())
