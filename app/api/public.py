from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.models import Area, SubArea, Shop, Category, MenuItem

router = APIRouter(prefix="/api/v1", tags=["Public Campus Endpoints"])

@router.get("/campus-status")
async def get_campus_status(db: AsyncSession = Depends(get_db)):
    """
    Returns real-time campus pre-ordering status across all 54 shops and 6 areas.
    Used by the landing page data ticker and status badges.
    """
    areas = (await db.execute(
        select(Area).where(Area.is_active == True).options(
            selectinload(Area.sub_areas).selectinload(SubArea.shops)
        )
    )).scalars().all()

    all_shops = (await db.execute(select(Shop).where(Shop.is_active == True))).scalars().all()
    open_shops = [s for s in all_shops if s.is_accepting_orders]

    total_categories = (await db.execute(select(func.count(Category.id)))).scalar() or 0
    total_dishes = (await db.execute(select(func.count(MenuItem.id)))).scalar() or 0

    area_summaries = []
    for area in areas:
        sub_area_list = []
        area_shop_count = 0
        for sa in area.sub_areas:
            if not sa.is_active:
                continue
            active_shops = [s for s in sa.shops if s.is_active]
            area_shop_count += len(active_shops)
            sub_area_list.append({
                "sub_area_id": str(sa.id),
                "name": sa.name,
                "shop_count": len(active_shops),
                "shops": [{"shop_id": str(s.id), "name": s.name, "is_accepting_orders": s.is_accepting_orders} for s in active_shops]
            })

        area_summaries.append({
            "area_id": str(area.id),
            "name": area.name,
            "shop_count": area_shop_count,
            "sub_areas": sub_area_list
        })

    return {
        "status": "online",
        "total_areas": len(areas),
        "total_sub_areas": sum(len(a["sub_areas"]) for a in area_summaries),
        "total_shops": len(all_shops),
        "open_shops": len(open_shops),
        "total_categories": total_categories,
        "total_dishes": total_dishes,
        "areas": area_summaries
    }

@router.get("/featured-dishes")
async def get_featured_dishes(db: AsyncSession = Depends(get_db)):
    """
    Returns curated featured dishes across popular campus categories (Pizza, Burger, Coffee, Biryani, Roll, Dosa)
    reflecting real live data across all 54 shops.
    """
    # Sample top categories across various campus shops
    target_cats = ["pizza", "burger", "coffee", "biryani", "roll", "dosa", "sandwich", "beverages", "thali"]
    
    stmt = (
        select(MenuItem)
        .join(Shop)
        .join(Category)
        .join(SubArea)
        .join(Area)
        .where(MenuItem.is_active == True, Shop.is_active == True)
        .options(
            selectinload(MenuItem.shop).selectinload(Shop.sub_area).selectinload(SubArea.area),
            selectinload(MenuItem.category)
        )
        .limit(100)
    )
    
    items = (await db.execute(stmt)).scalars().all()
    
    featured = []
    seen_names = set()

    for item in items:
        cat_lower = item.category.name.lower() if item.category else ""
        if any(tc in cat_lower for tc in target_cats) or len(featured) < 12:
            key = (item.name.strip().lower(), item.shop_id)
            if key not in seen_names:
                seen_names.add(key)
                shop_obj = item.shop
                sa_obj = shop_obj.sub_area if shop_obj else None
                a_obj = sa_obj.area if sa_obj else None
                
                featured.append({
                    "id": str(item.id),
                    "name": item.name,
                    "variant": item.variant,
                    "price": float(item.current_price),
                    "category": item.category.name if item.category else "General",
                    "shop_name": shop_obj.name if shop_obj else "Campus Shop",
                    "sub_area_name": sa_obj.name if sa_obj else "",
                    "area_name": a_obj.name if a_obj else "",
                    "is_accepting_orders": shop_obj.is_accepting_orders if shop_obj else True
                })
                
                if len(featured) >= 24:
                    break

    return featured
