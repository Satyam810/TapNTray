# Tap N Tray — Zero-Download WhatsApp Campus Food Pre-Ordering & Queue Optimization Platform

> **Technical Specification, Architectural Blueprint & Complete System Documentation**  
> *Built with FastAPI, Async SQLAlchemy 2.0, PostgreSQL, Meta WhatsApp Cloud API, Razorpay Route, and Vanilla Glassmorphic Web Frontends.*

---

##  EXECUTIVE SUMMARY & CORE MISSION

**Tap N Tray** is an enterprise-grade, zero-download food pre-ordering and canteen queue management platform designed specifically for university campuses. 

### The Problem
During peak campus lunch hours (12:00 PM – 2:00 PM), thousands of students flood campus food courts, leading to extreme counter overcrowding, prolonged wait times, missed classes, delayed vendor preparation, cash-handling bottlenecks, and order errors.

### The Solution
Tap N Tray eliminates lunch-rush crowding by transforming **WhatsApp** into an interactive food ordering menu. Students pre-order food from any canteen on campus directly over WhatsApp without downloading any mobile app. Vendors manage incoming orders via a real-time web dashboard with audio-visual alerts, digital payment confirmation, and camera-based QR code pickup verification.

---

## TECH STACK & SYSTEM ARCHITECTURE

```text
               +---------------------------------------------------+
               |            STUDENTS / CUSTOMERS                   |
               |      (Meta WhatsApp Cloud API Interface)           |
               +-------------------------+-------------------------+
                                         |
                                         v
               +---------------------------------------------------+
               |          FASTAPI ASYNCHRONOUS BACKEND             |
               |  (Python 3.11+, Uvicorn, Pydantic v2, Asyncpg)    |
               +----+--------------------+--------------------+----+
                    |                    |                    |
                    v                    v                    v
+-------------------+---+      +---------+---------+      +---+-------------------+
|  POSTGRESQL DB        |      | RAZORPAY PAYMENT  |      | VENDOR & ADMIN UI     |
|  (Neon / Render)      |      | ROUTE & WEBHOOKS  |      | (SSE Real-Time Alerts,|
|  3-Tier Hierarchy     |      | (Split Settlements|      | Camera QR Scanner,    |
|  Soft-Delete System   |      | & HMAC SHA256)    |      | 2FA TOTP Protection)  |
+-----------------------+      +-------------------+      +-----------------------+
```

### Backend & Database Layer
- **Language & Runtime**: Python 3.11+
- **Web Framework**: FastAPI (Async ASGI architecture)
- **Database ORM**: SQLAlchemy 2.0 (Declarative Async ORM with `AsyncSession` & `asyncpg`)
- **Database Engine**: PostgreSQL (Neon-compatible schema) with SQLite local testing fallback
- **Data Schemas & Validation**: Pydantic v2 & Pydantic-Settings
- **State Persistence**: PostgreSQL JSON column with `copy.deepcopy` & SQLAlchemy `flag_modified`

### External Integrations
- **WhatsApp Integration**: Meta WhatsApp Business Cloud API (Supports Native Interactive `List` Messages, `Reply Buttons`, and Plain-Text Fallbacks)
- **Payment Gateway**: Razorpay Payment Links API + Multi-Vendor Linked Account Routing (Razorpay Route) + HMAC SHA256 Webhook Verification (`POST /webhook/razorpay`)

### Frontend Dashboards
- **Tech Stack**: Vanilla HTML5, Modern CSS3 (Variables, Flexbox, Grid, Glassmorphism), ES6 JavaScript
- **Live Updates**: Server-Sent Events (SSE) `/orders/events` for instant vendor order alerts
- **QR Code Engine**: Client-side `QRious` canvas rendering & HTML5 Camera QR Code Scanner (`jsQR`)

---

## CAMPUS DATA STRUCTURE & 3-TIER HIERARCHY

Tap N Tray utilizes a **100% data-driven, 3-tier location hierarchy** that maps any university campus into structured, easily browsable navigation layers:

$$\text{Area (Campus Zone)} \longrightarrow \text{Sub-Area (Block / Complex)} \longrightarrow \text{Shop (Vendor Outlet)} \longrightarrow \text{Category} \longrightarrow \text{Menu Item / Variant}$$

