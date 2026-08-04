import logging
from fastapi import FastAPI, Request, Response, status
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, JSONResponse
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

logger = logging.getLogger("app.main")

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import Order, OrderStatus, AuditLog
from app.services.whatsapp import send_whatsapp_message
from app.services.payment import cancel_razorpay_payment_link
from app.core.events import manager

# Import routers
from app.api.health import router as health_router
from app.api.webhook import router as webhook_router
from app.api.auth import router as auth_router
from app.api.orders import router as orders_router
from app.api.shop import router as shop_router
from app.api.audit_log import router as audit_log_router
from app.api.menu import router as menu_router
from app.api.admin import router as admin_router
from app.api.public import router as public_router


async def auto_expire_orders():
    """
    Background job that runs periodically to:
    1. Check for orders with status pending_vendor created more than 2 minutes ago, and marks them as auto-expired.
    2. Check for orders with status awaiting_payment whose payment window has closed (updated_at > PAYMENT_WINDOW_MINUTES),
       marks them payment_expired, and cancels their Razorpay payment links.
    3. Check for orders with status ready whose pickup window has closed (updated_at > ORDER_PICKUP_TIMEOUT_MINUTES),
       marks them abandoned, notifies live dashboard, and alerts the customer via WhatsApp.
    """
    now_utc = datetime.now(timezone.utc)
    cutoff_vendor = now_utc - timedelta(minutes=settings.VENDOR_ACCEPT_TIMEOUT_MINUTES)
    cutoff_payment = now_utc - timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
    cutoff_pickup = now_utc - timedelta(minutes=settings.ORDER_PICKUP_TIMEOUT_MINUTES)
    
    async with AsyncSessionLocal() as db:
        try:
            # 1. Vendor Expiry Check
            stmt_vendor = select(Order).where(
                Order.status == OrderStatus.pending_vendor,
                Order.created_at < cutoff_vendor
            )
            res_vendor = await db.execute(stmt_vendor)
            expired_vendor_orders = res_vendor.scalars().all()
            
            for order in expired_vendor_orders:
                order.status = OrderStatus.vendor_expired
                audit = AuditLog(
                    order_id=order.id,
                    staff_id=None,
                    action="auto_expired"
                )
                db.add(audit)
                
                student_phone = order.phone_number or "+19876543210"
                msg = f"Your order #{order.order_number} has expired as the shop did not accept it within 2 minutes."
                await send_whatsapp_message(student_phone, msg)
                
            if expired_vendor_orders:
                print(f"Auto-expired {len(expired_vendor_orders)} pending vendor orders.")
 
            # 2. Payment Window Expiry Check
            stmt_payment = select(Order).where(
                Order.status.in_([OrderStatus.awaiting_payment, OrderStatus.scheduled_awaiting_payment]),
                Order.updated_at < cutoff_payment
            )
            res_payment = await db.execute(stmt_payment)
            expired_payment_orders = res_payment.scalars().all()
            
            for order in expired_payment_orders:
                order.status = OrderStatus.payment_expired
                audit = AuditLog(
                    order_id=order.id,
                    staff_id=None,
                    action="payment_expired"
                )
                db.add(audit)
                
                # Attempt to cancel Razorpay payment link
                if order.razorpay_payment_link_id:
                    try:
                        await cancel_razorpay_payment_link(order.razorpay_payment_link_id)
                    except Exception as e:
                        print(f"Failed to cancel payment link {order.razorpay_payment_link_id} for order {order.id}: {e}")
                
                student_phone = order.phone_number or "+19876543210"
                msg = f"Your payment window for order #{order.order_number} has closed. Please re-order if you still wish to purchase."
                await send_whatsapp_message(student_phone, msg)
                
            if expired_payment_orders:
                print(f"Auto-expired {len(expired_payment_orders)} unpaid orders.")
 
            # 3. Pickup Timeout Expiry Check (Abandoned)
            stmt_pickup = select(Order).where(
                Order.status == OrderStatus.ready,
                Order.updated_at < cutoff_pickup
            )
            res_pickup = await db.execute(stmt_pickup)
            abandoned_orders = res_pickup.scalars().all()
            
            for order in abandoned_orders:
                order.status = OrderStatus.abandoned
                audit = AuditLog(
                    order_id=order.id,
                    staff_id=None,
                    action="abandoned"
                )
                db.add(audit)
                
                # Notify live dashboard of changes (removes order from Ready list)
                manager.notify(order.shop_id, "refresh")
                
                student_phone = order.phone_number or "+19876543210"
                msg = f"Your order #{order.order_number} was not collected within the pickup window and has been marked as unclaimed. Please contact the shop if this is a mistake."
                await send_whatsapp_message(student_phone, msg)
                
            if abandoned_orders:
                print(f"Auto-marked {len(abandoned_orders)} ready orders as abandoned.")

            # 4. Scheduled Orders Auto-Activation (~20 min before slot start)
            ist = timezone(timedelta(hours=5, minutes=30))
            now_ist = datetime.now(ist)
            
            stmt_sched = select(Order).where(
                Order.status == OrderStatus.scheduled,
                Order.scheduled_slot_start.is_not(None)
            )
            sched_res = await db.execute(stmt_sched)
            scheduled_orders = sched_res.scalars().all()
            
            auto_activated_count = 0
            for order in scheduled_orders:
                try:
                    h, m = map(int, order.scheduled_slot_start.split(":"))
                    sched_date = order.scheduled_date.date() if hasattr(order.scheduled_date, "date") else order.scheduled_date
                    slot_start_dt = datetime.combine(sched_date, datetime.min.time().replace(hour=h, minute=m), tzinfo=ist)
                    
                    if now_ist >= (slot_start_dt - timedelta(minutes=20)):
                        order.status = OrderStatus.confirmed
                        audit = AuditLog(
                            order_id=order.id,
                            staff_id=None,
                            action="auto_activated_prep"
                        )
                        db.add(audit)
                        manager.notify(order.shop_id, "refresh")
                        auto_activated_count += 1
                except Exception as e:
                    print(f"Error checking auto-activation for order {order.id}: {e}")

            if auto_activated_count > 0:
                print(f"Auto-activated {auto_activated_count} scheduled orders into confirmed preparing state.")

            # 5. Scheduled Student Reminder (~10 min before slot start)
            stmt_remind = select(Order).where(
                Order.status.in_([OrderStatus.scheduled, OrderStatus.confirmed, OrderStatus.preparing, OrderStatus.ready]),
                Order.reminder_sent == False,
                Order.scheduled_slot_start.is_not(None)
            )
            remind_res = await db.execute(stmt_remind)
            remind_orders = remind_res.scalars().all()

            for order in remind_orders:
                try:
                    h, m = map(int, order.scheduled_slot_start.split(":"))
                    sched_date = order.scheduled_date.date() if hasattr(order.scheduled_date, "date") else order.scheduled_date
                    slot_start_dt = datetime.combine(sched_date, datetime.min.time().replace(hour=h, minute=m), tzinfo=ist)

                    if now_ist >= (slot_start_dt - timedelta(minutes=10)):
                        order.reminder_sent = True
                        student_phone = order.phone_number or "+19876543210"
                        order_ref = order.order_number or str(order.id)[-6:].upper()
                        msg = f"Reminder: Your scheduled order #{order_ref} for slot {order.scheduled_slot_start}-{order.scheduled_slot_end} will be ready soon!"
                        await send_whatsapp_message(student_phone, msg)
                except Exception as e:
                    print(f"Error checking reminder for order {order.id}: {e}")

            if expired_vendor_orders or expired_payment_orders or abandoned_orders or auto_activated_count > 0:
                await db.commit()
                
        except Exception as e:
            print(f"Error in auto_expiry job: {e}")
            await db.rollback()

