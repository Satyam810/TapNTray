import uuid
import base64
import html
import json
import logging
import secrets
import qrcode
import qrcode.image.svg
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.orders.links import receipt_url as order_receipt_url
from app.core.config import settings
from app.core.database import get_db
from app.models import Order, OrderStatus, AuditLog, Staff, OrderItem, Shop
from app.api.deps import get_current_staff, get_optional_staff
from app.bot.slots import SLOTS_GRID, get_open_slots_for_cart
from app.schemas.order import OrderResponse
from app.services.whatsapp import send_order_whatsapp
from app.services.payment import calculate_checkout_amount, create_razorpay_refund
from app.core.events import manager
from app.bot import messages
from app.bot.notify import notify_request_accepted, notify_request_declined
from app.orders.vendor_actions import (
    NotARequest, RequestExpired, accept_request, after_vendor_cancel, cancel_by_vendor, decline_request,
)
from app.orders.transitions import ALLOWED, transition_order
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
import asyncio

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orders", tags=["Orders"])


async def move_order_or_400(db: AsyncSession, order: Order, to: OrderStatus, *, expected: set[OrderStatus],
                            detail: str, staff_id: uuid.UUID | None = None, action: str | None = None,
                            **fields) -> Order:
    """
    transition_order for an endpoint: if another request changed the order after we read it,
    answer 400 with `detail` ("{status}" = the status it has now), like the up-front status check.
    """
    moved = await transition_order(db, order.id, to, expected=expected, staff_id=staff_id, action=action, **fields)
    if moved is None:
        current = await db.scalar(select(Order.status).where(Order.id == order.id))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail.format(status=current.value))
    return moved

def verify_order_ownership(order: Order, staff: Staff) -> None:
    """
    Helper function to verify that the order belongs to the authenticated staff's shop.
    Raises 403 Forbidden if there is a mismatch.
    """
    if order.shop_id != staff.shop_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: You do not have permission to manage orders for this shop."
        )

def pickup_token_matches(order: Order, candidate) -> bool:
    """Constant-time pickup token check; False when either side is missing or not a string."""
    if not isinstance(candidate, str) or not candidate or not order.pickup_token:
        return False
    return secrets.compare_digest(candidate.encode("utf-8"), order.pickup_token.encode("utf-8"))

def authorize_staff_or_pickup_token(order: Order, staff: Optional[Staff], pickup_token: Optional[str]) -> None:
    """
    Allows the action for staff of the order's own shop, or for a caller holding the
    order's pickup token (the student). Raises 403 otherwise.
    """
    if staff is not None:
        try:
            verify_order_ownership(order, staff)
            return
        except HTTPException:
            pass

    if pickup_token_matches(order, pickup_token):
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Forbidden: You do not have permission to change this order."
    )

@router.get("/pending", response_model=list[OrderResponse])
async def get_pending_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all pending orders for the staff member's own shop.
    Includes pre-loaded order items and menu item details.
    """
    stmt = (
        select(Order)
        .where(
            Order.shop_id == staff.shop_id,
            Order.status == OrderStatus.pending_vendor
        )
        .options(
            selectinload(Order.order_items)
            .selectinload(OrderItem.menu_item)
        )
        .order_by(Order.created_at.desc())
    )
    res = await db.execute(stmt)
    orders = res.scalars().all()
    return orders

@router.get("/events")
async def get_live_events(
    staff: Staff = Depends(get_current_staff)
):
    """
    Server-Sent Events (SSE) endpoint streaming real-time alerts
    to connected vendor dashboards.
    """
    async def event_generator():
        queue = manager.subscribe(staff.shop_id)
        try:
            yield "data: connected\n\n"
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {message}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            manager.unsubscribe(staff.shop_id, queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.get("/confirmed", response_model=list[OrderResponse])
async def get_confirmed_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all confirmed orders for the staff member's own shop.
    These are orders that have been paid and are being prepared.
    """
    stmt = (
        select(Order)
        .where(
            Order.shop_id == staff.shop_id,
            Order.status == OrderStatus.confirmed
        )
        .options(
            selectinload(Order.order_items)
            .selectinload(OrderItem.menu_item)
        )
        .order_by(Order.created_at.asc())
    )
    res = await db.execute(stmt)
    orders = res.scalars().all()
    return orders

