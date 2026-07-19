from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models import Shop, Staff
from app.api.deps import get_current_staff

router = APIRouter(prefix="/shop", tags=["Shop"])

@router.get("/status")
async def get_shop_status(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns the current shop status for the authenticated staff member.
    Used by the dashboard to display the shop name and accepting-orders toggle state.
    """
    shop = await db.get(Shop, staff.shop_id)
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found for the current staff"
        )
    return {
        "shop_id": str(shop.id),
        "name": shop.name,
        "is_accepting_orders": shop.is_accepting_orders
    }

@router.post("/toggle-accepting-orders")
async def toggle_accepting_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Flips the authenticated staff's own shop is_accepting_orders status.
    Returns the updated boolean status.
    """
    shop = await db.get(Shop, staff.shop_id)
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found for the current staff"
        )
        
    shop.is_accepting_orders = not shop.is_accepting_orders
    await db.commit()
    
    return {
        "shop_id": str(shop.id),
        "name": shop.name,
        "is_accepting_orders": shop.is_accepting_orders
    }