import logging
from fastapi import Request, status
from fastapi.responses import JSONResponse, Response
from app.core.rate_limiter import cleanup_old_rate_limit_attempts

logger = logging.getLogger("app.main")

async def periodic_rate_limit_cleanup():
    """Periodic task to prune rate limit attempts older than 48 hours."""
    async with AsyncSessionLocal() as db:
        try:
            await cleanup_old_rate_limit_attempts(db, hours=48)
        except Exception as e:
            logger.error(f"Error in periodic rate limit cleanup: {e}")

async def ensure_database_schema():
    try:
        import app.models
        from app.core.database import engine
        from app.models.base import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

            raw_sqls = [
                """
                CREATE TABLE IF NOT EXISTS item_slot_overrides (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    menu_item_id UUID NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
                    slot_start_time VARCHAR(10) NOT NULL,
                    override_capacity INTEGER NOT NULL,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                    CONSTRAINT uq_item_slot_override UNIQUE (menu_item_id, slot_start_time)
                );
                """,
                "ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS default_slot_capacity INTEGER;",
                "ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS refund_eligible_after_prep BOOLEAN DEFAULT TRUE;",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_date TIMESTAMP WITH TIME ZONE;",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_start VARCHAR(10);",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS scheduled_slot_end VARCHAR(10);",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS is_advance_scheduled BOOLEAN DEFAULT FALSE;",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS reminder_sent BOOLEAN DEFAULT FALSE;",
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS refund_amount NUMERIC(10, 2);",
                "ALTER TABLE orders ALTER COLUMN status DROP DEFAULT;",
                "ALTER TABLE orders ALTER COLUMN status TYPE VARCHAR(50) USING status::text;",
                "ALTER TABLE orders ALTER COLUMN status SET DEFAULT 'pending_vendor';"
            ]
            for sql in raw_sqls:
                try:
                    await conn.execute(text(sql))
                except Exception as ex:
                    logger.info(f"Schema alter statement info: {ex}")

        # --- ENUM value injection using direct asyncpg (AUTOCOMMIT mode) ---
        # SQLAlchemy's engine.connect() starts an implicit transaction, making
        # ALTER TYPE ADD VALUE fail. Direct asyncpg.connect() uses AUTOCOMMIT.
        try:
            import asyncpg
            raw_db_url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
            raw_pg_conn = await asyncpg.connect(raw_db_url, ssl="require")
            try:
                enum_vals = [
                    "scheduled_awaiting_payment", "scheduled",
                    "abandoned", "cancelled", "vendor_expired",
                    "payment_expired"
                ]
                for val in enum_vals:
                    try:
                        await raw_pg_conn.execute(
                            f"ALTER TYPE order_status ADD VALUE IF NOT EXISTS '{val}'"
                        )
                        logger.info(f"ENUM: ensured value '{val}' in order_status")
                    except Exception as ex:
                        logger.info(f"ENUM alter '{val}' skipped: {ex}")

                # Also attempt to convert status column from ENUM to VARCHAR if still ENUM
                try:
                    await raw_pg_conn.execute("ALTER TABLE orders ALTER COLUMN status DROP DEFAULT")
                    await raw_pg_conn.execute(
                        "ALTER TABLE orders ALTER COLUMN status TYPE VARCHAR(50) USING status::text"
                    )
                    await raw_pg_conn.execute(
                        "ALTER TABLE orders ALTER COLUMN status SET DEFAULT 'pending_vendor'"
                    )
                    logger.info("orders.status column converted to VARCHAR(50) successfully")
                except Exception as ex:
                    logger.info(f"VARCHAR conversion skipped (may already be done): {ex}")
            finally:
                await raw_pg_conn.close()
        except Exception as ex:
            logger.warning(f"Direct asyncpg schema block failed: {ex}", exc_info=True)

        logger.info("Database schema synchronization completed successfully.")
    except Exception as err:
        logger.error(f"Error during database schema synchronization: {err}", exc_info=True)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure database schema is synchronized on startup
    await ensure_database_schema()

    import asyncio
    import app.api.webhook as wh
    wh.whatsapp_queue = asyncio.Queue()
    worker_task = asyncio.create_task(wh.whatsapp_queue_worker())

    # Initialize and start APScheduler on application startup
    scheduler = AsyncIOScheduler()
    scheduler.add_job(auto_expire_orders, "interval", seconds=30)
    scheduler.add_job(periodic_rate_limit_cleanup, "interval", hours=12)
    scheduler.start()
    
    yield
    
    worker_task.cancel()
    # Shutdown scheduler on application shutdown
    scheduler.shutdown()

app = FastAPI(
    title="Tap N Tray Backend API",
    description="WhatsApp-based food pre-ordering backend for college campus",
    version="0.1.0",
    lifespan=lifespan
)

# ── Security Headers Middleware ────────────────────────────────
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https:;"
    )
    return response

# ── Production Generic Exception Handler (No Stack Trace Leaks) ─
@app.exception_handler(Exception)
async def custom_global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled Server Exception on {request.method} {request.url}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An internal server error occurred. Please contact system administrator."}
    )

# Register endpoints
app.include_router(health_router)
app.include_router(webhook_router)
app.include_router(auth_router)
app.include_router(orders_router)
app.include_router(shop_router)
app.include_router(audit_log_router)
app.include_router(menu_router)
app.include_router(admin_router)
app.include_router(public_router)

@app.get("/receipt/{order_id}", include_in_schema=False)
async def redirect_receipt(order_id: str):
    return RedirectResponse(url=f"/orders/receipt/{order_id}")

# Mount static files last so API routes take priority
app.mount("/", StaticFiles(directory="static", html=True), name="static")