@router.get("/ready", response_model=list[OrderResponse])
async def get_ready_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all ready orders for the staff member's own shop.
    These are orders that are waiting to be picked up by customers.
    """
    stmt = (
        select(Order)
        .where(
            Order.shop_id == staff.shop_id,
            Order.status == OrderStatus.ready
        )
        .options(
            selectinload(Order.order_items)
            .selectinload(OrderItem.menu_item)
        )
        .order_by(Order.created_at.asc())
    )
    res = await db.execute(stmt)
    orders = res.scalars().all()
    return orders

@router.get("/preparing", response_model=list[OrderResponse])
async def get_preparing_orders(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """Paid orders the shop has started cooking, oldest first."""
    stmt = (
        select(Order)
        .where(Order.shop_id == staff.shop_id, Order.status == OrderStatus.preparing)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
        .order_by(Order.created_at.asc())
    )
    return (await db.execute(stmt)).scalars().all()

@router.post("/{order_id}/start-preparing", response_model=OrderResponse)
async def start_preparing_order(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Moves a paid order from New (confirmed) to Preparing. Dashboard only: the student gets no
    message for this step (docs/bot-copy.md, one message per step that matters to them).
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    verify_order_ownership(order, staff)

    detail = "Cannot start preparing. Current status is {status}."
    if order.status != OrderStatus.confirmed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail.format(status=order.status.value))
    await move_order_or_400(db, order, OrderStatus.preparing, expected={OrderStatus.confirmed},
                            detail=detail, staff_id=staff.id, action="started_preparing")
    await db.commit()
    manager.notify(order.shop_id, "refresh")

    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    return (await db.execute(stmt)).scalar_one()

@router.post("/{order_id}/accept", response_model=OrderResponse)
async def accept_order(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Accepts a pending order, updating its status to awaiting_payment.
    Records an audit log and notifies the customer via WhatsApp.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(
            selectinload(Order.order_items).selectinload(OrderItem.menu_item),
            selectinload(Order.shop)
        )
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status != OrderStatus.pending_vendor:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot accept order. Current status is {order.status.value}."
        )
        
    # Calculate item_total and checkout_amount
    item_total = sum(item.price_at_order_time * item.qty for item in order.order_items)
    checkout_amount = calculate_checkout_amount(item_total)
    
    # Accept first, then create the payment link (accept-first model): the link can only be
    # made for an accepted order, and if Razorpay fails the whole accept is rolled back.
    # No slot-limit check: accepting a request over the limit is the vendor's decision.
    try:
        short_url = await accept_request(db, order.id, staff_id=staff.id, now_utc=datetime.now(timezone.utc))
    except NotARequest:
        current = await db.scalar(select(Order.status).where(Order.id == order.id))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Cannot accept order. Current status is {current.value}.")
    except RequestExpired:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This request has expired: the student was told the shop didn't reply in time.")
    except Exception as e:
        logger.error(f"Failed to create Razorpay link for order {order.id}: {e}")
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Payment service temporarily unavailable, please try accepting again"
        )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(
            selectinload(Order.order_items).selectinload(OrderItem.menu_item),
            selectinload(Order.shop)
        )
    )
    order = (await db.execute(stmt)).scalar_one()
    
    if order.pickup_slot_id is not None:
        await notify_request_accepted(db, order, short_url)
        return order

    # Notify student (orders from the old flow)
    await send_order_whatsapp(order, messages.legacy_order_accepted_pay(order.order_number, checkout_amount, short_url))
    
    return order

@router.post("/{order_id}/reject", response_model=OrderResponse)
async def reject_order(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Rejects a pending order, updating its status to rejected.
    Records an audit log and notifies the customer via WhatsApp.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status != OrderStatus.pending_vendor:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject order. Current status is {order.status.value}."
        )
        
    # Nothing has been charged for a request, so there is nothing to refund.
    now = datetime.now(timezone.utc)
    declined = await decline_request(db, order.id, timed_out=False, staff_id=staff.id, now_utc=now)
    if declined is None:
        current = await db.scalar(select(Order.status).where(Order.id == order.id))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Cannot reject order. Current status is {current.value}.")
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one()

    await notify_request_declined(db, order, timed_out=False, now_utc=now)

    return order

@router.post("/{order_id}/mark-ready", response_model=OrderResponse)
async def mark_order_ready(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Marks a confirmed or preparing order as ready, updating its status to ready.
    Records an audit log and notifies the customer that their order is ready for pickup.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status not in (OrderStatus.confirmed, OrderStatus.preparing):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark order as ready. Current status is {order.status.value}."
        )
        
    await move_order_or_400(
        db, order, OrderStatus.ready, expected={OrderStatus.confirmed, OrderStatus.preparing},
        detail="Cannot mark order as ready. Current status is {status}.", staff_id=staff.id, action="marked_ready",
    )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one()
    
    # Notify student
    receipt_url = order_receipt_url(order.id)
    deadline = messages.clock(order.pickup_deadline) if order.pickup_deadline is not None else None
    shop = await db.get(Shop, order.shop_id)
    await send_order_whatsapp(order, messages.order_ready(order.order_number, shop.name, deadline, receipt_url))
    
    return order

@router.post("/{order_id}/mark-picked-up", response_model=OrderResponse)
async def mark_order_picked_up(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Marks a ready order as picked_up, updating its status to picked_up.
    Records an audit log (action="picked_up") and sends two closing WhatsApp messages to the customer.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status != OrderStatus.ready:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark order as picked up. Current status is {order.status.value}."
        )
        
    await move_order_or_400(
        db, order, OrderStatus.picked_up, expected={OrderStatus.ready},
        detail="Cannot mark order as picked up. Current status is {status}.", staff_id=staff.id, action="picked_up",
    )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one()
    
    await send_order_whatsapp(order, messages.picked_up(order.order_number))
    
    return order

@router.post("/{order_id}/mark-abandoned", response_model=OrderResponse)
async def mark_order_abandoned(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Marks a ready order as abandoned (manually by staff), updating its status to abandoned.
    Records an audit log (action="abandoned", staff_id=staff.id) and notifies customer via WhatsApp.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status != OrderStatus.ready:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark order as abandoned. Current status is {order.status.value}."
        )
        
    await move_order_or_400(
        db, order, OrderStatus.abandoned, expected={OrderStatus.ready},
        detail="Cannot mark order as abandoned. Current status is {status}.", staff_id=staff.id, action="abandoned",
    )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one()
    
    # Notify student
    await send_order_whatsapp(order, messages.not_collected(order.order_number))
    
    return order

async def dev_mark_order_paid(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    TEMPORARY TESTING ENDPOINT (To be removed when payment gateway integration is added).
    Directly transitions order status from awaiting_payment to confirmed.
    Records an audit log action 'confirmed'.
    """
    if settings.ENV != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found"
        )

    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status != OrderStatus.awaiting_payment:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark order as paid. Current status is {order.status.value}."
        )
        
    await move_order_or_400(
        db, order, OrderStatus.confirmed, expected={OrderStatus.awaiting_payment},
        detail="Cannot mark order as paid. Current status is {status}.", staff_id=staff.id, action="confirmed",
    )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    # Re-query order to reload expired attributes and relations
    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one()
    
    return order

