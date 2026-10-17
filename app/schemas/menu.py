from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# WhatsApp list rows show at most 24 characters
ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]
Variant = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]
Price = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]

# Fields that can't be cleared: sending null for them is a 422, not a database error
NOT_NULL = ("name", "current_price", "is_active", "refund_eligible_after_prep")


class _ItemFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("variant", check_fields=False)
    @classmethod
    def blank_variant_is_none(cls, value):
        return value or None


class MenuItemCreate(_ItemFields):
    name: Name
    current_price: Price
    is_active: bool = True
    display_name: ShortName | None = None
    variant: Variant | None = None
    category_id: UUID | None = None
    prep_time_minutes: int | None = Field(None, ge=1, le=120)
    default_slot_capacity: int | None = Field(None, ge=1, le=500)
    refund_eligible_after_prep: bool = False


class MenuItemUpdate(_ItemFields):
    name: Name | None = None
    current_price: Price | None = None
    is_active: bool | None = None
    display_name: ShortName | None = None
    variant: Variant | None = None
    category_id: UUID | None = None
    prep_time_minutes: int | None = Field(None, ge=1, le=120)
    default_slot_capacity: int | None = Field(None, ge=1, le=500)
    refund_eligible_after_prep: bool | None = None

    @model_validator(mode="after")
    def required_fields_not_cleared(self):
        cleared = [f for f in NOT_NULL if f in self.model_fields_set and getattr(self, f) is None]
        if cleared:
            raise ValueError(f"{', '.join(cleared)} can't be empty")
        return self


class MenuWarning(BaseModel):
    code: str
    message: str
    item_ids: list[UUID] = []


class MenuItemResponse(BaseModel):
    id: UUID
    shop_id: UUID
    category_id: UUID | None
    name: str
    display_name: str | None
    variant: str | None
    current_price: Decimal
    is_active: bool
    in_stock: bool
    back_at: datetime | None
    stock_label: str | None
    prep_time_minutes: int | None
    default_slot_capacity: int | None
    refund_eligible_after_prep: bool
    created_at: datetime
    updated_at: datetime
    warnings: list[MenuWarning] = []


class StockChange(BaseModel):
    """
    "1h": back in an hour. "tomorrow": back at the shop's next opening (06:00 IST without hours).
    "until": back at `until` (a time without a zone is IST). "manual": off until turned on.
    "in_stock": back now.
    """
    model_config = ConfigDict(extra="forbid")
    mode: Literal["1h", "tomorrow", "until", "manual", "in_stock"]
    until: datetime | None = None

    @model_validator(mode="after")
    def until_only_with_until(self):
        if (self.mode == "until") != (self.until is not None):
            raise ValueError('send "until" with mode "until", and only then')
        return self


class ActiveChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: StrictBool


ItemIds = Annotated[list[UUID], Field(min_length=1, max_length=500)]


class BulkPrice(BaseModel):
    """Change prices by a fixed amount (₹, may be negative) or by a percentage; exactly one."""
    model_config = ConfigDict(extra="forbid")
    item_ids: ItemIds
    amount: Annotated[Decimal, Field(max_digits=10, decimal_places=2)] | None = None
    percent: Annotated[Decimal, Field(gt=-100, le=500, max_digits=6, decimal_places=2)] | None = None

    @model_validator(mode="after")
    def exactly_one(self):
        if (self.amount is None) == (self.percent is None):
            raise ValueError('send either "amount" or "percent"')
        if (self.amount if self.amount is not None else self.percent) == 0:
            raise ValueError("the change can't be 0")
        return self


class BulkStock(StockChange):
    item_ids: ItemIds


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def not_cleared(self):
        if any(f in self.model_fields_set and getattr(self, f) is None for f in ("name", "is_active")):
            raise ValueError("name and is_active can't be empty")
        return self


class CategoryOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Annotated[list[UUID], Field(min_length=1, max_length=200)]


class CategoryResponse(BaseModel):
    id: UUID
    name: str
    display_order: int
    is_active: bool
    item_count: int


class MenuProblem(BaseModel):
    code: Literal["zero_price", "duplicate", "price_mismatch", "long_name"]
    message: str
    item_ids: list[UUID]


class MenuCheck(BaseModel):
    ok: bool
    problems: list[MenuProblem]