```text
6 Campus Areas (Zones)
├── 1. Boys Hostel
│   ├── BH1  ---> [Cafe D Vibes, Hangouts, Hungry Panda, Pakka Adda, Tripti]
│   ├── BH4  ---> [Chicago Delights, Fuel Stop]
│   └── BH6  ---> [Amul, Daily Dose]
├── 2. CSE Block ---> [CSE Block Outlet, Nescafe]
├── 3. Food Square ---> [Dominos, Hero Cycle, Waffle World...]
├── 4. Girls Hostel ---> [GH1, GH2, GH6 Outlets]
├── 5. Uni-Hospital ---> [Hospital Outlets, Kitchen Ette, Nescafe]
└── 6. UniMall ---> [Multi-cuisine Outlets]
```

### Full-Scale Campus Data Metrics
- **Total Areas (Zones)**: 6
- **Total Sub-Areas (Blocks)**: 13
- **Total Physical Shop Outlets**: 57 (representing 54 unique vendor brands)
- **Total Menu Categories**: 387
- **Total Active Menu Items & Variants**: 3,559 unique items
- **Data Ingestion Engine**: `scripts/seed_from_excel.py` (Ingests data directly from `Project2_merged_data.xlsx` with normalized string deduplication and random secure vendor credentials generation).

---

## DETAILED FEATURE INVENTORY

### 1. WhatsApp Student Chatbot (`app/bot/`, `app/api/webhook.py`, `app/services/whatsapp.py`)
- **Dynamic Multi-Tier Location Navigation**: Allows students to browse Area $\rightarrow$ Sub-Area $\rightarrow$ Shop $\rightarrow$ Category without typing shop names manually.
- **Menu Pagination**: 15-item maximum page size with `Page X of Y` headers, `next`/`prev` commands, and clear pagination bounds.
- **Native Interactive UI & Plain-Text Fallbacks**: Automatically renders Meta WhatsApp Cloud API native `List` and `Button` messages for variant selection, with seamless fallback to numbered text options if WhatsApp API credentials are unavailable or if student devices do not support interactive payloads.
- **Dynamic Pizza Topping Add-On Flow**: Automatically detects items in pizza-related categories and checks if the shop has an active `Toppings` category. If so, immediately prompts the student with an optional topping step and adds both the pizza and selected topping as separate line items to the cart.
- **Conversation State Persistence**: Stores session state in PostgreSQL/SQLite `conversation_state` table using `copy.deepcopy` and `flag_modified` to guarantee zero state corruption.
- **Automatic Flow Resets**: Automatically resets state to welcome screen if student sends `"hi"` or `"hello"` mid-flow, or if the session remains inactive for more than 15 minutes.

### 2. Core Order Lifecycle & Vendor Dashboard (`app/api/orders.py`, `static/dashboard.html`)
- **State Machine**: Tracks order progression across 7 distinct states:
  $$\text{pending\_vendor} \longrightarrow \text{awaiting\_payment} \longrightarrow \text{confirmed} \longrightarrow \text{ready} \longrightarrow \text{picked\_up}$$
  $$\text{(With failure branches: } \text{vendor\_expired}, \text{payment\_expired}, \text{rejected}, \text{abandoned}\text{)}$$
- **Live SSE Event Stream**: Real-time push notification stream (`GET /orders/events`) delivering instant audio-visual chime alerts to vendor web dashboards upon new order arrival.
- **Vendor Action Buttons**: One-click actions for vendors to **Accept**, **Reject**, **Mark Ready**, **Mark Picked Up**, and **Mark Unclaimed/Abandoned**.
- **Digital QR Receipt**: Generates a public HTML receipt (`/orders/receipt/{order_id}`) with client-side canvas QR code containing an encrypted 32-character pickup token (`Order.pickup_token`).
- **Camera QR Scanner**: Integrated HTML5 web camera scanner on the vendor dashboard (`POST /orders/verify-pickup`) allowing vendors to scan student phone screens to instantly verify and mark orders as collected.
- **Automated Background Timeout Engine**: `auto_expire_orders()` background task running every 30 seconds:
  - **2-Minute Vendor Accept Timeout**: Automatically expires unaccepted orders to prevent student funds from being trapped.
  - **3-Minute Payment Window**: Cancels unpaid Razorpay payment links if student fails to complete payment within 3 minutes of vendor acceptance.
  - **30-Minute Pickup Timeout**: Marks unclaimed ready orders as `abandoned`.

