"""
Admin: vendor leads from the website's form (app/site/pages.py). List with a status filter and
move a lead through new -> contacted -> onboarded, with an optional note. Every change is audited.
"""
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import audit
from app.api.deps import get_current_super_admin
from app.core.database import get_db
from app.models import AdminUser, VendorLead

router = APIRouter(prefix="/admin/leads", tags=["Admin leads"])

Status = Literal["new", "contacted", "onboarded"]


class LeadPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status | None = None
    admin_note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


def _out(lead: VendorLead) -> dict:
    return {"id": str(lead.id), "name": lead.name, "shop_name": lead.shop_name, "phone": lead.phone,
            "area": lead.area, "message": lead.message, "status": lead.status, "admin_note": lead.admin_note,
            "created_at": lead.created_at.isoformat() if lead.created_at else None,
            "updated_at": lead.updated_at.isoformat() if lead.updated_at else None}


@router.get("")
async def list_leads(status: Status | None = None, db: AsyncSession = Depends(get_db),
                     admin: AdminUser = Depends(get_current_super_admin)):
    stmt = select(VendorLead).order_by(VendorLead.created_at.desc()).limit(500)
    if status:
        stmt = stmt.where(VendorLead.status == status)
    counts = dict((await db.execute(select(VendorLead.status, func.count(VendorLead.id))
                                    .group_by(VendorLead.status))).all())
    return {"leads": [_out(lead) for lead in (await db.execute(stmt)).scalars()],
            "counts": {s: counts.get(s, 0) for s in ("new", "contacted", "onboarded")}}


@router.patch("/{lead_id}")
async def update_lead(lead_id: uuid.UUID, payload: LeadPatch, db: AsyncSession = Depends(get_db),
                      admin: AdminUser = Depends(get_current_super_admin)):
    lead = await db.get(VendorLead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    old, new = audit.changes(lead, payload.model_dump(exclude_unset=True, exclude_none=True))
    if new:
        for field, value in new.items():
            setattr(lead, field, value)
        lead.updated_at = datetime.now(timezone.utc)
        audit.record(db, admin, "lead_updated", entity_type="lead", entity_id=lead.id, old=old, new=new)
        await db.commit()
    return _out(lead)
