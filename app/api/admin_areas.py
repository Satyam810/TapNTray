"""
Admin: areas and sub-areas (docs/plans/admin-panel.md, "Areas"). Create, rename, reorder, hide.
Hiding is is_active = false: the bot stops listing it, nothing is deleted. Every write is audited.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Annotated

from app.admin import audit
from app.api.deps import get_current_super_admin
from app.core.database import get_db
from app.models import AdminUser, Area, Shop, SubArea

router = APIRouter(prefix="/admin", tags=["Admin areas"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


class AreaPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    is_active: bool | None = None


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[uuid.UUID]


def _taken() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That name is already used")


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


async def _area_name_taken(db: AsyncSession, name: str, except_id: uuid.UUID | None = None) -> bool:
    stmt = select(Area.id).where(func.lower(Area.name) == name.lower())
    if except_id:
        stmt = stmt.where(Area.id != except_id)
    return await db.scalar(stmt) is not None


async def _sub_name_taken(db: AsyncSession, area_id: uuid.UUID, name: str, except_id: uuid.UUID | None = None) -> bool:
    stmt = select(SubArea.id).where(SubArea.area_id == area_id, func.lower(SubArea.name) == name.lower())
    if except_id:
        stmt = stmt.where(SubArea.id != except_id)
    return await db.scalar(stmt) is not None


async def _apply_patch(db: AsyncSession, admin: AdminUser, row, payload: AreaPatch, entity_type: str) -> None:
    values = payload.model_dump(exclude_unset=True, exclude_none=True)
    old, new = audit.changes(row, values)
    if not new:
        return
    for field, value in new.items():
        setattr(row, field, value)
    action = "hidden" if new.get("is_active") is False else "shown" if new.get("is_active") else "renamed"
    audit.record(db, admin, f"{entity_type}_{action}", entity_type=entity_type, entity_id=row.id, old=old, new=new)


async def _reorder(db: AsyncSession, admin: AdminUser, rows: dict, ids: list[uuid.UUID], entity_type: str,
                   entity_id=None) -> None:
    if len(ids) != len(set(ids)) or set(ids) != set(rows):
        raise HTTPException(status_code=422, detail="List every item exactly once")
    old = {str(r.id): r.display_order for r in rows.values()}
    for position, row_id in enumerate(ids):
        rows[row_id].display_order = position
    new = {str(r.id): r.display_order for r in rows.values()}
    if old != new:
        audit.record(db, admin, f"{entity_type}_reordered", entity_type=entity_type, entity_id=entity_id,
                     old={"order": [k for k, _ in sorted(old.items(), key=lambda kv: kv[1])]},
                     new={"order": [str(i) for i in ids]})


@router.get("/areas")
async def list_areas(db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    areas = (await db.execute(select(Area).order_by(Area.display_order, Area.name))).scalars().all()
    subs = (await db.execute(select(SubArea).order_by(SubArea.display_order, SubArea.name))).scalars().all()
    counts = dict((await db.execute(
        select(Shop.sub_area_id, func.count(Shop.id)).where(Shop.sub_area_id.isnot(None)).group_by(Shop.sub_area_id)
    )).all())
    by_area: dict[uuid.UUID, list] = {}
    for s in subs:
        by_area.setdefault(s.area_id, []).append({
            "id": str(s.id), "name": s.name, "is_active": s.is_active, "display_order": s.display_order,
            "shop_count": counts.get(s.id, 0),
        })
    return [
        {"id": str(a.id), "name": a.name, "is_active": a.is_active, "display_order": a.display_order,
         "shop_count": sum(s["shop_count"] for s in by_area.get(a.id, [])), "sub_areas": by_area.get(a.id, [])}
        for a in areas
    ]


@router.post("/areas", status_code=status.HTTP_201_CREATED)
async def create_area(payload: NameIn, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    if await _area_name_taken(db, payload.name):
        raise _taken()
    last = await db.scalar(select(func.max(Area.display_order)))
    area = Area(id=uuid.uuid4(), name=payload.name, display_order=last + 1 if last is not None else 0)
    db.add(area)
    audit.record(db, admin, "area_created", entity_type="area", entity_id=area.id, new={"name": payload.name})
    await db.commit()
    return {"id": str(area.id), "name": area.name, "is_active": True, "display_order": area.display_order}


@router.put("/areas/order")
async def reorder_areas(payload: OrderIn, db: AsyncSession = Depends(get_db),
                        admin: AdminUser = Depends(get_current_super_admin)):
    rows = {a.id: a for a in (await db.execute(select(Area).with_for_update())).scalars()}
    await _reorder(db, admin, rows, payload.ids, "area")
    await db.commit()
    return await list_areas(db, admin)


@router.patch("/areas/{area_id}")
async def update_area(area_id: uuid.UUID, payload: AreaPatch, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    area = await db.get(Area, area_id)
    if area is None:
        raise _not_found("Area")
    if payload.name and await _area_name_taken(db, payload.name, except_id=area.id):
        raise _taken()
    await _apply_patch(db, admin, area, payload, "area")
    await db.commit()
    return {"id": str(area.id), "name": area.name, "is_active": area.is_active, "display_order": area.display_order}


@router.post("/areas/{area_id}/sub-areas", status_code=status.HTTP_201_CREATED)
async def create_sub_area(area_id: uuid.UUID, payload: NameIn, db: AsyncSession = Depends(get_db),
                          admin: AdminUser = Depends(get_current_super_admin)):
    if await db.get(Area, area_id) is None:
        raise _not_found("Area")
    if await _sub_name_taken(db, area_id, payload.name):
        raise _taken()
    last = await db.scalar(select(func.max(SubArea.display_order)).where(SubArea.area_id == area_id))
    sub = SubArea(id=uuid.uuid4(), area_id=area_id, name=payload.name,
                  display_order=last + 1 if last is not None else 0)
    db.add(sub)
    audit.record(db, admin, "sub_area_created", entity_type="sub_area", entity_id=sub.id,
                 new={"name": payload.name, "area_id": area_id})
    await db.commit()
    return {"id": str(sub.id), "area_id": str(area_id), "name": sub.name, "is_active": True,
            "display_order": sub.display_order}


@router.put("/areas/{area_id}/sub-areas/order")
async def reorder_sub_areas(area_id: uuid.UUID, payload: OrderIn, db: AsyncSession = Depends(get_db),
                            admin: AdminUser = Depends(get_current_super_admin)):
    if await db.get(Area, area_id) is None:
        raise _not_found("Area")
    rows = {s.id: s for s in (await db.execute(
        select(SubArea).where(SubArea.area_id == area_id).with_for_update())).scalars()}
    await _reorder(db, admin, rows, payload.ids, "sub_area", entity_id=area_id)
    await db.commit()
    return await list_areas(db, admin)


@router.patch("/sub-areas/{sub_area_id}")
async def update_sub_area(sub_area_id: uuid.UUID, payload: AreaPatch, db: AsyncSession = Depends(get_db),
                          admin: AdminUser = Depends(get_current_super_admin)):
    sub = await db.get(SubArea, sub_area_id)
    if sub is None:
        raise _not_found("Sub-area")
    if payload.name and await _sub_name_taken(db, sub.area_id, payload.name, except_id=sub.id):
        raise _taken()
    await _apply_patch(db, admin, sub, payload, "sub_area")
    await db.commit()
    return {"id": str(sub.id), "area_id": str(sub.area_id), "name": sub.name, "is_active": sub.is_active,
            "display_order": sub.display_order}
