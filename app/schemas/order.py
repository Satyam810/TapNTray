from pydantic import BaseModel
from decimal import Decimal
from datetime import datetime
from uuid import UUID

class MenuItemResponse(BaseModel):
    id: UUID
    name: str

    class Config:
        from_attributes = True

class OrderItemResponse(BaseModel):
    id: UUID
    qty: int
    price_at_order_time: Decimal
    variant_name: str | None = None
    menu_item: MenuItemResponse

    class Config:
        from_attributes = True

class OrderResponse(BaseModel):
    id: UUID
    student_reg_no: str
    phone_number: str | None
    shop_id: UUID
    status: str
    order_number: int | None
    pickup_code: str | None
    pickup_time: datetime | None
    ready_by: datetime | None = None
    pickup_deadline: datetime | None = None
    paid_at: datetime | None = None
    # When the order entered its current board column (Start / Ready tap), from the audit log.
    # Only the vendor's Preparing and Ready lists fill it; the dashboard's cooking bar and
    # "waiting N min" use it.
    status_since: datetime | None = None
    razorpay_payment_link_id: str | None
    checkout_amount: Decimal | None
    created_at: datetime
    updated_at: datetime
    order_items: list[OrderItemResponse]

    class Config:
        from_attributes = True
