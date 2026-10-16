"""Public URLs sent to students."""
import uuid

RECEIPT_BASE = "https://tapntray.onrender.com/orders/receipt"


def receipt_url(order_id: uuid.UUID) -> str:
    """The pickup QR page shown at the counter."""
    return f"{RECEIPT_BASE}/{order_id}"