# Demo-only shortcut; the route does not exist outside ENV=development.
if settings.ENV == "development":
    router.add_api_route(
        "/{order_id}/dev-mark-paid",
        dev_mark_order_paid,
        methods=["POST"],
        response_model=OrderResponse,
    )

# ── PUBLIC RECEIPT & QR VERIFICATION ENDPOINTS ───────────────────

class VerifyPickupPayload(BaseModel):
    order_id: uuid.UUID
    token: str

@router.get("/receipt/{order_id}", response_class=HTMLResponse)
async def get_receipt(order_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """
    Public student receipt page displaying order items and a dynamic QR code for pickup verification.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item), selectinload(Order.shop))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    if not order:
        return HTMLResponse("<h1>Order not found</h1>", status_code=404)
        
    def esc(value) -> str:
        return html.escape(str(value), quote=True)

    items_html = ""
    subtotal = Decimal("0.0")
    for item in order.order_items:
        item_total = item.qty * item.price_at_order_time
        subtotal += item_total
        items_html += f"""
        <div class="item-row">
            <span class="item-name">{esc(item.menu_item.name)} <span class="item-qty">x {esc(item.qty)}</span></span>
            <span class="item-price">₹{esc(f"{item_total:.2f}")}</span>
        </div>
        """
        
    qr_container_html = ""
    if order.status == OrderStatus.ready and order.pickup_token:
        try:
            qr_payload = json.dumps({"order_id": str(order.id), "token": order.pickup_token})
            factory = qrcode.image.svg.SvgPathImage
            img = qrcode.make(qr_payload, image_factory=factory)
            svg_bytes = img.to_string()
            base64_svg = base64.b64encode(svg_bytes).decode("utf-8")
            data_uri = f"data:image/svg+xml;base64,{base64_svg}"
            qr_container_html = f'<div class="qr-container"><img src="{data_uri}" alt="Pickup QR Code" style="width: 200px; height: 200px; display: block;" /></div>'
        except Exception as err:
            logger.error(f"Failed to generate QR SVG: {err}")
            qr_container_html = f'<div class="qr-container"><p style="color:#090b11; font-weight:600; font-size:0.9rem;">Token: {esc(order.pickup_token[:8])}</p></div>'
        
    html_content = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Order Receipt - Tap N Tray</title>
        <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;600;800&display=swap" rel="stylesheet">
        <style>
            :root {{
                --bg: #090b11;
                --bg-card: #151821;
                --text: #ffffff;
                --text-muted: #94a3b8;
                --accent: #10b981;
                --border: rgba(255, 255, 255, 0.08);
            }}
            * {{
                box-sizing: border-box;
                margin: 0;
                padding: 0;
            }}
            body {{
                font-family: 'Outfit', sans-serif;
                background-color: var(--bg);
                color: var(--text);
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                min-height: 100vh;
                padding: 20px;
            }}
            .receipt-card {{
                background-color: var(--bg-card);
                border: 1px solid var(--border);
                border-radius: 20px;
                padding: 32px 24px;
                width: 100%;
                max-width: 400px;
                box-shadow: 0 20px 40px rgba(0, 0, 0, 0.3);
                display: flex;
                flex-direction: column;
                align-items: center;
                position: relative;
            }}
            .brand-logo {{
                font-size: 1.4rem;
                font-weight: 800;
                color: var(--accent);
                margin-bottom: 24px;
                letter-spacing: -0.02em;
            }}
            .qr-container {{
                background: #ffffff;
                padding: 16px;
                border-radius: 16px;
                margin-bottom: 24px;
                display: flex;
                align-items: center;
                justify-content: center;
            }}
            .qr-container svg {{
                width: 200px;
                height: 200px;
                max-width: 100%;
                display: block;
            }}
            .order-number {{
                font-size: 2.2rem;
                font-weight: 800;
                color: #ffffff;
                margin-bottom: 4px;
                letter-spacing: -0.03em;
            }}
            .shop-name {{
                font-size: 1rem;
                color: var(--text-muted);
                margin-bottom: 28px;
                font-weight: 600;
            }}
            .divider {{
                width: 100%;
                height: 1px;
                border-top: 1px dashed var(--border);
                margin: 20px 0;
            }}
            .items-list {{
                width: 100%;
                margin-bottom: 16px;
            }}
            .item-row {{
                display: flex;
                justify-content: space-between;
                font-size: 0.95rem;
                margin-bottom: 12px;
                color: var(--text-muted);
            }}
            .item-name {{
                color: #e2e8f0;
            }}
            .item-qty {{
                font-weight: 600;
                color: var(--accent);
                margin-left: 6px;
            }}
            .total-row {{
                width: 100%;
                display: flex;
                justify-content: space-between;
                font-size: 1.2rem;
                font-weight: 800;
                color: #ffffff;
            }}
            .status-badge {{
                margin-top: 24px;
                background: rgba(16, 185, 129, 0.1);
                border: 1px solid rgba(16, 185, 129, 0.2);
                color: var(--accent);
                padding: 8px 16px;
                border-radius: 50px;
                font-size: 0.85rem;
                font-weight: 600;
                text-transform: uppercase;
                letter-spacing: 0.05em;
            }}
            .status-badge.picked-up {{
                background: rgba(148, 163, 184, 0.1);
                border: 1px solid rgba(148, 163, 184, 0.2);
                color: var(--text-muted);
            }}
            .status-badge.abandoned {{
                background: rgba(244, 63, 94, 0.1);
                border: 1px solid rgba(244, 63, 94, 0.2);
                color: #f43f5e;
            }}
        </style>
    </head>
    <body>
        <div class="receipt-card">
            <div class="brand-logo">TAP N TRAY</div>
            
            {qr_container_html}
            
            <div class="order-number">Order #{esc(order.order_number or "N/A")}</div>
            <div class="shop-name">{esc(order.shop.name)}</div>
            
            <div class="divider"></div>
            
            <div class="items-list">
                {items_html}
            </div>
            
            <div class="divider"></div>
            
            <div class="total-row">
                <span>Total Amount</span>
                <span>₹{esc(f"{subtotal:.2f}")}</span>
            </div>
            
            <div class="status-badge {esc(order.status.value.replace('_', '-'))}">
                {esc(order.status.value.replace('_', ' '))}
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)

@router.post("/verify-pickup")
async def verify_pickup_order(
    payload: VerifyPickupPayload,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Verifies a pickup QR token for a ready order.
    Requires authenticated staff member. Transitions status to picked_up and commits.
    """
    stmt = (
        select(Order)
        .where(Order.id == payload.order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
        
    verify_order_ownership(order, staff)
    
    if order.status == OrderStatus.picked_up:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order has already been picked up!"
        )
        
    if order.status != OrderStatus.ready:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot verify pickup. Order is currently {order.status.value}."
        )
        
    if not pickup_token_matches(order, payload.token):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid pickup token! Security verification failed."
        )
        
    await move_order_or_400(
        db, order, OrderStatus.picked_up, expected={OrderStatus.ready},
        detail="Cannot verify pickup. Order is currently {status}.", staff_id=staff.id, action="picked_up",
    )
    await db.commit()
    
    # Notify live dashboard of changes
    manager.notify(order.shop_id, "refresh")
    
    await send_order_whatsapp(order, messages.picked_up(order.order_number))
    
    return {
        "status": "success",
        "message": "Pickup verified successfully!",
        "order": {
            "id": str(order.id),
            "order_number": order.order_number,
            "status": order.status.value,
            "items_count": len(order.order_items)
        }
    }


