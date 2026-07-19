# TapNTray Backend

A WhatsApp-based food pre-ordering backend for college campuses. Students order food courts and shops via WhatsApp, while vendors manage their orders and inventory using a dashboard.

This repository implements Task 1: Project setup + database schema, using FastAPI and asynchronous SQLAlchemy 2.0.

---

## Tech Stack

- **Python 3.11+**
- **FastAPI** (Async web framework)
- **SQLAlchemy (Async)** (ORM using SQLAlchemy 2.0 Declarative style)
- **Alembic** (Database migration tool)
- **PostgreSQL** (Neon-compatible schema)
- **Pydantic v2** (Data parsing and validation settings)

---

## Getting Started

### 1. Installation

Create a virtual environment and install the required dependencies:

```bash
# Create virtual environment
python -m venv venv

# Activate virtual environment
# On Windows:
.\venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Environment Configuration

Copy the example environment file to `.env`:

```bash
cp .env.example .env
```

Edit the `.env` file and set the `DATABASE_URL` pointing to your PostgreSQL instance (e.g. Neon):

```env
DATABASE_URL=postgresql://<username>:<password>@<neon-hostname>/<database_name>
```

*Note: The backend automatically translates synchronous `postgresql://` URIs to the asynchronous `postgresql+asyncpg://` protocol format dynamically at startup.*

### 3. Database Migrations

Apply the database migrations to set up the tables:

```bash
alembic upgrade head
```

### 4. Running the Dev Server

Start the FastAPI application:

```bash
uvicorn app.main:app --reload
```

The application will start at `http://127.0.0.1:8000`. You can visit the interactive API docs at `http://127.0.0.1:8000/docs`.

---

## Project Structure

```text
app/
  core/
    config.py       # Pydantic Settings setup (loads .env and converts sync pg urls to async)
    database.py     # Async engine & session setup (get_db dependency generator)
  models/           # SQLAlchemy 2.0 ORM models
    base.py         # Declarative Base
    food_court.py   # FoodCourt model (food_courts table)
    shop.py         # Shop model (shops table)
    menu_item.py    # MenuItem model (menu_items table)
    staff.py        # Staff model (staff table)
    order_status.py # OrderStatus Enum helper
    order.py        # Order model (orders table)
    order_item.py   # OrderItem model (order_items table)
    audit_log.py    # AuditLog model (audit_log table)
  schemas/          # Pydantic schemas (placeholder package for task 2)
  api/
    health.py       # Health check endpoint router
  main.py           # FastAPI app configuration and router registration
alembic/            # Database migration setup (autogenerate versions directory)
.env.example        # Environment variables template
requirements.txt    # Application dependencies
README.md           # Documentation
```

---

## Database Schema Overview

All tables use **server-side auto-generated UUIDv4 primary keys** (`gen_random_uuid()`) along with appropriate foreign key cascade settings and database indexes for fast query filters:

1. **`food_courts`**: College food court zones.
2. **`shops`**: Individual vendor shops located inside a food court.
3. **`menu_items`**: Food items offered by a shop (uses soft-deletes via `is_active` and stores currency-safe `Numeric(10, 2)` current prices).
4. **`staff`**: Vendor shop staff members managing the orders.
5. **`orders`**: Customer orders with registration details and enum statuses (`pending_vendor`, `rejected`, `vendor_expired`, `awaiting_payment`, `payment_expired`, `confirmed`, `preparing`, `ready`, `picked_up`).
6. **`order_items`**: Frozen price snapshot snapshots of each item in an order.
7. **`audit_log`**: Transition actions audit log mapped to specific staff or system actions.
8. **`conversation_state`**: User conversational state store, tracking phone number, current step, selected IDs, and cart JSON contents.

---

## Webhook Simulation Flow

You can simulate the entire user ordering conversation flow by executing this sequence of `curl` requests against the local webhook endpoint. 

First, ensure your database has been seeded with mock data using the scratch script, and that your server is running on `localhost:8000`.

### Step-by-Step Simulation

1. **Send welcome trigger (starts conversation)**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "Hello"}'
   ```
   *Response: Welcomes the user and presents a numbered list of active food courts.*

2. **Select Food Court 1 (North Food Court)**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "1"}'
   ```
   *Response: Shows a numbered list of active shops in North Food Court.*

3. **Select Shop 1 (Bakehouse)**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "1"}'
   ```
   *Response: Shows a numbered list of active menu items with prices for Bakehouse.*

4. **Add 2 x Chocolate Croissant (Item 1, quantity 2)**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "1 x2"}'
   ```
   *Response: Confirms item added to cart and prompts for another or "done".*

5. **Add 1 x Coffee (Item 2, quantity 1)**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "2"}'
   ```
   *Response: Confirms item added to cart.*

6. **Submit order by replying "done"**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "done"}'
   ```
   *Response: Prints the order itemized totals and grand total summary, and prompts for YES.*

7. **Confirm order by replying "YES"**:
   ```bash
   curl -X POST http://127.0.0.1:8000/webhook/whatsapp \
     -H "Content-Type: application/json" \
     -d '{"phone_number": "+19876543210", "message_text": "YES"}'
   ```
   *Response: Confirms order was placed successfully and returns a generated short order reference. The conversation state row is deleted and order/order_items records are inserted into the database.*

---

