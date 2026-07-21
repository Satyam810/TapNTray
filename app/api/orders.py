import uuid
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.models import Order, OrderStatus, AuditLog, Staff, OrderItem, MenuItem
from app.api.deps import get_current_staff
from app.schemas.order import OrderResponse
from app.services.whatsapp import send_whatsapp_message
from app.services.payment import calculate_checkout_amount, create_razorpay_payment_link
from app.core.events import manager
from fastapi.responses import StreamingResponse
import asyncio

router = APIRouter(prefix="/orders", tags=["Orders"])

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
    
    # Generate Razorpay Payment Link (with linked account routing if applicable)
    phone_number = order.phone_number or "+19876543210"
    link_id, short_url = await create_razorpay_payment_link(
        order_id=order.id,
        item_total=item_total,
        checkout_amount=checkout_amount,
        phone_number=phone_number,
        razorpay_account_id=order.shop.razorpay_account_id
    )
    
    order.razorpay_payment_link_id = link_id
    order.checkout_amount = checkout_amount
    order.status = OrderStatus.awaiting_payment
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="accepted"
    )
    db.add(audit)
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
    
    # Notify student
    fee = checkout_amount - item_total
    msg = (
        f"Your order #{str(order.id)[-6:].upper()} has been accepted!\n"
        f"Item total: Rs. {item_total:.2f} + payment processing fee: Rs. {fee:.2f} = Rs. {checkout_amount:.2f}.\n"
        f"Pay here: {short_url}\n"
        f"This link expires in {settings.PAYMENT_WINDOW_MINUTES} minutes."
    )
    await send_whatsapp_message(phone_number, msg)
    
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
        
    order.status = OrderStatus.rejected
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="rejected"
    )
    db.add(audit)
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
    student_phone = order.phone_number or "+19876543210"
    msg = f"Sorry, your order #{str(order.id)[-6:].upper()} has been rejected by the vendor."
    await send_whatsapp_message(student_phone, msg)
    
    return order

@router.post("/{order_id}/mark-ready", response_model=OrderResponse)
async def mark_order_ready(
    order_id: uuid.UUID,
    staff: Staff = Depends(get_current_staff),
    db: AsyncSession = Depends(get_db)
):
    """
    Marks a confirmed order as ready, updating its status to ready.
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
    
    if order.status != OrderStatus.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark order as ready. Current status is {order.status.value}."
        )
        
    order.status = OrderStatus.ready
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="marked_ready"
    )
    db.add(audit)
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
    student_phone = order.phone_number or "+19876543210"
    msg = f"Your order #{str(order.id)[-6:].upper()} is ready! Please collect it from the counter."
    await send_whatsapp_message(student_phone, msg)
    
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
        
    order.status = OrderStatus.picked_up
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="picked_up"
    )
    db.add(audit)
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
    
    # Notify student with TWO separate sequential WhatsApp messages
    student_phone = order.phone_number or "+19876543210"
    order_ref = str(order.id)[-6:].upper()
    
    msg1 = f"Your order #{order_ref} has been successfully picked up. Thanks for using TapNTray!"
    msg2 = "Enjoy your meal! 🍽️ Hope to see you again soon."
    
    await send_whatsapp_message(student_phone, msg1)
    await send_whatsapp_message(student_phone, msg2)
    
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
        
    order.status = OrderStatus.abandoned
    
    # Write audit log with staff.id
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="abandoned"
    )
    db.add(audit)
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
    student_phone = order.phone_number or "+19876543210"
    order_ref = str(order.id)[-6:].upper()
    msg = f"Your order #{order_ref} was not collected within the pickup window and has been marked as unclaimed. Please contact the shop if this is a mistake."
    await send_whatsapp_message(student_phone, msg)
    
    return order

@router.post("/{order_id}/dev-mark-paid", response_model=OrderResponse)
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
        
    order.status = OrderStatus.confirmed
    
    # Write audit log
    audit = AuditLog(
        order_id=order.id,
        staff_id=staff.id,
        action="confirmed"
    )
    db.add(audit)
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
