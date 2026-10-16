"""
Admin: menu import for one shop (docs/plans/admin-panel.md, "Menu import"). The file is sent as
the raw request body (application/octet-stream) with ?filename=, at most 2 MB, so no multipart
parser is needed. Preview never writes; apply re-reads the same file and writes in one transaction.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.admin.menu_import import MAX_BYTES, ImportFileError, apply, compare, read_rows
from app.api.deps import get_current_super_admin
from app.api.menu import MenuScope
from app.core.database import get_db
from app.core.events import manager
from app.models import AdminUser, Shop

router = APIRouter(prefix="/admin/shops/{shop_id}/menu/import", tags=["Admin menus"])

Filename = Query(..., min_length=5, max_length=200)


async def _body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="The file is larger than 2 MB.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                detail="The file is larger than 2 MB.")
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    return bytes(data)


async def _diff(db: AsyncSession, shop_id: uuid.UUID, filename: str, request: Request) -> dict:
    if await db.get(Shop, shop_id) is None:
        raise HTTPException(status_code=404, detail="Shop not found")
    try:
        return await compare(db, shop_id, read_rows(filename, await _body(request)))
    except ImportFileError as err:
        raise HTTPException(status_code=422, detail=str(err))


@router.post("/preview")
async def preview_import(shop_id: uuid.UUID, request: Request, filename: str = Filename,
                         db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    return await _diff(db, shop_id, filename, request)


@router.post("/apply")
async def apply_import(shop_id: uuid.UUID, request: Request, filename: str = Filename,
                       preview_hash: str = Query(..., min_length=64, max_length=64),
                       db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_super_admin)):
    diff = await _diff(db, shop_id, filename, request)
    if diff["hash"] != preview_hash:
        raise HTTPException(status_code=409, detail="The file or the menu changed since the preview. Preview again.")
    if diff["summary"]["errors"]:
        raise HTTPException(status_code=422, detail="Fix the rows with errors, then import again.")
    # Menu history per item (no staff); one audit row for the whole import
    result = await apply(db, MenuScope(shop_id=shop_id), diff)
    audit.record(db, admin, "menu_imported", entity_type="shop", entity_id=shop_id, shop_id=shop_id,
                 new={"file": filename[:100], **diff["summary"],
                      "changed": [f"{r['name']} {r['old_price']} -> {r['price']}" for r in diff["rows"]
                                  if r["kind"] == "changed"][:50]})
    await db.commit()
    manager.notify(shop_id, "refresh")
    return {**result, "summary": diff["summary"]}
