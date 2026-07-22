from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from uuid import UUID

from app.core.database import get_db
from app.models import MenuItem, Staff
from app.api.deps import get_current_staff
from app.schemas.menu import MenuItemCreate, MenuItemUpdate, MenuItemResponse

router = APIRouter(prefix="/menu", tags=["Menu"])

@router.get("/public/search")
async def public_search_menu(
    q: str = "",
    db: AsyncSession = Depends(get_db)
):
    """
    Public menu search endpoint for landing page visitors.
    Returns active menu items matching search query 'q' along with outlet shop name.
    """
    if not q or len(q.strip()) < 2:
        return []

    search_term = f"%{q.strip()}%"
    from sqlalchemy.orm import selectinload
    stmt = (
        select(MenuItem)
        .options(selectinload(MenuItem.shop))
        .where(
            MenuItem.is_active == True,
            MenuItem.name.ilike(search_term)
        )
        .limit(25)
    )
    results = (await db.execute(stmt)).scalars().all()
    
    return [
        {
            "id": str(item.id),
            "name": item.name,
            "price": float(item.current_price),
            "prep_time": item.prep_time_minutes,
            "shop_name": item.shop.name if item.shop else "Campus Outlet"
        }
        for item in results
    ]

@router.get("", response_model=list[MenuItemResponse])
async def get_menu_items(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Get all menu items for the authenticated staff's shop.
    """
    stmt = select(MenuItem).where(MenuItem.shop_id == staff.shop_id).order_by(MenuItem.name)
    res = await db.execute(stmt)
    return res.scalars().all()

@router.post("", response_model=MenuItemResponse, status_code=status.HTTP_201_CREATED)
async def create_menu_item(
    payload: MenuItemCreate,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Create a new menu item for the authenticated staff's shop.
    """
    new_item = MenuItem(
        shop_id=staff.shop_id,
        name=payload.name,
        current_price=payload.current_price,
        is_active=payload.is_active,
        prep_time_minutes=payload.prep_time_minutes
    )
    db.add(new_item)
    await db.commit()
    await db.refresh(new_item)
    return new_item

@router.put("/{item_id}", response_model=MenuItemResponse)
async def update_menu_item(
    item_id: UUID,
    payload: MenuItemUpdate,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Update a menu item belonging to the authenticated staff's shop.
    """
    item = await db.get(MenuItem, item_id)
    if not item or item.shop_id != staff.shop_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Menu item not found or unauthorized"
        )
    
    update_data = payload.model_dump(exclude_unset=True)
    for field, val in update_data.items():
        setattr(item, field, val)
        
    await db.commit()
    await db.refresh(item)
    return item

@router.delete("/{item_id}")
async def delete_menu_item(
    item_id: UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Deletes a menu item if it has no orders. Otherwise, soft-deactivates it (is_active=False).
    """
    item = await db.get(MenuItem, item_id)
    if not item or item.shop_id != staff.shop_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Menu item not found or unauthorized"
        )
        
    # Attempt hard delete
    try:
        await db.delete(item)
        await db.commit()
        return {"id": str(item_id), "action": "deleted", "message": "Menu item permanently deleted."}
    except IntegrityError:
        # Rollback the failed deletion transaction state
        await db.rollback()
        
        # Soft-deactivate instead
        item = await db.get(MenuItem, item_id)
        item.is_active = False
        await db.commit()
        return {"id": str(item_id), "action": "deactivated", "message": "Menu item has order history. Soft-deactivated (hidden from customers)."}
