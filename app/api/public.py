import logging
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.models import Shop, FoodCourt, MenuItem

logger = logging.getLogger("app.api.public")
router = APIRouter(prefix="/api/public", tags=["Public Landing Data"])

@router.get("/campus-status")
async def get_campus_live_status(db: AsyncSession = Depends(get_db)):
    """
    Returns real-time live campus status metrics directly from Neon DB.
    Includes open shop count, total food court count, and campus ordering availability.
    """
    fc_count_stmt = select(func.count(FoodCourt.id))
    total_fc = (await db.execute(fc_count_stmt)).scalar() or 0

    open_shops_stmt = select(func.count(Shop.id)).where(
        Shop.is_active == True,
        Shop.is_accepting_orders == True
    )
    open_shops = (await db.execute(open_shops_stmt)).scalar() or 0

    total_shops_stmt = select(func.count(Shop.id)).where(Shop.is_active == True)
    total_shops = (await db.execute(total_shops_stmt)).scalar() or 0

    return {
        "total_food_courts": total_fc,
        "open_shops_count": open_shops,
        "total_shops_count": total_shops,
        "is_campus_open": open_shops > 0
    }

@router.get("/featured-dishes")
async def get_public_featured_dishes(db: AsyncSession = Depends(get_db)):
    """
    Returns real menu items and active outlets directly from Neon DB.
    Used for the dynamic landing page Dish Explorer.
    """
    stmt = (
        select(MenuItem)
        .join(Shop, MenuItem.shop_id == Shop.id)
        .options(selectinload(MenuItem.shop).selectinload(Shop.food_court))
        .where(
            MenuItem.is_active == True,
            Shop.is_active == True
        )
        .order_by(Shop.name, MenuItem.name)
    )
    result = await db.execute(stmt)
    items = result.scalars().all()

    dish_list = []
    for item in items:
        dish_list.append({
            "id": str(item.id),
            "name": item.name,
            "price": float(item.current_price),
            "stock_qty": item.stock_qty,
            "is_available": item.stock_qty > 0 and item.shop.is_accepting_orders,
            "shop_id": str(item.shop_id),
            "shop_name": item.shop.name if item.shop else "Campus Canteen",
            "food_court_name": item.shop.food_court.name if (item.shop and item.shop.food_court) else "Campus Food Court"
        })

    # Also fetch active shop list for filter tabs
    shops_stmt = select(Shop).where(Shop.is_active == True).order_by(Shop.name)
    shops_res = await db.execute(shops_stmt)
    active_shops = shops_res.scalars().all()

    shop_list = [{"id": str(s.id), "name": s.name} for s in active_shops]

    return {
        "dishes": dish_list,
        "shops": shop_list
    }