### 3. Razorpay Multi-Vendor Payment Routing (`app/services/payment.py`)
- **Dynamic Payment Link Creation**: Calls Razorpay's Payment Links API to generate unique UPI/Card payment links (`create_razorpay_payment_link`).
- **Gateway Fee Calculation**: Automatically calculates convenience fee (`item_total / (1 - fee_rate)`).
- **Split Settlement (Razorpay Route)**: Injects merchant linked account IDs (`Shop.razorpay_account_id`) into Razorpay payloads so revenue is split and settled directly to individual vendor bank accounts.
- **HMAC SHA256 Signature Verification**: `POST /webhook/razorpay` validates `X-Razorpay-Signature` against `RAZORPAY_WEBHOOK_SECRET`. Valid webhooks automatically transition orders to `confirmed`, trigger SSE dashboard refresh, log audit history, and notify the student over WhatsApp.

### 4. Super Admin Panel & Multi-Tenant Security (`app/api/admin.py`, `static/admin.html`)
- **JWT Bearer Authentication**: Secure token-based admin access.
- **2-Factor Authentication (TOTP 2FA)**: Enforces Google Authenticator 2FA (`pyotp`) for all administrative actions.
- **Single-Use Emergency Recovery Codes**: Generates bcrypt-hashed backup emergency recovery codes consumed upon use.
- **IP Lockout Rate Limiting**: Database-backed rate limiter (`app/core/rate_limiter.py`) locking out IPs after 5 failed login attempts within 15 minutes.
- **Global Master Emergency Shutdown**: Allows Super Admin to instantly pause or resume order acceptance campus-wide (`POST /admin/shops/toggle-all-status`).
- **Audit Logging**: Comprehensive audit trail (`app/models/audit_log.py`) recording every order placement, status transition, vendor action, and admin configuration change.

### 5. Public Landing Page & Open APIs (`app/api/public.py`, `static/index.html`)
- **Live Campus Status Ticker**: `GET /api/v1/campus-status` returns real-time statistics (total open shops, active areas, sub-areas, menu items).
- **Featured Dish Explorer**: `GET /api/v1/featured-dishes` provides public dish searching and menu exploration.
- **Glassmorphic Landing UI**: Modern UI featuring a live interactive WhatsApp simulator, system benefits, security compliance badges, and responsive navigation.

---

## SYSTEM CONFIGURATION & OPERATIONAL SETTINGS

All tunable timeouts and operational thresholds are centralized in `app/core/config.py` using Pydantic Settings:

```python
class Settings(BaseSettings):
    # System Operational Parameters
    VENDOR_ACCEPT_TIMEOUT_MINUTES: int = 2        # Vendor accept window before auto-expiry
    PAYMENT_WINDOW_MINUTES: int = 3               # Razorpay payment link window before cancellation
    ORDER_PICKUP_TIMEOUT_MINUTES: int = 30        # Pickup window before marking ready order abandoned
    MENU_PAGINATION_PAGE_SIZE: int = 15           # Maximum menu items per WhatsApp page
    SESSION_STALENESS_TIMEOUT_MINUTES: int = 15   # Conversation inactivity reset window
    ADMIN_LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5  # Max failed admin logins before IP lockout
    ADMIN_LOGIN_RATE_LIMIT_WINDOW_MINUTES: int = 15 # Admin IP lockout duration
```

---

## COMPLETE API ROUTE REGISTRY

The application exposes **45 production API routes** across 8 logical modules:

