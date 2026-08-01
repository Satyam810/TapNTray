import enum

class OrderStatus(str, enum.Enum):
    pending_vendor = "pending_vendor"
    rejected = "rejected"
    vendor_expired = "vendor_expired"
    awaiting_payment = "awaiting_payment"
    payment_expired = "payment_expired"
    scheduled_awaiting_payment = "scheduled_awaiting_payment"
    scheduled = "scheduled"
    confirmed = "confirmed"
    preparing = "preparing"
    ready = "ready"
    picked_up = "picked_up"
    abandoned = "abandoned"
    cancelled = "cancelled"
