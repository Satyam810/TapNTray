from pydantic import BaseModel, Field
from uuid import UUID
from decimal import Decimal
from datetime import datetime

class MenuItemBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    current_price: Decimal = Field(..., gt=0)
    is_active: bool = True
    prep_time_minutes: int | None = Field(None, ge=1, le=120)
    default_slot_capacity: int | None = Field(None, ge=1, le=500)
    refund_eligible_after_prep: bool = False

class MenuItemCreate(MenuItemBase):
    pass

class MenuItemUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    current_price: Decimal | None = Field(None, gt=0)
    is_active: bool | None = None
    prep_time_minutes: int | None = Field(None, ge=1, le=120)
    default_slot_capacity: int | None = Field(None, ge=1, le=500)
    refund_eligible_after_prep: bool | None = None

class MenuItemResponse(MenuItemBase):
    id: UUID
    shop_id: UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