```text
==========================================================================
 COMPLETE FASTAPI OPENAPI ROUTE REGISTRY (45 ENDPOINTS)
==========================================================================

── Super Admin & Governance (/admin) ─────────────────────────────────────
01. [POST] /admin/accounts                    -> Create Super Admin Account
02. [GET]  /admin/analytics                   -> Platform Analytics & Revenue
03. [GET]  /admin/analytics/export            -> Export Sales Analytics CSV
04. [GET]  /admin/audit-logs                  -> List Platform Audit Trail
05. [GET]  /admin/audit-logs/export           -> Export Audit Logs CSV
06. [POST] /admin/login                       -> Admin Login (Password + 2FA)
07. [GET]  /admin/menu-items                  -> Global Menu Item Listing
08. [POST] /admin/menu-items/{id}/toggle-availability -> Toggle Dish In-Stock Status
09. [GET]  /admin/shops                       -> List Campus Shops
10. [POST] /admin/shops                       -> Register New Campus Shop
11. [POST] /admin/shops/toggle-all-status     -> Master Emergency Shutdown Toggle
12. [PUT]  /admin/shops/{id}                  -> Update Shop & Razorpay Merchant ID
13. [POST] /admin/shops/{id}/toggle-status    -> Toggle Individual Shop Status
14. [GET]  /admin/staff                       -> List Vendor Staff Accounts
15. [POST] /admin/staff                       -> Create Vendor Staff Account
16. [POST] /admin/staff/{id}/reset-password   -> Reset Vendor Password
17. [POST] /admin/verify-pin                  -> Verify 2FA TOTP Code

── Public Landing Page & Dish Explorer (/api/v1) ─────────────────────────
18. [GET]  /api/v1/campus-status              -> Live Campus Outlets & Item Counts
19. [GET]  /api/v1/featured-dishes             -> Public Dish Explorer & Search

── Audit Logging (/audit-log) ────────────────────────────────────────────
20. [GET]  /audit-log                         -> Vendor Shop Audit Trail

── Staff & Vendor Authentication (/auth) ─────────────────────────────────
21. [POST] /auth/login                        -> Vendor Staff JWT Login

── Core System Health (/health) ──────────────────────────────────────────
22. [GET]  /health                            -> System & Database Health Check

── Menu Management (/menu) ───────────────────────────────────────────────
23. [GET]  /menu                              -> Get Vendor Menu Items
24. [POST] /menu                              -> Add Vendor Menu Item
25. [GET]  /menu/public/search                -> Public Menu Search API
26. [DELETE] /menu/{item_id}                  -> Soft-Delete Menu Item
27. [PUT]  /menu/{item_id}                    -> Update Menu Item Details

── Order Lifecycle & Pickup Verification (/orders) ────────────────────────
28. [GET]  /orders/confirmed                  -> Vendor Confirmed Orders Queue
29. [GET]  /orders/events                     -> SSE Real-Time Order Event Stream
30. [GET]  /orders/pending                    -> Vendor Pending Orders Queue
31. [GET]  /orders/ready                      -> Vendor Ready Orders Queue
32. [GET]  /orders/receipt/{order_id}         -> Public HTML Digital QR Receipt
33. [POST] /orders/verify-pickup              -> Camera QR Code Pickup Verification
34. [POST] /orders/{order_id}/accept          -> Accept Pending Order & Send Payment Link
35. [POST] /orders/{order_id}/dev-mark-paid   -> Development Test Payment Endpoint
36. [POST] /orders/{order_id}/mark-abandoned  -> Mark Order Unclaimed / Abandoned
37. [POST] /orders/{order_id}/mark-picked-up  -> Mark Order Collected / Picked Up
38. [POST] /orders/{order_id}/mark-ready      -> Mark Order Prepared & Ready for Pickup
39. [POST] /orders/{order_id}/reject          -> Reject Pending Order

── Vendor Shop Settings (/shop) ──────────────────────────────────────────
40. [GET]  /shop/analytics                    -> Individual Vendor Revenue & Stats
41. [GET]  /shop/status                       -> Get Shop Open/Closed Status
42. [POST] /shop/toggle-accepting-orders      -> Toggle Shop Accepting Orders

── Webhooks & Integrations (/webhook) ────────────────────────────────────
43. [GET]  /webhook/whatsapp                  -> Meta WhatsApp Webhook Verification
44. [POST] /webhook/whatsapp                  -> Meta WhatsApp Message Handler Engine
45. [POST] /webhook/razorpay                  -> Razorpay HMAC Signature Payment Webhook
```

---

## DATABASE SCHEMA DESIGN & SOFT-DELETE PATTERN

The system adheres strictly to a **soft-delete pattern (`is_active: bool`)** across all models to ensure historical order records, audit trails, and revenue reports remain intact:

