import enum

class OrderStatus(str, enum.Enum):
    pending_vendor = "pending_vendor"
    rejected = "rejected"
    vendor_expired = "vendor_expired"
    awaiting_payment = "awaiting_payment"
    payment_expired = "payment_expired"
    confirmed = "confirmed"
    preparing = "preparing"
    ready = "ready"
    picked_up = "picked_up"
    abandoned = "abandoned"