## Task 3: Staff Authentication & Order Management API

### 1. Seeding Staff Accounts

Since there is no self-serve registration yet, you can create a shop staff login using the CLI script:

```bash
# Usage: python scripts/create_staff.py <shop_uuid> <username> <plain_password>
# Example:
python scripts/create_staff.py c5ca6b79-2079-4f39-b7f6-5d84fa0c3382 staff_a password_a
```

Passwords are dynamically hashed using native `bcrypt` and saved to the database.

### 2. Authentication & JWT Tokens

Authenticating returns a JWT token containing `staff_id` and `shop_id` claims, valid for 24 hours:

```bash
curl -X POST http://127.0.0.1:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "staff_a", "password": "password_a"}'
```

All order and shop management endpoints require this token in the header as:
`Authorization: Bearer <token>`

### 3. API Endpoints

- **`GET /orders/pending`**: Retrieves all pending (`pending_vendor`) orders for the staff member's own shop.
- **`POST /orders/{order_id}/accept`**: Transitions order from `pending_vendor` to `awaiting_payment`. Creates audit log and notifies customer.
- **`POST /orders/{order_id}/reject`**: Transitions order from `pending_vendor` to `rejected`. Creates audit log and notifies customer.
- **`POST /orders/{order_id}/mark-ready`**: Transitions order from `confirmed` to `ready`. Creates audit log and notifies customer.
- **`POST /orders/{order_id}/dev-mark-paid`**: Temporary test endpoint. Transitions order from `awaiting_payment` to `confirmed`.
- **`POST /shop/toggle-accepting-orders`**: Toggles whether the shop is accepting orders (`is_accepting_orders`). If `False`, the shop will not appear in the WhatsApp webhook list.

### 4. Background Expiry Task

An `APScheduler` background thread runs every 30 seconds to automatically expire pending orders older than 2 minutes. Expired orders are updated to `vendor_expired`, logged under audit history with `staff_id = null`, and customers receive a cancellation WhatsApp notification.

### 5. Running Automated Integration Test

To verify staff authentication, permissions scoping checks (ensuring Staff B cannot modify Bakehouse orders), and state transitions, run:

```bash
# Spin up test DB
docker run --name pg-test -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=tapntray -p 5432:5432 -d postgres:16-alpine

# Apply migrations
alembic upgrade head

# Seed menu & shops
python scratch/seed_mock_data.py

# Seed staff accounts
python scripts/create_staff.py <bakehouse_uuid> staff_a password_a
python scripts/create_staff.py <burger_point_uuid> staff_b password_b

# Start server
uvicorn app.main:app --port 8000

# Execute integration simulation
python scratch/test_task3_api.py
```

---

## Task 4: Razorpay Route Payment Integration

### 1. Payment Gateway Fee Formula & Surcharge Math

When the shop accepts an order, the customer is billed a `checkout_amount` that covers both the vendor's price (`item_total`) and the processing gateway surcharge. 

The surcharge is calculated using this exact formula:
$$\text{checkout\_amount} = \frac{\text{item\_total}}{1 - \text{PAYMENT\_GATEWAY\_FEE\_RATE}}$$

#### Example Math:
For a known `item_total` of **Rs. 100.00** and a processing fee rate of **2.36%** (`0.0236`):
$$\text{checkout\_amount} = \frac{100.00}{1 - 0.0236} = \frac{100.00}{0.9764} \approx 102.41704$$
Rounded to 2 decimal places: **Rs. 102.42**.
- Surcharge Fee: Rs. 2.42 (what the customer pays to cover transaction costs).
- Shop Settlement Amount: Rs. 100.00 (transferred via Route linked account routing).

### 2. Environment Variables

Add these to your active `.env` file:
```env
RAZORPAY_KEY_ID=rzp_test_xxxxxxxxx
RAZORPAY_KEY_SECRET=yyyyyyyyyyyyyyyyyy
RAZORPAY_WEBHOOK_SECRET=your_webhook_secret_here
PAYMENT_GATEWAY_FEE_RATE=0.0236
PAYMENT_WINDOW_MINUTES=3
ENV=development
```
*Note: If the key/secret are left as placeholders (e.g. starting with `rzp_test_placeholder`), the backend will automatically and transparently use a mock link generation fallback for testing.*

### 3. dev-mark-paid Gating
The temporary testing endpoint `POST /orders/{order_id}/dev-mark-paid` is gated behind an environment variable check. It will only process requests if `ENV=development`. If `ENV=production` or any other value, it returns a `404 Not Found` response.

### 4. Webhook Endpoint
- **`POST /webhook/razorpay`**: Receives, validates signatures against `RAZORPAY_WEBHOOK_SECRET`, and verifies payment link completions. Confirmed payments transition orders to `confirmed` and log `payment_confirmed` audit history.

### 5. Payment Window Expiry
Alongside the vendor response scheduler, the background thread automatically expires orders that have spent more than `PAYMENT_WINDOW_MINUTES` in the `awaiting_payment` state without a confirmed payment webhook, transitions them to `payment_expired`, logs audit history, notifies the student, and attempts to call Razorpay to cancel the link.

### 6. Running Integration Tests

To run the payment flow integration tests:

```bash
# Seed the database and start the FastAPI dev server as in Task 3, then run:
python scratch/test_task4_payment.py
```



