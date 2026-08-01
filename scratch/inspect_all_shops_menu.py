import asyncio
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models import Area, SubArea, Shop, Category, MenuItem
from app.api.webhook import get_grouped_distinct_items, render_menu_page, PAGE_SIZE

async def audit_all_shops():
    print("==========================================================================")
    print("         AUDITING ALL SHOPS AND CATEGORIES FOR MENU RENDERING             ")
    print("==========================================================================")
    
    async with AsyncSessionLocal() as session:
        shops = (await session.execute(select(Shop))).scalars().all()
        print(f"Total Shops found: {len(shops)}")
        
        errors_found = 0
        for shop in shops:
            cats = (await session.execute(select(Category).where(Category.shop_id == shop.id, Category.is_active == True))).scalars().all()
            print(f"\nShop: {shop.name} ({len(cats)} active categories)")
            
            for cat in cats:
                items = (await session.execute(select(MenuItem).where(MenuItem.category_id == cat.id, MenuItem.is_active == True))).scalars().all()
                print(f"  Category: '{cat.name}' -> {len(items)} active items")
                try:
                    grouped = get_grouped_distinct_items(items)
                    total_pages = max(1, (len(grouped) + PAGE_SIZE - 1) // PAGE_SIZE)
                    rendered = render_menu_page(grouped, cat.name, 1, total_pages)
                    assert isinstance(rendered, str), "Rendered menu is not string"
                    print(f"    [OK] Rendered Page 1 ({len(grouped)} distinct items, {total_pages} total pages)")
                except Exception as err:
                    print(f"    [ERROR] Failed rendering menu for Shop '{shop.name}' / Category '{cat.name}': {err}")
                    import traceback
                    traceback.print_exc()
                    errors_found += 1

        print("\n==========================================================================")
        if errors_found == 0:
            print("         ALL SHOPS AND CATEGORIES PASSED LOCAL AUDIT CLEANLY!             ")
        else:
            print(f"         FOUND {errors_found} ERRORS DURING LOCAL MENU RENDERING AUDIT!    ")
        print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(audit_all_shops())
