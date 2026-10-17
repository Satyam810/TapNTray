import logging
from fastapi import FastAPI, Request, Response, status
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, JSONResponse
from contextlib import asynccontextmanager

from app.core.config import settings, validate_database_target, validate_production_secrets
from app.core.monitoring import init_sentry
from app.jobs.scheduler import build_scheduler

# Import routers
from app.api.health import router as health_router
from app.api.webhook import router as webhook_router
from app.api.razorpay_webhook import router as razorpay_webhook_router
from app.api.auth import router as auth_router
from app.api.orders import router as orders_router
from app.api.shop import router as shop_router
from app.api.shop_controls import router as shop_controls_router
from app.api.shop_slots import router as shop_slots_router
from app.api.shop_settings import router as shop_settings_router
from app.api.shop_reports import router as shop_reports_router
from app.api.audit_log import router as audit_log_router
from app.api.menu import router as menu_router, admin_router as admin_menu_router
from app.api.admin import router as admin_router
from app.api.admin_areas import router as admin_areas_router
from app.api.admin_shops import router as admin_shops_router
from app.api.admin_staff import router as admin_staff_router
from app.api.admin_menu_import import router as admin_menu_import_router
from app.api.admin_orders import router as admin_orders_router, refunds_router as admin_refunds_router
from app.api.admin_platform import router as admin_platform_router
from app.api.admin_leads import router as admin_leads_router
from app.api.admin_billing import router as admin_billing_router
from app.site.pages import router as site_router

logger = logging.getLogger("app.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Refuse to boot in production with placeholder or default secrets
    validate_production_secrets(settings)
    # Refuse to run a dev/test process against the production database
    validate_database_target(settings)
    # Error reporting (SENTRY_DSN); events are scrubbed of phones, tokens and payment ids
    init_sentry()

    # Schema changes are applied only by `alembic upgrade head` (release step), never at startup.

    import asyncio
    import app.api.webhook as wh
    wh.whatsapp_queue = asyncio.Queue()
    worker_task = asyncio.create_task(wh.whatsapp_queue_worker())

    # The one scheduler: every background job, each guarded by a Postgres advisory lock
    scheduler = build_scheduler()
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
    # setdefault: a route may set a stricter policy (the public website, app/site/pages.py)
    response.headers.setdefault("Content-Security-Policy", (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https:;"
    ))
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
app.include_router(razorpay_webhook_router)
app.include_router(auth_router)
app.include_router(orders_router)
app.include_router(shop_router)
app.include_router(shop_controls_router)
app.include_router(shop_slots_router)
app.include_router(shop_settings_router)
app.include_router(shop_reports_router)
app.include_router(audit_log_router)
app.include_router(menu_router)
app.include_router(admin_router)
app.include_router(admin_areas_router)
app.include_router(admin_shops_router)
app.include_router(admin_staff_router)
app.include_router(admin_menu_router)
app.include_router(admin_menu_import_router)
app.include_router(admin_orders_router)
app.include_router(admin_refunds_router)
app.include_router(admin_platform_router)
app.include_router(admin_leads_router)
app.include_router(admin_billing_router)
app.include_router(site_router)

@app.get("/receipt/{order_id}", include_in_schema=False)
async def redirect_receipt(order_id: str):
    return RedirectResponse(url=f"/orders/receipt/{order_id}")

# Mount static files last so API routes take priority
app.mount("/", StaticFiles(directory="static", html=True), name="static")