@router.get("/scheduled/aggregated")
async def get_scheduled_orders_aggregated(
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns today's scheduled orders aggregated by slot for staff kitchen prep planning.
    """
    ist = timezone(timedelta(hours=5, minutes=30))
    today_date = datetime.now(ist).date()
    start_dt = datetime.combine(today_date, datetime.min.time(), tzinfo=timezone.utc)
    end_dt = datetime.combine(today_date, datetime.max.time(), tzinfo=timezone.utc)

    stmt = (
        select(Order)
        .where(
            Order.shop_id == staff.shop_id,
            Order.scheduled_date >= start_dt,
            Order.scheduled_date <= end_dt,
            Order.status.in_([
                OrderStatus.scheduled,
                OrderStatus.confirmed,
                OrderStatus.preparing,
                OrderStatus.ready
            ])
        )
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
        .order_by(Order.scheduled_slot_start)
    )
    orders = (await db.execute(stmt)).scalars().all()

    SLOTS_GRID = [
        ("09:00", "09:30"), ("09:30", "10:00"), ("10:00", "10:30"), ("10:30", "11:00"),
        ("11:00", "11:30"), ("11:30", "12:00"), ("12:00", "12:30"), ("12:30", "13:00"),
        ("13:00", "13:30"), ("13:30", "14:00"), ("14:00", "14:30"), ("14:30", "15:00"),
        ("15:00", "15:30"), ("15:30", "16:00"), ("16:00", "16:30"), ("16:30", "17:00")
    ]

    slots_res = []
    for s_start, s_end in SLOTS_GRID:
        slot_orders = [o for o in orders if o.scheduled_slot_start == s_start]
        item_counts = {}
        order_list = []

        for o in slot_orders:
            order_list.append({
                "id": str(o.id),
                "order_number": o.order_number,
                "status": o.status.value,
                "customer_phone": o.phone_number
            })
            for item in (o.order_items or []):
                name = item.menu_item.name if item.menu_item else "Item"
                if item.variant_name:
                    name += f" ({item.variant_name})"
                item_counts[name] = item_counts.get(name, 0) + item.qty

        slots_res.append({
            "slot_start": s_start,
            "slot_end": s_end,
            "total_orders": len(slot_orders),
            "item_aggregates": item_counts,
            "orders": order_list
        })

    return slots_res


async def calculate_and_process_order_cancellation(db: AsyncSession, order: Order, notify: bool = True) -> dict:
    """
    Calculates 90% pre-prep refund or 50% post-prep refund on eligible items,
    executes automatic Razorpay refund, updates order status to cancelled, and logs audit trail.
    notify=False when the caller (the bot) sends its own reply, so the student gets one message.
    """
    if order.status in (OrderStatus.cancelled, OrderStatus.rejected, OrderStatus.vendor_expired, OrderStatus.payment_expired):
        return {"refund_amount": Decimal("0.00"), "cancellation_type": "already_cancelled"}

    # Ensure order_items and menu_item are loaded safely
    stmt_load = (
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order_loaded = (await db.execute(stmt_load)).scalar_one_or_none()
    if order_loaded:
        order = order_loaded

    checkout_amt = order.checkout_amount or Decimal("0.00")
    refund_amt = Decimal("0.00")
    cancellation_type = "pre_prep"

    if order.status in (OrderStatus.scheduled, OrderStatus.scheduled_awaiting_payment, OrderStatus.pending_vendor, OrderStatus.confirmed):
        cancellation_type = "pre_prep"
        refund_amt = round(checkout_amt * Decimal("0.90"), 2)
    elif order.status in (OrderStatus.preparing, OrderStatus.ready, OrderStatus.abandoned):
        cancellation_type = "post_prep"
        item_refund_total = Decimal("0.00")
        for item in (order.order_items or []):
            mi = item.menu_item
            if mi and mi.refund_eligible_after_prep:
                line_total = Decimal(str(item.qty)) * item.price_at_order_time
                item_refund_total += Decimal("0.50") * line_total
        refund_amt = round(item_refund_total, 2)

    # Claim the cancellation first, from the status the refund was worked out for: a second
    # cancel (double tap, bot + dashboard) or a status change in between gets no refund here.
    if OrderStatus.cancelled not in ALLOWED[order.status]:
        return {"refund_amount": Decimal("0.00"), "cancellation_type": "already_cancelled"}
    moved = await transition_order(
        db, order.id, OrderStatus.cancelled, expected={order.status},
        action=f"cancelled_{cancellation_type}_refund_{refund_amt}", refund_amount=refund_amt,
    )
    if moved is None:
        return {"refund_amount": Decimal("0.00"), "cancellation_type": "already_cancelled"}

    refund_id = None
    if refund_amt > Decimal("0.00") and order.razorpay_payment_link_id:
        try:
            refund_id, _raw_refund_resp = await create_razorpay_refund(
                payment_id_or_link=order.razorpay_payment_link_id,
                amount=refund_amt,
                notes={"order_id": str(order.id), "cancellation_type": cancellation_type}
            )
        except Exception as err:
            logger.error(f"Failed to process Razorpay refund for order {order.id}: {err}")

    await db.commit()

    manager.notify(order.shop_id, "refresh")

    if notify:
        order_ref = order.order_number or str(order.id)[-6:].upper()
        await send_order_whatsapp(order, messages.order_cancelled(order_ref, cancellation_type, refund_amt, refund_id))

    return {
        "status": "cancelled",
        "cancellation_type": cancellation_type,
        "refund_amount": float(refund_amt),
        "refund_id": refund_id
    }


@router.post("/{order_id}/cancel")
async def cancel_order(
    order_id: uuid.UUID,
    payload: Optional[dict] = Body(None),
    staff: Optional[Staff] = Depends(get_optional_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Cancels an order and automatically processes pre-prep (90%) or post-prep (50% eligible items) refund.
    Allowed for staff of the order's shop, or with the order's pickup token: {"pickup_token": "..."}.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    authorize_staff_or_pickup_token(order, staff, (payload or {}).get("pickup_token"))

    if staff is not None and order.pickup_slot_id is not None:
        # Accept-first order cancelled by its shop: a paid order is refunded in full.
        result = await cancel_by_vendor(db, order.id, staff_id=staff.id, now_utc=datetime.now(timezone.utc))
        if result is None:
            current = await db.scalar(select(Order.status).where(Order.id == order.id))
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Cannot cancel order. Current status is {current.value}.")
        await db.commit()
        manager.notify(order.shop_id, "refresh")
        await after_vendor_cancel(db, result)
        return {"status": "cancelled", "refund_status": result.refund_status,
                "refund_id": result.razorpay_refund_id}

    res = await calculate_and_process_order_cancellation(db, order)
    return res


async def validate_reschedule_slot(db: AsyncSession, order: Order, new_slot_start, new_slot_end) -> None:
    """
    Rejects (400) a slot that is not on SLOTS_GRID, already past, or without capacity
    for this order's items on the order's scheduled date.
    """
    if (new_slot_start, new_slot_end) not in SLOTS_GRID:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown pickup slot.")

    if new_slot_start == order.scheduled_slot_start:
        # Same slot: the order's own items are already counted there, so capacity is unchanged.
        return

    ist = timezone(timedelta(hours=5, minutes=30))
    if order.scheduled_date is not None:
        target_date = order.scheduled_date.date() if hasattr(order.scheduled_date, "date") else order.scheduled_date
    else:
        target_date = datetime.now(ist).date()

    cart_items = {
        str(i): {"menu_item_id": str(item.menu_item_id), "qty": item.qty}
        for i, item in enumerate(order.order_items or [])
    }
    open_slots = await get_open_slots_for_cart(db, order.shop_id, cart_items, target_date=target_date)
    if (new_slot_start, new_slot_end) not in open_slots:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That pickup slot is full or no longer available.")


@router.post("/{order_id}/reschedule")
async def reschedule_order(
    order_id: uuid.UUID,
    payload: dict,
    staff: Optional[Staff] = Depends(get_optional_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Reschedules a scheduled order to a new open slot before prep starts.
    Requires payload: {"new_slot_start": "13:00", "new_slot_end": "13:30"}, plus "pickup_token"
    when the caller is not staff of the order's shop.
    """
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.order_items).selectinload(OrderItem.menu_item))
    )
    order = (await db.execute(stmt)).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    authorize_staff_or_pickup_token(order, staff, payload.get("pickup_token"))

    if order.status not in (OrderStatus.scheduled, OrderStatus.scheduled_awaiting_payment, OrderStatus.confirmed):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reschedule order currently in '{order.status.value}' state. Rescheduling is only allowed before preparation starts."
        )

    new_slot_start = payload.get("new_slot_start")
    new_slot_end = payload.get("new_slot_end")
    if not new_slot_start or not new_slot_end:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing new_slot_start or new_slot_end")

    await validate_reschedule_slot(db, order, new_slot_start, new_slot_end)

    order.scheduled_slot_start = new_slot_start
    order.scheduled_slot_end = new_slot_end

    audit = AuditLog(
        order_id=order.id,
        staff_id=None,
        action=f"rescheduled_{new_slot_start}_{new_slot_end}"
    )
    db.add(audit)
    await db.commit()

    manager.notify(order.shop_id, "refresh")

    order_ref = order.order_number or str(order.id)[-6:].upper()
    await send_order_whatsapp(order, messages.rescheduled(order_ref, new_slot_start, new_slot_end))

    return {
        "status": "rescheduled",
        "order_id": str(order.id),
        "scheduled_slot_start": new_slot_start,
        "scheduled_slot_end": new_slot_end
    }