```text
+-------------------+        +-------------------+        +-------------------+
|      areas        |        |    sub_areas      |        |      shops        |
+-------------------+        +-------------------+        +-------------------+
| id (UUID, PK)     |<-------| id (UUID, PK)     |<-------| id (UUID, PK)     |
| name (VARCHAR)    |        | area_id (FK)      |        | sub_area_id (FK)  |
| is_active (BOOL)  |        | name (VARCHAR)    |        | name (VARCHAR)    |
+-------------------+        | is_active (BOOL)  |        | rzp_acct_id (STR) |
                             +-------------------+        | is_active (BOOL)  |
                                                          +---------+---------+
                                                                    |
                                                                    v
+-------------------+        +-------------------+        +---------+---------+
|    order_items    |        |      orders       |        |    categories     |
+-------------------+        +-------------------+        +-------------------+
| id (UUID, PK)     |        | id (UUID, PK)     |        | id (UUID, PK)     |
| order_id (FK)     |------->| shop_id (FK)      |<-------| shop_id (FK)      |
| menu_item_id (FK) |        | order_number (INT)|        | name (VARCHAR)    |
| qty (INT)         |        | status (ENUM)     |        | is_active (BOOL)  |
| price_at_order (DEC)       | pickup_token (STR)|        +---------+---------+
+-------------------+        | checkout_amt (DEC)|                  |
                             +-------------------+                  v
                                                          +-------------------+
                                                          |    menu_items     |
                                                          +-------------------+
                                                          | id (UUID, PK)     |
                                                          | category_id (FK)  |
                                                          | name (VARCHAR)    |
                                                          | variant (VARCHAR) |
                                                          | current_price(DEC)|
                                                          | is_active (BOOL)  |
                                                          +-------------------+
```

---

## GETTING STARTED & LOCAL DEVELOPMENT

### 1. Prerequisites
- Python 3.11+
- Virtualenv (`python -m venv venv`)
- PostgreSQL (or local SQLite fallback)

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/Satyam810/TapNTray.git
cd TapNTray

# Create and activate virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: .\venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Environment Setup
Create a `.env` file in the root directory:
```env
DATABASE_URL=sqlite+aiosqlite:///./test_tapntray.db
SECRET_KEY=your_super_secret_jwt_key_here
RAZORPAY_KEY_ID=rzp_test_placeholder
RAZORPAY_KEY_SECRET=rzp_secret_placeholder
RAZORPAY_WEBHOOK_SECRET=rzp_webhook_placeholder
WHATSAPP_PHONE_NUMBER_ID=placeholder
WHATSAPP_ACCESS_TOKEN=placeholder
WHATSAPP_WEBHOOK_VERIFY_TOKEN=placeholder
```

### 4. Seeding

Seeding is a manual, one-time step. It does not run when the app or the Docker container starts.

1. Put the campus spreadsheet at `data/Project2_merged_data.xlsx` (the `data/` folder is gitignored).
2. Run migrations, then the seed script:

```bash
alembic upgrade head
python -m scripts.seed_from_excel
```

Logins for newly created vendor staff are written to `data/vendor_credentials.csv` (gitignored). The script prints only that file path, never the passwords. Hand the credentials to vendors securely, then delete the file.

### 5. Application Launch
```bash
# Start FastAPI development server
uvicorn app.main:app --reload --port 8000
```

Access the interactive API documentation at `http://127.0.0.1:8000/docs` or the landing page at `http://127.0.0.1:8000`.

---

## SUMMARY OF VERIFICATION & SYSTEM INTEGRITY

The codebase has undergone exhaustive end-to-end audit verification:
- **Deduplication Audit**: Successfully purged 2,490 duplicate menu items, standardizing PostgreSQL database at 3,559 unique menu items and variants.
- **Physical Outlet Verification**: Verified dual outlet instances (`Kitchen Ette`, `Nescafe`, `Tripti`) as legitimate physical campus locations under distinct Sub-Areas.
- **Legacy Cleanup**: Completely dropped legacy `food_courts` table and foreign key columns across DB and Python codebase.
- **Payment Verification**: Verified signature checks on `POST /webhook/razorpay` (returns HTTP 400 on invalid signatures and HTTP 200 on valid signatures).
- **Regression Suite**: 100% test pass rate across all automated audit suites (`scratch/full_audit_part2.py` and `scratch/verify_razorpay_webhook.py`).
