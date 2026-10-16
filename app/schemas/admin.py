from pydantic import BaseModel, Field
from decimal import Decimal
from datetime import datetime
from uuid import UUID

class AdminLoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str = Field(..., description="6-digit TOTP code from Google Authenticator or single-use recovery code")

class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class VerifyPinRequest(BaseModel):
    master_pin: str = Field(..., min_length=4, max_length=10)
    totp_code: str | None = None

class CreateShopRequest(BaseModel):
    name: str
    sub_area_id: UUID | None = None
    razorpay_account_id: str | None = None

class UpdateShopRequest(BaseModel):
    name: str | None = None
    sub_area_id: UUID | None = None
    razorpay_account_id: str | None = None
    is_active: bool | None = None
    is_accepting_orders: bool | None = None

class CreateStaffRequest(BaseModel):
    username: str
    password: str
    shop_id: UUID

class ResetStaffPasswordRequest(BaseModel):
    new_password: str
    master_pin: str
    totp_code: str

class CreateAdminAccountRequest(BaseModel):
    username: str
    password: str
    master_pin: str
    admin_phone: str | None = None
    auth_master_pin: str
    auth_totp_code: str

class AdminShopResponse(BaseModel):
    id: UUID
    name: str
    sub_area_id: UUID | None = None
    sub_area_name: str = "Unassigned"
    razorpay_account_id: str | None
    is_active: bool
    is_accepting_orders: bool
    hours_configured: bool = False   # False: no opening hours, so closed for online orders
    total_orders_count: int = 0
    total_revenue: Decimal = Decimal("0.00")
    created_at: datetime

    class Config:
        from_attributes = True

class AdminStaffResponse(BaseModel):
    id: UUID
    username: str
    shop_id: UUID
    shop_name: str
    created_at: datetime

    class Config:
        from_attributes = True

class ToggleAllShopsRequest(BaseModel):
    is_accepting_orders: bool

class MenuItemOverrideRequest(BaseModel):
    is_available: bool

class PlatformAnalyticsResponse(BaseModel):
    total_platform_revenue: Decimal
    total_orders_placed: int
    active_shops_count: int
    total_shops_count: int
    average_order_value: Decimal = Decimal("0.00")
    recent_orders_velocity: int = 0
    revenue_by_shop: list[dict]
    orders_by_status: dict
