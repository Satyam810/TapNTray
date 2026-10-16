# Pickup Slots v2: design and implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every order gets a 15-minute pickup slot with a vendor-set limit on online orders, so a shop that also serves walk-in customers never gets more online orders than it can make, and students stop queueing at rush hour.

**Model: accept first, then pay.**
- **Auto-accept:** if the chosen slot has room and the shop has auto-accept on, the order is accepted at once and the student pays within 2 minutes.
- **Request:** if the slot's limit is full, or the vendor paused auto-accept, the order goes to the vendor as a request. If the vendor accepts within 2 minutes, the student pays within 2 minutes.
- **Money:** payment only ever happens after acceptance, so a rejected or unanswered request never needs a refund.

**Architecture:**
- **Slots** come from each shop's opening hours.
- **Last-spot guarantee:** a `pickup_slots` row per (shop, day, start time) is locked while an order is auto-accepted. Usage is counted from the orders themselves, so two students can never auto-accept the same last spot.
- **Manual accepts** by the vendor may go over the limit on purpose.
- **Status changes** all go through one conditional-update function.
- **Background jobs** are guarded by a Postgres advisory lock.

Together, duplicate webhooks, concurrent taps and two app instances cannot double-book, double-refund or double-message.

**Tech Stack:** FastAPI, async SQLAlchemy 2.0, Postgres (Neon) with SQLite for tests, Alembic, APScheduler, Razorpay Payment Links and Refunds, Meta WhatsApp Cloud API.

**Spec:** this document. Sections 1 to 6 are the design, section 7 is the task list, and section 8 records the founder's decisions and the few questions still open.

**Status:** Tasks 1 to 9 are implemented on `phase-2-bot`. Task 7b is implemented behind `RAZORPAY_ROUTE_ENABLED` (launch PR). Tasks 10 to 14 are planned only (Task 10's lifecycle replays came with Task 9).

---

## 0. Where we start (what the code does today)

File references are to `phase-2-bot` at `de93ada`.

| Area | Today | Problem for v2 |
|---|---|---|
| Slot grid | `app/bot/slots.py` `SLOTS_GRID`: fixed 30-min slots 09:00 to 17:00, the same for every shop. A second copy is in `orders.py` `get_scheduled_orders_aggregated`. | Doesn't follow opening hours, has no per-shop length, and is defined twice. |
| Capacity | Per item only (`menu_items.default_slot_capacity`, `item_slot_overrides`), counted with a plain `SELECT SUM(qty)` and checked in Python. No limit on orders per slot. | No order limit. Nothing locks, so two students can both take the last spot. |
| Instant vs scheduled | Instant: `pending_vendor` → vendor accepts → `awaiting_payment` → `confirmed`. Scheduled: `scheduled_awaiting_payment` → paid → `scheduled` → the job moves it to `confirmed` 20 min before. | Two flows. Instant orders have no time. Every instant order waits for a vendor tap. |
| Order fields | `scheduled_date` (IST date stored as UTC midnight), `scheduled_slot_start/end` strings, `reminder_sent`, `razorpay_payment_link_id`, `checkout_amount`, `refund_amount`. | No payment id, refund status, slot FK or deadlines. |
| Status changes | Direct `order.status = ...` in `orders.py`, `main.py` and `razorpay_webhook.py`. | Breaks the CLAUDE.md rule. Concurrent requests overwrite each other. **Fixed by Task 1.** |
| Jobs | One `auto_expire_orders` every 30 s: vendor expiry, payment expiry, abandoned, scheduled auto-activation, reminders. Sends WhatsApp before commit, and commits only if some lists are non-empty. | **Reminder bug:** `reminder_sent` is never committed when it is the only change, so the reminder repeats every 30 s. No guard against two instances. Messages go out even if the commit fails. |
| Payment webhook | HMAC check, finds the order, guards on status, sets the status. | No event dedup. A payment after expiry is ignored and never refunded. The payment id is not stored. |
| Order number | `MAX(order_number)+1`. | Concurrent orders get the same number. **Fixed by Task 1.** |
| WhatsApp dedup | In-memory set, cleared at 10k (bug #13). | Lost on restart, not shared between instances. |
| Online on/off | `shops.is_accepting_orders` plus `POST /shop/toggle-accepting-orders`. The bot already refuses paused shops. | Reused as the "Online orders OPEN / CLOSED" switch. |

Refactor bug list (from the step-1 report) and where this plan fixes each one:

| # | Bug | Fixed in |
|---|---|---|
| 1 | Invalid input doesn't refresh `updated_at` | Task 11 |
| 2 | Scheduled "done" re-reads state by exact phone | Task 9 (re-query removed), Task 11 (phone normalised once) |
| 3 | "1:15" read as slot #1 | Task 9 (slots chosen by list-row id; typed text is only ever a time) |
| 4 | Before 7 AM, "Tomorrow" label on today's slots | Tasks 2 and 9 (today only, from opening hours, no day labels) |
| 5 | Prices as float in `cart_json` | Task 3 (prices read from the DB when the order is created) |
| 6 | Shop availability checks one arbitrary item | Task 9 (`shop_has_slots_today` uses opening hours and order limits) |
| 7 | Unrecognised topping reply adds the pizza silently | Task 11 |
| 8 | Variant order not fixed; more than 3 variants hidden | Task 11 |
| 9 | "(None)" in the topping prompt | Task 11 |
| 10 | Cancel matches phone exactly and leaves the state | Task 11 |
| 11 | "Your slot is saved" when nothing was saved | Task 9 |
| 12 | Unknown step: no reply | Task 11 |
| 13 | In-memory WhatsApp dedup | Task 11 |
| new | Reminder repeated every 30 s | Task 7 |
| new | Duplicate order numbers under concurrency | Task 1 (done) |
| new | Status changes without a conditional update | Task 1 (done), then used everywhere |
| new | Jobs can run twice and send before commit | Task 7 |

---

## 1. Data model and migration 0005

Migration `alembic/versions/0005_pickup_slots_v2.py` only adds things: nothing is dropped and no status is removed. Task 1 already created it with `shop_order_counters`, and Task 2 extends it. That's allowed because 0005 has not been deployed anywhere; once it has, later changes go in 0006 and up. Models stay in sync through `tests/test_models_match_migrated_schema.py`.

### 1.1 New columns on `shops`

| Column | Type | Default | Check | Vendor control |
|---|---|---|---|---|
| `slot_length_minutes` | int not null | 15 | `IN (10, 15, 20, 30)` | settings |
| `max_orders_per_slot` | int not null | 10 | `BETWEEN 1 AND 200` | "Limit − / +" |
| `auto_accept_enabled` | bool not null | true | – | "Auto-accept ON / PAUSED" |
| `prep_lead_minutes` | int not null | 10 | `BETWEEN 0 AND 120` | settings |
| `busy_extra_minutes` | int not null | 0 | `BETWEEN 0 AND 60` | "+5 / +10 min busy", "Back to normal" |

`is_accepting_orders` (already there) is the "Online orders OPEN / CLOSED" switch.
**Effective lead time** = `prep_lead_minutes + busy_extra_minutes`. ASAP times and the earliest bookable slot use it, so the busy buttons move ASAP times at once.

### 1.2 `shop_opening_hours` (new)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk shops, `ON DELETE CASCADE` | indexed |
| `weekday` | smallint not null | 0 = Monday … 6 = Sunday, `CHECK BETWEEN 0 AND 6` |
| `opens_at`, `closes_at` | time not null | IST, `CHECK closes_at > opens_at` |

Several rows per day are allowed (lunch break). Unique on `(shop_id, weekday, opens_at)`. Overlaps are rejected by the API.
**Backfill:** every existing shop gets 09:00 to 17:00 on all 7 days.

### 1.3 `shop_capacity_rules` (new): peak overrides, set by vendor or admin

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk, cascade | indexed |
| `weekday` | smallint null | null = every day |
| `starts_at`, `ends_at` | time not null | `CHECK ends_at > starts_at` |
| `max_orders` | int not null | `CHECK >= 0` |

There are no presets: no rows exist until someone adds one.

### 1.4 `pickup_slots` (new): one row per real slot, created when first needed

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk shops | |
| `slot_date` | date not null | IST |
| `starts_at`, `ends_at` | time not null | IST |
| `capacity_override` | int null | `CHECK >= 0`. Null = use rules. 0 = vendor stopped online orders for this one slot. |
| `created_at` | timestamptz | |

Unique on `(shop_id, slot_date, starts_at)`. The row is the lock for auto-accepting. There is no counter column: usage is always counted from `orders`, so it cannot drift.

### 1.5 New columns on `orders`

| Column | Type | Notes |
|---|---|---|
| `pickup_slot_id` | uuid fk pickup_slots null | indexed with `status` |
| `ready_by` | timestamptz null | Slot start, shown as "Ready by". |
| `pickup_deadline` | timestamptz null | Slot end + `PICKUP_GRACE_MINUTES`. |
| `cancel_deadline` | timestamptz null | `ready_by − effective lead time`, fixed when the order is created. The student can cancel with a 100% refund before it. |
| `accept_mode` | varchar(10) null | `auto` or `manual`. |
| `request_expires_at` | timestamptz null | Request path only: created + `VENDOR_ACCEPT_TIMEOUT_MINUTES`. |
| `accepted_at` | timestamptz null | |
| `payment_expires_at` | timestamptz null | `accepted_at + PAYMENT_WINDOW_MINUTES`. |
| `paid_at` | timestamptz null | |
| `razorpay_payment_id` | text null | Unique where not null. |
| `reminder_sent_at` | timestamptz null | Replaces `reminder_sent` for v2 orders. |
| `cancel_reason` | varchar(40) null | For example `payment_link_failed`, `student_cancelled`, `vendor_rejected`. |

The old `scheduled_date` and `scheduled_slot_start/end` are also written for v2 orders until the dashboard switches over (Task 13).
`OrderStatus` gets no new values (section 3).

### 1.6 Support tables (new)

| Table | Columns | Purpose |
|---|---|---|
| `shop_order_counters` | pk `(shop_id, day)`, `last_number` int | Atomic per-shop daily order numbers. **Added by Task 1.** |
| `payment_events` | `event_id` text pk, `event_type`, `order_id` null, `received_at` | Razorpay `X-Razorpay-Event-Id` dedup: insert first with `ON CONFLICT DO NOTHING`. |
| `processed_whatsapp_messages` | `message_id` text pk, `received_at` | Replaces the in-memory set (bug #13). |

No-shows are tracked as orders in `abandoned`, counted per `phone_number`. The existing index `(phone_number, status, created_at)` serves it, so no new table is needed.

### 1.7 Settings (`app/core/config.py` and `.env.example`)

| Setting | Default | Meaning |
|---|---|---|
| `PAYMENT_WINDOW_MINUTES` | 3 → **2** | Time to pay after acceptance. |
| `VENDOR_ACCEPT_TIMEOUT_MINUTES` | **2** (unchanged) | Time the vendor has to answer a request. |
| `PICKUP_GRACE_MINUTES` | 20 | After slot end, before no-show. |
| `REMINDER_LEAD_MINUTES` | 10 | |
| `SLOT_FEW_LEFT_THRESHOLD` | 2 | "Few left" when this many or fewer spots remain. |
| `SLOT_LIST_PAGE_SIZE` | 8 | Slot rows per WhatsApp list (plus up to 2 navigation rows). |
| `SLOT_BOOKING_OPENS_AT` | `"06:00"` | IST time from which today's slots can be booked. |

---

## 2. Slot and capacity algorithm

New package `app/slots/`. The bot, vendor API, admin API and jobs all use it.

### 2.1 Today's slots (pure function)

```
generate_slots(windows, slot_length) -> list[SlotTime]
  for each (opens_at, closes_at), sorted:
      t = opens_at
      while t + slot_length <= closes_at: yield (t, t + slot_length); t += slot_length
```

A partial last slot is dropped.

### 2.2 The limit for one slot

The first match wins:
1. `pickup_slots.capacity_override`, if not null.
2. The most specific `shop_capacity_rules` row containing the slot start: a weekday rule beats an every-day rule. If they still tie, the later `starts_at` wins.
3. `shops.max_orders_per_slot`.

### 2.3 What counts against the limit

```
HOLDING = {awaiting_payment, confirmed, preparing, ready, picked_up, abandoned}
```

- `pending_vendor` (a request) does **not** count: it hasn't been accepted.
- `awaiting_payment` counts during the 2-minute pay window, then drops out if unpaid.
- **Manually accepted** orders count too, so after a vendor goes over the limit, later students in that slot become requests.
- **Item caps** (`default_slot_capacity`, `item_slot_overrides`) stay. A slot whose item cap would be exceeded by this cart is treated as full, so the order becomes a request.
- **Bookable slots:**
  - only between `SLOT_BOOKING_OPENS_AT` and the slot start;
  - only slots starting at or after `now + effective lead`, rounded up to the next slot boundary;
  - only when `is_accepting_orders` is true;
  - not slots with `capacity_override = 0`. Those can't be chosen at all, not even as a request; the list shows them as "Not taking orders".
- **Fill level** (per slot, the same for every student):

  | Level | When | Shown as |
  |---|---|---|
  | `available` | remaining > `SLOT_FEW_LEFT_THRESHOLD` | 🟢 Available |
  | `few_left` | 0 < remaining ≤ threshold | 🟡 Only {k} left |
  | `full` | remaining ≤ 0 | 🔴 Full |
  | `stopped` | `capacity_override = 0` | "Not taking orders" |

  Full slots **can** be chosen: they become requests.
- **ASAP:** the first bookable slot with room for this cart. If no slot has room, it is the first bookable slot, sent as a request. "Ready by" = slot start.
- **Suggestions** after a reject or timeout: up to 2 bookable slots with room, closest in time to the requested slot, the earlier one first on a tie. They are offered only if auto-accept is on, because otherwise every suggestion would be another request.

### 2.4 Creating an order: atomic auto-accept

All of this happens inside `book_order()`, in one transaction:

```
BEGIN;
INSERT INTO pickup_slots (...) ON CONFLICT (shop_id, slot_date, starts_at) DO NOTHING;
SELECT * FROM pickup_slots WHERE shop_id=:shop AND slot_date=:day AND starts_at=:start FOR UPDATE;   -- (1)
SELECT is_accepting_orders, auto_accept_enabled, ... FROM shops WHERE id=:shop;                     -- read after (1)
IF NOT is_accepting_orders OR capacity_override = 0: ROLLBACK; RETURN Closed
cap    := effective limit (2.2)
booked := count(orders WHERE pickup_slot_id=:slot AND status IN HOLDING)
room   := booked < cap AND item caps allow this cart
IF auto_accept_enabled AND room:
     INSERT order (status = awaiting_payment, accept_mode = 'auto', accepted_at = now,
                   payment_expires_at = now + PAYMENT_WINDOW, ...)
ELSE:
     INSERT order (status = pending_vendor, request_expires_at = now + VENDOR_ACCEPT_TIMEOUT, ...)
INSERT order_items with prices read from menu_items now (never from the cart)
order_number := next_order_number(...)        -- Task 1
COMMIT;                                       -- releases (1)
```

- **Why the last spot is safe:** a second transaction for the same slot waits at (1). After the first commits, it counts again (READ COMMITTED takes a fresh snapshot per statement) and sees the new order, so it becomes a request instead.
- **No release step:** usage is counted from `orders`, so expiry and cancellation free the spot automatically. There's nothing to forget and nothing to run twice.
- **Payment link:** for auto-accepted orders it is created **after** COMMIT, outside the lock. If creation fails, the order is moved `awaiting_payment → cancelled` (`cancel_reason='payment_link_failed'`), which frees the spot (bug #11).
- **Manual accept** (vendor taps Accept on a request) runs `transition_order(pending_vendor → awaiting_payment)` **without** a capacity check. Going over the limit is the vendor's decision.
- **SQLite:** `FOR UPDATE` is not emitted and SQLite serializes writers. The real race is tested on the CI Postgres job (Task 3): two sessions race for the last spot, and exactly one gets `awaiting_payment` while the other gets `pending_vendor`.

### 2.5 Order numbers (done in Task 1)

`next_order_number(db, shop_id, day)`:

```sql
INSERT INTO shop_order_counters (shop_id, day, last_number) VALUES (:s, :d, 1)
ON CONFLICT (shop_id, day) DO UPDATE SET last_number = shop_order_counters.last_number + 1
RETURNING last_number
```

It runs in the same transaction as the order insert. If the counter is behind the orders already in the table (the first use per shop and day after deploy), the start value is `MAX(order_number) + 1` for that shop and IST day, so numbers continue rather than restart.

---

## 3. Order state machine (accept first, then pay)

### 3.1 States

```
                 slot has room + auto-accept ON
 (cart) ──book──────────────────────────────────► awaiting_payment ──paid──► confirmed ──► preparing ──► ready ──QR──► picked_up
           │                                         ▲      │                    │    (optional step)    │
           │ slot full, or auto-accept PAUSED        │      ├─ 2 min, no pay ──► payment_expired           └─ pickup_deadline passed ──► abandoned (no-show, no refund)
           ▼                                         │      └─ link failed ────► cancelled
     pending_vendor ──vendor accepts (any limit)─────┘
           ├─ vendor rejects ──────► rejected        (nothing was charged)
           ├─ 2 min, no answer ────► vendor_expired  (nothing was charged)
           └─ student cancels ─────► cancelled       (nothing was charged)

 confirmed / preparing:
   student cancels before cancel_deadline ──► cancelled + 100% refund
   student cancels after cancel_deadline  ──► refused (polite message, order unchanged)
   vendor or admin cancels               ──► cancelled + 100% refund
```

- **Allowed edges:** one table, `ALLOWED`, in `app/orders/transitions.py` (Task 1). The v2 edges are a subset of it. Task 14 removes the edges only old orders need.
- **Changing status:** `transition_order` (Task 1) runs one statement, `UPDATE … WHERE id=:id AND status IN (:expected) RETURNING`. It writes the audit row in the same transaction and returns `None` if another request moved the order first.
- **Messages after commit:** WhatsApp messages and dashboard refreshes are sent only after commit, and only by the caller whose transition returned a row.
- **What the vendor sees:**
  - requests (`pending_vendor`) with Accept / Reject and a countdown;
  - accepted-but-unpaid orders (`awaiting_payment`) as "waiting for payment" in the slot fill;
  - paid orders (`confirmed` and later) in the prep list.

### 3.2 The two 2-minute windows

| Window | Starts | Field | On expiry (job, section 6) |
|---|---|---|---|
| Vendor answer | request created | `request_expires_at` | `pending_vendor → vendor_expired`, then message V2 with suggestions |
| Payment | order accepted (auto or manual) | `payment_expires_at` | `awaiting_payment → payment_expired`, cancel the link (best effort), message E1. The spot is freed by the status change. |

- **Razorpay backstop:** the payment link is also created with Razorpay `expire_by = max(payment_expires_at, now + 16 min)`. Razorpay's create-link API rejects anything sooner ("timestamp must be atleast 15 minutes in future"; checked in Task 4), so the link can't expire with a 2-minute window by itself. Our job enforces the 2-minute window; a payment that slips through in the gap is handled as a late payment.
- **Races at the boundary** are settled by `transition_order`:
  - vendor Accept vs the request-expiry job: one wins, and the loser gets 409 "This request has expired";
  - student cancel vs vendor Accept: one wins;
  - webhook vs payment-expiry job: if expiry wins, the payment is a late payment and is refunded.

### 3.3 Payment webhook (`POST /webhook/razorpay`)

1. Verify the HMAC (unchanged). Accept `payment_link.paid` and `payment.captured`. Ignore other events with 200.
2. Insert `payment_events(event_id)` with `ON CONFLICT DO NOTHING`. Nothing inserted means a duplicate delivery: return 200.
3. Find the order (`reference_id`, then `notes.order_id`, then the link id) and take `payment_id`.
4. `transition_order(awaiting_payment → confirmed, paid_at=now, razorpay_payment_id=…)`. If it moved: commit, refresh the dashboard, send P1.
5. If it didn't move, read the current status:
   - Already paid with the same payment id: nothing to do.
   - Already paid with a **different** payment id: refund that payment in full (`duplicate_payment`), message P6.
   - `payment_expired` or `cancelled` (late payment): store the payment id, refund in full (`late_payment`), message P5. **No order is created** (decision Q3).
6. Return 200 after step 2. The event row and the transition are in one transaction, so a crash rolls both back and Razorpay's retry is processed normally.

The old path (`scheduled_awaiting_payment → scheduled`) stays for old orders until Task 14.

### 3.4 Refunds (only these four cases)

| Case | Amount | Reason |
|---|---|---|
| Payment after the pay window | 100% | `late_payment` |
| Second payment for an already paid order | 100% of the extra payment | `duplicate_payment` |
| Student cancels a paid order before `cancel_deadline` | 100% | `student_cancelled` |
| Vendor or admin cancels a paid order | 100% | `vendor_cancelled` / `admin_cancelled` |

A rejected or unanswered request is never charged, so it is never refunded. No-shows are not refunded (decision Q4).

As built (Task 4): refunds live in their own table, `payment_refunds`, one row per refunded Razorpay payment, instead of refund columns on `orders`. A second payment for a paid order needs its own refund, which a single set of order columns can't hold.

```
start_refund(db, order_id, payment_id, amount, reason) -> PaymentRefund | None
  INSERT INTO payment_refunds (...) ON CONFLICT (razorpay_payment_id) DO NOTHING RETURNING id
  -- unique payment id: a second claim for the same payment inserts nothing
execute_refund(db, refund_id) -> RefundOutcome         -- Razorpay call outside the claim's transaction
  find_refund(payment_id, refund_ref) or create_refund(payment_id, amount, notes={order_id, refund_ref, reason})
  accepted -> status 'processed' + razorpay_refund_id; error -> stays 'pending', attempts+1, last_error
  ('failed' after 5 attempts: needs a person)
```

- **Retry:** `retry_pending_refunds` (scheduled every 2 min) retries `pending` rows untouched for 2 minutes. When one goes through, the student gets "the refund has now started".
- **What the student is told:** "a refund has been started (refund ID …)" only when Razorpay accepted it. Otherwise "is being processed, and we'll message you as soon as it has started".
- **Before each attempt:** Razorpay is asked for an existing refund carrying our `refund_ref`, so "refunded, then crashed before saving" can't refund twice.

### 3.5 Student cancel

- **`pending_vendor` or `awaiting_payment`:** `→ cancelled`, nothing charged, message C2.
- **`confirmed` and now < `cancel_deadline`:** `→ cancelled` plus a 100% refund, message C1.
- **`confirmed` after `cancel_deadline`, or `preparing` / `ready`:** refused, message C3. The order is unchanged.

This replaces the current 90% / 50% rule (`calculate_and_process_order_cancellation`) for v2 orders. Old orders keep the old rule until Task 14.

### 3.6 Ready, pickup, no-show

- **Mark ready:** `confirmed|preparing → ready`, message R1 with the QR link and "pick up by".
- **QR scan:** `ready → picked_up`.
- **No-show:** the job moves `confirmed|preparing|ready → abandoned` once `pickup_deadline < now`. No refund, message N1. Admins can see no-show counts per phone (section 5.3); nobody is blocked yet.

---

## 4. Bot flow and exact WhatsApp messages

### 4.1 Platform limits

| Item | Limit |
|---|---|
| Reply buttons | at most 3; title at most 20 characters |
| List message | at most 10 rows in total; row title at most 24; row description at most 72; button label at most 20; section title at most 24 |
| Interactive body | at most 1024 characters |

A test checks every outgoing payload against these limits (Task 9).

**Emoji:** 🟢 🟡 🔴 are used in the slot list, always together with words (decision Q8; CLAUDE.md records the exception). No other emoji are added.

### 4.2 Flow

```
hi → area → sub-area → shop → category → items … → "done"
   → P0 [ASAP, ready 12:30 | Choose a time | Add more items]
        ASAP          → book ASAP slot
        Choose a time → S1 list → tap a slot → book
                              └ or type "1:15 pm" → nearest slot → S3 confirm → book
   book → auto-accepted ─► A1 (pay within 2 min) ─► paid ─► P1 … M1 … R1 … QR
        → request       ─► Q1 / Q2 (wait up to 2 min) ─► W1 for any message while waiting
                             ├ vendor accepts ─► A2 (pay within 2 min)
                             ├ vendor rejects ─► V1 + suggestions
                             └ no answer      ─► V2 + suggestions
```

- **Mode question removed:** "Order Now / Schedule for Later" is gone, and "hi" goes straight to the area list. The Browse/Search/Reorder redesign is a separate plan.
- **New conversation steps:**
  - `awaiting_pickup_choice`: P0.
  - `awaiting_slot_choice`: S1 and S3.
  - `awaiting_vendor_decision`: the request is out. The state keeps the cart and the order id.
- **Removed steps:** `awaiting_mode` and `awaiting_slot_selection` leave the dispatcher table. A stale state in a removed step restarts at the welcome (bug #12).
- **When the conversation state is deleted:** when an auto-accepted order's payment link is sent, or when the vendor accepts a request (the A2 message). On reject or timeout, the state goes back to `awaiting_slot_choice` with the cart rebuilt from the order's items, so the suggestion buttons work.

### 4.3 Messages

Placeholders:
- `{shop}`: shop name.
- `{n}`: order number.
- `{time}`: like `1:00 PM` (no leading zero).
- `{lines}`: one line per item, `{qty} x {name} - Rs. {line_total:.2f}`, with ` ({variant})` after the name when the item has one.
- `{ready}`: slot start.
- `{deadline}`: pickup deadline.
- `{cancel_by}`: cancel deadline.

**P0: pickup choice** (buttons, after "done" with a non-empty cart)

```
Your order from {shop}:
{lines}
Items total: Rs. {item_total:.2f}

When do you want to pick it up?
```

| Id | Title (at most 20) |
|---|---|
| `when_asap` | `ASAP, ready {h:mm}` (for example `ASAP, ready 12:30`) |
| `when_choose` | `Choose a time` |
| `when_more` | `Add more items` |

**P0 exceptions** (text instead of buttons; the cart is kept):

| Case | Text |
|---|---|
| Online orders closed | `{shop} isn't taking online orders right now. Please try again later, or reply 'hi' to choose another shop.` |
| Before `SLOT_BOOKING_OPENS_AT` | `Online ordering for today opens at 6:00 AM. Please message us again then.` |
| No bookable slot left today | `Sorry, {shop} has no pickup times left today. Reply 'hi' to choose another shop.` |

**S1: slot list** (list message, button label `See times`)

```
Pickup times at {shop} today:
🟢 Available   🟡 Few left   🔴 Full (we'll ask the shop)
You can also type a time, like 1:15 pm.
```

When auto-accept is paused, the second line is replaced by:

```
{shop} is approving every order by hand right now. You'll hear back within 2 minutes.
```

**Rows:** up to 8 consecutive bookable slots from ASAP onwards. Stopped slots (`capacity_override = 0`) are skipped.

| Row id | Title (at most 24) | Description (at most 72) |
|---|---|---|
| `slot_{HHMM}` | `{start} - {end}` (for example `12:45 PM - 1:00 PM`) | `🟢 Available` / `🟡 Only {k} left` / `🔴 Full - we'll ask the shop` |
| `slots_after_{HHMM}` (if more follow) | `Later times` | `After {time}` |
| `slots_before_{HHMM}` (page 2 or later) | `Earlier times` | `Before {time}` |

**S3: typed time** (`parse_pickup_time`; reads `1:15`, `1:15 pm`, `13:15`, `1 pm`; bare 1 to 7 mean PM)
- **The time is an exact slot start:** book it.
- **Otherwise:** `{typed} isn't a pickup time. The closest time is {alt}.` with buttons `slot_{HHMM}` "Book {alt}" and `when_choose` "See all times".
- **Not a time:** `Please tap a time from the list, or type one like 1:15 pm.` then S1.

**A1: auto-accepted** (text)

```
Order #{n} from {shop} is accepted.
{lines}
Items: Rs. {item_total:.2f}
Payment fee: Rs. {fee:.2f}
Total: Rs. {total:.2f}

Ready by {ready}. Please pick up by {deadline}.
Pay within 2 minutes to confirm it:
{short_url}
If you don't pay in time, the order is not confirmed and the time is released.
```

**Q1: request because the slot is full** (text; the first sentence is the founder's wording)

```
This slot's limit is full. We've sent your order to the shop for approval — please wait up to 2 minutes.
Order #{n} from {shop} for {ready}
{lines}
Total if accepted: Rs. {total:.2f}
You'll only pay after the shop accepts. Reply 'cancel' to withdraw it.
```

**Q2: request because auto-accept is paused** (text; same, but with a different first sentence)

```
{shop} is approving orders by hand right now. We've sent your order for approval — please wait up to 2 minutes.
```

**Other messages:**

| Id | When | Text |
|---|---|---|
| W1 | any message while waiting | `Your order #{n} is waiting for {shop} to accept. You'll hear back within 2 minutes. Reply 'cancel' to withdraw it.` |
| A2 | vendor accepted a request | `Good news! {shop} accepted order #{n} for {ready}.\nTotal: Rs. {total:.2f}\nPay within 2 minutes to confirm it:\n{short_url}\nIf you don't pay in time, the order is not confirmed.` |
| V1 | vendor rejected | `Sorry, {shop} couldn't accept your order for {ready}. Nothing was charged.` plus suggestions (below) |
| V2 | no answer in 2 min | `{shop} didn't reply in 2 minutes, so your order for {ready} was not placed. Nothing was charged.` plus suggestions |
| E1 | not paid in 2 min | `You didn't pay for order #{n} within 2 minutes, so it was not confirmed and the {ready} pickup time was released. Nothing was charged. Reply 'hi' to order again.` |
| L1 | payment link couldn't be created | `We couldn't create the payment link, so the order was not placed and nothing was charged. Your cart is still here: reply 'done' to try again.` |
| P1 | paid | `Payment received. Order #{n} is confirmed for {ready}. We'll message you when it's ready.` |
| P5 | late payment | `Your payment for order #{n} arrived after the 2 minutes ran out, so the order was not placed. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days. Reply 'hi' to order again.` |
| P6 | paid twice | `We received two payments for order #{n}. The extra Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |
| M1 | 10 min before | `Reminder: order #{n} from {shop} will be ready at {ready}. Please pick up by {deadline}.` |
| R1 | marked ready | `Your order #{n} is ready! Please pick up by {deadline}.\nShow this QR code at the counter:\n{receipt_url}` |
| N1 | no-show | `Order #{n} was not picked up by {deadline}, so it has been marked as not collected. Orders that are not collected are not refunded.` |
| C1 | cancel, paid, in time | `Order #{n} is cancelled. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |
| C2 | cancel, unpaid or request | `Order #{n} is cancelled. Nothing was charged.` |
| C3 | cancel too late | `Sorry, order #{n} can't be cancelled now because {shop} has started preparing it. Cancellations close at {cancel_by}. Please pick it up by {deadline}.` |
| C4 | vendor or admin cancelled a paid order | `Sorry, {shop} had to cancel order #{n}. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |

**Suggestions after V1 / V2** (same message, as buttons):

| Case | Body suffix | Buttons |
|---|---|---|
| 2 free slots | `\nFree times now: {a1}, {a2}.` | `Book {a1}`, `Book {a2}`, `Other shops` |
| 1 free slot | `\nFree time now: {a1}.` | `Book {a1}`, `Other shops` |
| None, or auto-accept paused | `\nNo free times at {shop} right now.` | `Other shops` |

- `Book {a1}` has id `slot_{HHMM}` and books through the normal path with the kept cart.
- `Other shops` (id `other_shops`) shows the shop list of the same sub-area again, with the cart cleared, since items belong to one shop.

Unchanged texts (welcome, area, shop and category lists, menu pages) keep their snapshots, except that the welcome loses the mode question.

### 4.4 Ids and parsing (bug #3)

- **Slots** are chosen by `slot_{HHMM}` ids or typed times. A typed number is never a list position.
- **Other ids:** `when_asap`, `when_choose`, `when_more`, `other_shops`, `slots_after_{HHMM}`, `slots_before_{HHMM}`.
- **Validation:** an id is checked against today's generated slots for the shop. A stale id gets S1 again.

---

## 5. Vendor and admin API

All vendor routes require a staff JWT and use `staff.shop_id`; there is no shop id in the path. Admin routes use the existing admin JWT plus TOTP session.

### 5.1 One-tap vendor controls (`app/api/shop_controls.py`, prefix `/shop/controls`)

Each control is a single atomic `UPDATE shops … RETURNING`, so two staff tapping at once can't lose an update. Each one refreshes the dashboard over SSE.

| Method and path | Body | Effect | Returns |
|---|---|---|---|
| `GET /shop/controls` | – | – | `{online_open, auto_accept, max_orders_per_slot, prep_lead_minutes, busy_extra_minutes, effective_lead_minutes, next_asap: "12:30"\|null}` |
| `POST /shop/controls/limit` | `{"delta": 1}` or `{"delta": -1}` | `max_orders_per_slot = LEAST(200, GREATEST(1, max_orders_per_slot + :delta))` | controls |
| `POST /shop/controls/auto-accept` | `{"enabled": bool}` | sets `auto_accept_enabled` | controls |
| `POST /shop/controls/online` | `{"open": bool}` | sets `is_accepting_orders` (explicit set, not a toggle, so a double tap is harmless) | controls |
| `POST /shop/controls/busy` | `{"add": 5}`, `{"add": 10}`, or `{"reset": true}` | `busy_extra_minutes = LEAST(60, busy_extra_minutes + :add)`, or 0 | controls |

`POST /shop/toggle-accepting-orders` is kept for the current dashboard, and removed in Task 13 once the dashboard uses `/online`.

### 5.2 Vendor settings, slots and requests

| Method and path | Body / query | Returns |
|---|---|---|
| `GET /shop/slot-settings` | – | `{slot_length_minutes, prep_lead_minutes, opening_hours: [{weekday, opens_at, closes_at}], capacity_rules: [{id, weekday, starts_at, ends_at, max_orders}]}` |
| `PUT /shop/slot-settings` | same shape; hours and rules replaced as a whole | Saved settings. 422 on overlapping hours, `closes_at <= opens_at`, a slot length outside {10,15,20,30}, or out-of-range values. |
| `GET /shop/slots` | today only | `[{starts_at, ends_at, limit, accepted_paid, accepted_unpaid, requests, fill, over_limit_by}]` |
| `PUT /shop/slots/{HHMM}/limit` | `{"max_orders": int\|null}` (0 = stop online orders for that slot, null = back to normal) | The slot. 404 if not one of today's slots. |
| `GET /shop/slots/prep-list` | today | `[{starts_at, ends_at, orders: [{id, order_number, status}], items: [{name, variant, qty}]}]`, paid orders only (`confirmed`, `preparing`, `ready`). |
| `GET /orders/pending` (existing, extended) | – | Requests now also carry `slot_start`, `expires_in_seconds`, `slot_accepted`, `slot_limit`, `over_limit_if_accepted: bool`. |
| `POST /orders/{id}/accept` (existing, changed) | – | `pending_vendor → awaiting_payment` (manual, no limit check). Creates the link and sends A2. 409 if the request has expired or was withdrawn. |
| `POST /orders/{id}/reject` (existing) | – | `pending_vendor → rejected`, then V1 with suggestions. No refund logic. |
| `POST /orders/{id}/cancel` (existing, changed for v2) | staff | Paid order → `cancelled` plus a 100% refund (`vendor_cancelled`) and C4. Unpaid → `cancelled` and C2. |

The other existing actions (`mark-ready`, `verify-pickup`, `mark-picked-up`, `mark-abandoned`, `reschedule`) keep their URLs and go through `transition_order`. `reschedule` re-checks room on the target slot with the same lock. If the target slot is full, the vendor may still move the order there, but the student may not.

### 5.3 Admin (`app/api/admin.py`)

| Method and path | Returns |
|---|---|
| `GET /admin/slots/heatmap?shop_id=&from=&to=` (max 31 days) | `{weekdays, slot_starts, cells: [[{utilization, paid_orders, limit, requests, rejected, expired, no_shows}]]}`. Utilization = paid orders ÷ limit, averaged per weekday and slot start. |
| `GET /admin/no-shows?days=30&min=1` | `[{phone_masked, no_shows, last_no_show_at}]`, sorted by count. Phones are masked, as in logs. |
| `GET` / `PUT /admin/shops/{id}/slot-settings` | Same as the vendor route, for onboarding and peak overrides. |
| `POST /admin/orders/{id}/cancel` | Paid order → `cancelled` plus a 100% refund (`admin_cancelled`) and C4. |

### 5.4 Dashboard and admin pages

- **`static/dashboard.html`, controls bar:**
  - `Limit [−] 10 [+]`
  - `Auto-accept ON / PAUSED`
  - `Online orders OPEN / CLOSED`
  - `Busy +5 / +10 / Normal`, showing "ASAP now: 12:30 PM"
- **Requests panel:** Accept / Reject with a 2-minute countdown and an "over limit" tag.
- **Slot timeline:** fill bars with text such as "7 of 10".
- **Prep list.**
- **Settings panel:** opening hours, slot length, peak overrides.
- **Text and escaping:** all text labels are plain words, and every name is escaped.
- **`static/admin.html`:** the heatmap grid (value printed in each cell) and the no-show table.

---

## 6. Background jobs

The single `auto_expire_orders` is replaced by small jobs in `app/jobs/`. Each job:
1. takes `pg_try_advisory_xact_lock(<job key>)`, or returns if another instance holds it (skipped on SQLite);
2. selects up to 100 candidate ids;
3. changes each one with `transition_order` (or a conditional `UPDATE … RETURNING` for non-status fields) and commits per order;
4. sends the message **after** that commit, and only if the row actually changed.

Even without the lock, each order changes and is messaged at most once.

| Job | Every | Picks | Change | Message |
|---|---|---|---|---|
| `expire_requests` | 15 s | `pending_vendor` and `request_expires_at < now` | → `vendor_expired`; state back to `awaiting_slot_choice` | V2 + suggestions |
| `expire_unpaid` | 15 s | `awaiting_payment` and `payment_expires_at < now` | → `payment_expired`; cancel link (best effort) | E1 |
| `send_reminders` | 60 s | `confirmed`, `preparing` or `ready`; `reminder_sent_at IS NULL`; `ready_by − 10 min <= now < pickup_deadline` | `SET reminder_sent_at = now WHERE … AND reminder_sent_at IS NULL RETURNING` | M1 (fixes the repeat bug) |
| `mark_no_shows` | 60 s | `confirmed`, `preparing` or `ready`, and `pickup_deadline < now` | → `abandoned` | N1 |
| `retry_refunds` | 2 min (scheduled since Task 4) | `payment_refunds.status = 'pending'`, untouched for 2 min | `execute_refund` | "refund has now started" once Razorpay accepts |
| `cleanup` | 12 h | `processed_whatsapp_messages` and `payment_events` older than 2 days; rate-limit cleanup (existing) | delete | – |
| legacy (until Task 14) | 30 s | old `scheduled` orders and old orders without `pickup_slot_id` | existing logic, through `transition_order` | existing texts |

The two 2-minute windows are checked every 15 s, so they close within 2 min 15 s at worst. The webhook and vendor actions also check the deadline themselves:
- an Accept tap after `request_expires_at` gets 409 even if the job hasn't run yet;
- a payment after `payment_expires_at` is treated as late.

Job lock keys are fixed integers in `app/jobs/locks.py`.

---

## 7. Implementation plan

### Global Constraints

- Alembic is the only way to change the schema. 0005 is extended while it is undeployed; after that, a new revision.
- Every order status change goes through `transition_order` (`UPDATE … WHERE status IN … RETURNING`).
- Payment only happens after acceptance. Refunds exist only for the four cases in section 3.4. Money paths are idempotent and tested with duplicate delivery.
- Auto-accept never exceeds the limit (database lock, section 2.4). Manual accept may exceed it.
- Every vendor route uses `staff.shop_id`.
- WhatsApp sends happen after commit, and only by the request or job that won the conditional update.
- Use `logging`, mask phones, and escape names in HTML.
- Bot copy exactly as in section 4.3. Copy changes mean re-recording snapshots (`BOT_SNAPSHOT_UPDATE=1 pytest tests/bot`) and reviewing the diff.
- WhatsApp limits as in section 4.1.
- Slot times are IST (`Asia/Kolkata`); timestamps are stored as UTC timestamptz.
- `ruff check app tests alembic scripts` and `pytest -q` are green after every task. Postgres-only tests run in the CI Postgres job.
- Never push to main.

### Review Focus

1. **Two students taking the last spot at once:** one is auto-accepted and the other becomes a request (Q1 message). Test: `test_last_spot_race_one_auto_one_request_postgres` (Task 3).
2. **Vendor taps Accept just as the request expires, or the student withdraws it:** exactly one outcome, one message, and the vendor sees 409 if they lost. Test: `test_accept_vs_expiry_vs_withdraw_one_wins` (Task 6).
3. **Payment lands after the 2-minute window or twice:** one refund, no order revived, one message. Tests: `test_late_payment_reported_twice_is_refunded_once`, `test_second_payment_for_a_paid_order_refunds_the_extra` and the Postgres race tests (Task 5).
4. **Vendor taps "+" / "−" or "+5 busy" twice quickly, or two staff at once:** both taps count, and limits stay within bounds. Test: `test_controls_concurrent_taps_postgres` (Task 12).
5. **Clock edges:** before 6:00 AM, prep lead pushing past closing, a lunch break, a cancel exactly at `cancel_deadline`. The student gets the right message, never an error. Tests: `test_slots_edges_open_close_lead_break` (Task 2) and `test_cancel_at_deadline_boundary` (Task 11).

---

### Task 1: `transition_order` and atomic order numbers (done)

**Files:**
- Create: `app/orders/__init__.py`, `app/orders/transitions.py`, `app/orders/numbers.py`, `app/models/order_counter.py`, `alembic/versions/0005_pickup_slots_v2.py` (counter table only)
- Modify: `app/api/orders.py`, `app/api/razorpay_webhook.py`, `app/main.py`, `app/bot/handlers/checkout.py`, `app/bot/handlers/slot.py`, `app/models/__init__.py`; remove `app/bot/orders.py`
- Test: `tests/test_order_transitions.py`, `tests/test_order_numbers.py`, `tests/test_order_numbers_postgres.py`

**Interfaces:**
- Produces:
  - `ALLOWED: dict[OrderStatus, frozenset[OrderStatus]]`
  - `class TransitionNotAllowed(ValueError)`
  - `async def transition_order(db, order_id, to, *, expected, staff_id=None, action=None, **fields) -> Order | None`. Doesn't commit. Writes an `AuditLog` (`action` defaults to `to.value`). Raises `TransitionNotAllowed` when `to` isn't allowed from some status in `expected`.
  - `async def next_order_number(db, shop_id, day: date | None = None) -> int` (day defaults to today in IST).

- [x] **Step 1: Write the failing tests**
  - `test_transition_moves_only_from_expected`: a second identical call returns `None`
  - `test_transition_writes_audit_row`
  - `test_transition_sets_extra_fields`
  - `test_transition_rejects_disallowed_edge`
  - `test_concurrent_accept_and_reject_one_wins`: two HTTP requests with `asyncio.gather`; one 200, one 400
  - `test_next_order_number_per_shop_and_day`
  - `test_next_order_number_continues_after_existing_orders`
  - `test_next_order_number_concurrent_postgres`: 20 parallel calls give 20 distinct numbers
- [x] **Step 2:** Run. Expect FAIL (module missing).
- [x] **Step 3:** Implement. Replace every direct `order.status = …` and `get_next_order_number` call.
- [x] **Step 4:** Run `pytest -q`. All existing tests, including the 39 bot replays, pass unchanged.
- [x] **Step 5:** Commit: `feat(orders): conditional transition_order and atomic per-shop order numbers`.

Behaviour is unchanged for students and vendors. Only concurrent requests now resolve to exactly one winner, and order numbers are unique per shop and day.

### Task 2: Migration 0005 (rest) and the slot engine (pure) (done)

**Files:**
- Modify: `alembic/versions/0005_pickup_slots_v2.py` (section 1), `app/models/shop.py`, `app/models/order.py`, `app/models/__init__.py`, `app/core/config.py`, `.env.example`
- Create: `app/models/opening_hours.py`, `capacity_rule.py`, `pickup_slot.py`, `payment_event.py`, `processed_message.py`; `app/slots/__init__.py`, `app/slots/engine.py`
- Test: `tests/test_slot_engine.py`, `tests/test_migrations.py` (extend)

**Interfaces (pure):**
- `SlotTime(start: time, end: time)` (frozen dataclass)
- `generate_slots(windows: list[tuple[time, time]], slot_length: int) -> list[SlotTime]`
- `effective_limit(slot, weekday, default, rules, override) -> int`
- `effective_lead(prep_lead: int, busy_extra: int) -> int`
- `bookable_slots(slots: list[SlotTime], now_ist: datetime, lead: int, booking_opens_at: time) -> list[SlotTime]`: slots starting at or after now + lead, from `SLOT_BOOKING_OPENS_AT`, today only (as built; replaces the planned `bookable_from`)
- `windows_for_day(rows, weekday)`: a shop with no opening-hours rows at all gets 09:00–17:00 (so shops created later still have slots)
- `ist_now(now_utc)`, `slot_datetime_utc(day, time)`: all slot maths in IST (bug #4)
- `fill_level(limit: int, used: int, few_left: int, stopped: bool = False) -> Literal["available","few_left","full","stopped"]`
- `closest_slots(target: time, candidates: list[SlotTime], k: int) -> list[SlotTime]`

- [x] **Step 1: Write the failing tests**
  - `test_generate_slots_drops_partial_tail`
  - `test_generate_slots_lunch_break`
  - `test_effective_limit_precedence`: override 0 beats a weekday rule, which beats an every-day rule, which beats the default
  - `test_effective_lead_adds_busy`
  - `test_bookable_from_rounds_up`: 12:07 with lead 10 gives 12:30
  - `test_fill_level` (all four values)
  - `test_closest_slots_tie_prefers_earlier`
  - `test_slots_edges_open_close_lead_break` (Review Focus 5):
    - 05:59 gives `None`;
    - 16:40 with lead 10 and closing at 17:00 gives `None`;
    - 11:55 with a break until 12:00 gives 12:00.
  - `test_migration_0005_adds_columns_and_backfills_hours`: 7 rows of 09:00–17:00 per shop, `auto_accept_enabled` true, `max_orders_per_slot` 10, `prep_lead_minutes` 10. A downgrade removes all of it.
- [x] **Step 2:** Run `pytest tests/test_slot_engine.py tests/test_migrations.py -v`. Expect FAIL.
- [x] **Step 3:** Implement the migration (with downgrade), models, settings and engine.
- [x] **Step 4:** Run `pytest -q` (including `test_models_match_migrated_schema.py`). Expect PASS.
- [x] **Step 5:** Commit: `feat(slots): migration 0005 tables and pure slot engine`.

### Task 3: Slot views and `book_order` (atomic auto-accept) (done)

**Files:**
- Create: `app/slots/availability.py`, `app/slots/booking.py`
- Test: `tests/test_slot_booking.py`, `tests/test_slot_booking_postgres.py`

**Interfaces:**
- Consumes: Task 1 `next_order_number`; Task 2 engine.
- Produces:
  - `HOLDING: frozenset[OrderStatus]`
  - `SlotView(slot, limit, used, fill, room_for_cart: bool)`
  - `async def slots_for_today(db, shop, cart: dict[uuid.UUID, int] | None, now_utc) -> list[SlotView]` (bookable slots; vendor-stopped ones included with fill `stopped`)
  - `async def shop_has_slots_today(db, shop, now_utc) -> bool`
  - `def asap(views) -> SlotView | None` (first slot with room for the cart, else the first open slot as a request)
  - `class NotBookable(Exception)` with `.reason` in `online_closed`, `slot_stopped`, `not_bookable`, `bad_cart` (as built; replaces the planned `ShopClosed`). Raised before anything is written.
  - `@dataclass BookingResult(order: Order, auto_accepted: bool)`
  - `async def book_order(db, *, shop_id, slot: SlotTime, phone: str, cart: dict[uuid.UUID, int], now_utc) -> BookingResult`. Today's IST slot only; flushes but doesn't commit. The pay window uses `PAYMENT_WINDOW_MINUTES`, which stays 3 until Task 9 sets it to 2 together with the bot copy.

- [x] **Step 1: Write the failing tests**
  - `test_used_counts_holding_only`: `pending_vendor`, expired, rejected and cancelled don't count
  - `test_auto_accept_when_room`: `awaiting_payment`, `accept_mode=auto`, `payment_expires_at = now + 2 min`
  - `test_request_when_full`: `pending_vendor`, `request_expires_at = now + 2 min`
  - `test_request_when_auto_accept_paused_even_with_room`
  - `test_item_cap_turns_into_request`
  - `test_online_closed_raises_shop_closed`
  - `test_stopped_slot_raises_shop_closed`
  - `test_prices_from_db_not_cart` (fixes #5)
  - `test_manual_accept_over_limit_then_next_is_request`: after a manual accept puts the slot at limit + 1, the next booking is a request
  - `test_last_spot_race_one_auto_one_request_postgres` (Review Focus 1)
  - `test_different_slots_do_not_block_postgres`
- [x] **Step 2:** Run. Expect FAIL.
- [x] **Step 3:** Implement section 2.4 with `.with_for_update()` on the `pickup_slots` row.
- [x] **Step 4:** Run (SQLite, then Postgres via `TEST_POSTGRES_URL`). Expect PASS.
- [x] **Step 5:** Commit: `feat(slots): slot views and book_order with atomic auto-accept`.

### Task 4: Razorpay client, payment links after acceptance, refund primitives (done)

**Files (as built):**
- Create: `app/services/razorpay_client.py`, `app/orders/payment_links.py`, `app/orders/refunds.py`, `app/models/payment_refund.py`, `tests/fake_razorpay.py`
- Modify: `app/services/payment.py` (old helpers wrap the client), `app/api/orders.py` (accept, then link), `app/main.py` (refund retry job), migration 0005 (`payment_refunds`; order refund columns dropped)
- Test: `tests/test_razorpay_client.py`, `tests/test_payment_links.py`, `tests/test_refunds.py`

**Interfaces (as built):**
- `get_razorpay_client()` gives `HttpRazorpayClient` with real keys, or `DevMockRazorpayClient` only with `ENV=development` and placeholder keys; otherwise it raises `PaymentConfigError`. Methods: `create_payment_link(order_id, amount, phone, expire_by)`, `cancel_payment_link`, `create_refund(payment_id, amount, notes)`, `find_refund(payment_id, refund_ref)`. All of them raise `RazorpayError`.
- `issue_payment_link(db, order_id, now_utc) -> short_url`: only for `awaiting_payment` with `accepted_at` set, inside the pay window, and with no link yet. Raises `PaymentLinkNotAllowed`.
- `start_refund(db, order_id, payment_id, amount, reason) -> PaymentRefund | None`, `execute_refund(db, refund_id) -> RefundOutcome`, `retry_pending_refunds(db, now_utc) -> int`.

- [x] **Steps:** tests written first and seen failing, implemented, all passing; commit `f1d39e2`.

### Task 5: Payment webhook for accepted orders (done)

**Files (as built):** `app/orders/payment_events.py` (`parse_payment_event`, `record_payment`, `after_payment`, `handle_payment_event`), `app/api/razorpay_webhook.py` (signature check plus routing), `app/bot/messages.py` (`payment_confirmed`, `late_payment_refund`, `extra_payment_refund`, `refund_started`).
**Tests:** `tests/test_payment_webhook.py` (SQLite) and `tests/test_payment_webhook_postgres.py` (CI: two events for one payment at once confirm exactly once; the same event twice at once is processed once; a late payment reported twice at once is refunded once). `tests/test_razorpay_webhook.py` is unchanged and passes.

- [x] **Steps:** tests written first and seen failing, implemented, all passing.

### Task 6: Vendor request actions and one-tap controls (done)

**As built:**
- `app/orders/vendor_actions.py`:
  - `accept_request(db, order_id, *, staff_id, now_utc) -> url`: no limit check. Raises `RequestExpired` once `request_expires_at` has passed (409 from the endpoint) and `NotARequest`.
  - `decline_request(db, order_id, *, timed_out, staff_id, now_utc) -> text | None`: nothing charged; two nearest free times, only while auto-accept is on and online orders are open.
  - `cancel_by_vendor` and `after_vendor_cancel`: a paid order gets a full refund through `app/orders/refunds.py`; an unpaid accepted order has its link closed.
- `app/shops/controls.py` + `app/api/shop_controls.py` (`/shop/controls`): limit −/+ (1..200), auto-accept, online open/closed, busy +5/+10 (max 60) or reset. Each is one atomic `UPDATE … RETURNING` with the bounds in SQL.
- `app/slots/suggest.py`: `free_slots_near`.
- Messages are simple for now; final wording in Task 9.

**Tests:** `tests/test_vendor_requests.py`, `tests/test_shop_controls.py`, `tests/test_shop_controls_postgres.py` (concurrent taps all count). Commit `1a09d75`.

### Task 7: Jobs with advisory locks (done)

**As built:**
- `app/jobs/locks.py` `job_lock(session_factory, key)`: `pg_try_advisory_xact_lock` held in its own session for the whole run, so the work session can commit per order. SQLite always grants it.
- `app/jobs/orders.py`: each job takes `(session_factory, now_utc)` and returns the number of orders changed. Per order: a conditional change, then commit, then the message.
  - `expire_requests`: 2 minutes → V2 with free times.
  - `expire_unpaid`: pay window → `payment_expired`, then the link is cancelled after commit.
  - `send_reminders`: `reminder_sent`/`reminder_sent_at` are claimed with a conditional UPDATE and committed **before** sending. This fixes the 30-second repeat.
  - `mark_no_shows`: slot end + 20 min → `abandoned` (`no_show`).
  - `retry_refunds`.
  - `activate_old_scheduled` (old flow).
  - `cleanup`: dedup rows older than 2 days, plus the rate-limit table.

  Old-flow orders keep their old rules and wording until Task 14.
- `app/jobs/scheduler.py` `build_scheduler()`: the one scheduler (`max_instances=1`), used by `app/main.py`.
- `app/orders/no_shows.py` `count_no_shows(db, phone, since)`: per-phone tracking.

**Tests:** `tests/test_jobs.py`, and `tests/test_jobs_postgres.py` covering:
- two runners at once → each order changed and messaged once;
- a held lock makes the other instance skip;
- vendor accept vs request expiry at the same moment → exactly one wins.

### Task 7b: Razorpay Route split (vendor payouts) — implemented behind the flag (launch PR)

**As built:** `app/orders/split.py` (split in paise from the **item total**, so the fee stays with the platform), migration `0012_launch_ready` (not 0006), `reverse_all` on refunds, and a shop without a linked account shows on the admin Overview instead of a WhatsApp alert. Tests: `tests/test_route_and_fee.py`, `tests/test_launch_money_postgres.py`. Switching it on: `docs/runbooks/launch.md`, section 7.

Decided by the founder: vendors are paid through Razorpay Route. Off by default; built after Task 7.

**What Razorpay supports** (checked in the Razorpay docs):
- **Payment Links support Route.** The create-link request takes `options.order.transfers`, an array of `{account, amount (paise), currency: "INR", notes, linked_account_notes, on_hold, on_hold_until}`. The transfer is made automatically once the link is paid. A separate Orders API call is not needed, so we keep Payment Links.
- **Restrictions:** `accept_partial` must be false (it already is), and only INR is supported.
- **Refunds:** `POST /payments/{id}/refund` with `reverse_all: true` takes the transferred amount back from the linked account before the student is refunded. This works for full refunds and for single-account transfers, which is our case: one shop per order.
- **Compliance:** Route needs linked accounts onboarded in the Razorpay dashboard. Razorpay also enforces RBI payment-aggregator compliance on Route accounts, so confirm this account is eligible before switching it on.

**Design:**
- **Setting:** `RAZORPAY_ROUTE_ENABLED` (default `false`; stays off for the demo/test account) in `app/core/config.py` and `.env.example`.
- **Default commission:** `PLATFORM_COMMISSION_PERCENT` setting (decimal, for example `5.00`).
- **Per-shop commission:** a new column `shops.commission_percent` (`Numeric(5,2)`, nullable; `CHECK 0 <= x <= 100`). Null means use the setting. Admin-editable later (Task 14).
- **Split, in paise, at link creation:**
  - `total_paise` is the amount the student pays;
  - `commission_paise = round_half_up(total_paise * percent / 100)`;
  - `vendor_paise = total_paise - commission_paise`, so the two parts always add up to the total.

  The payment gateway fee comes out of the platform share, so the vendor share is exact. The split is stored on the order (`vendor_transfer_paise`, `commission_paise`) so later refunds and reports use the same numbers.
- **Flag on and the shop has `razorpay_account_id`:** `issue_payment_link` adds `options.order.transfers = [{account, amount: vendor_paise, currency: "INR", notes: {order_id}, on_hold: false}]`.
- **Flag on but the shop has no linked account:** the link is created without a transfer, so the money stays with the platform. Log an error and send an admin alert (`ADMIN_ALERT_PHONE`, as for failed logins), at most once per shop per day. Record `route_skipped_no_account` in the audit log.
- **Refunds:** `execute_refund` sends `reverse_all: true` when the order had a transfer, so the platform is not out of pocket. If the reversal fails because the linked account doesn't have enough balance, Razorpay refuses the refund. The refund stays pending, is retried, and an admin alert is sent.
- **Flag off:** behaviour exactly as today, with no transfers.

**Files:** `app/services/razorpay_client.py` (`create_payment_link(..., transfer: Transfer | None)`, `create_refund(..., reverse_transfers: bool)`), `app/orders/payment_links.py`, `app/orders/refunds.py`, `app/models/shop.py`, `app/models/order.py`, migration (`0006_route_split`), `app/core/config.py`, `.env.example`.

**Tests (fake Razorpay client):**
- `test_split_in_paise_adds_up`: table-driven, including amounts where rounding matters, 0% and 100%.
- `test_link_carries_transfer_when_enabled_and_account_set`
- `test_flag_off_sends_no_transfer`
- `test_no_linked_account_keeps_money_and_alerts_admin_once`
- `test_refund_of_routed_payment_reverses_transfer`
- `test_refund_reversal_refused_stays_pending_and_alerts`
- `test_shop_commission_overrides_default`

---

### Task 8: Bot test campus gets slot settings (done)

`tests/bot/campus.py` seeds:
- Alpha Cafe: 09:00–17:00, 3 orders per slot.
- Beta Pizza: 09:00–13:00 and 14:00–17:00, auto-accept paused.
- Delta Empty: no rows, so the default hours apply.

The 39 replays were unchanged. Commit `044cfea`.

### Task 9: Bot checkout with ASAP / Choose a time, accept first then pay (done)

**As built:**
- `app/bot/ordering.py`: pickup prompt, slot list paging, typed times, `place_order` (accept, or request), and the honest payment-link failure.
- New steps: `awaiting_pickup_choice` (`handlers/pickup.py`), `awaiting_slot_choice` (`handlers/slot_choice.py`) and `awaiting_vendor_decision` (`handlers/vendor_wait.py`).
- `app/bot/notify.py`: tells the student when the shop accepts or declines, including "Book" buttons for free times.
- The mode question and the old instant/scheduled checkout are removed (`handlers/mode.py`, `handlers/slot.py`). "hi" goes straight to the areas.
- `PAYMENT_WINDOW_MINUTES` is now 2.

**Copy differences from section 4.3** (chosen with the founder's wording in mind):
- **Pickup buttons:** two buttons, "⚡ ASAP" and "⏰ Choose a time", with "⚡ ASAP: ready by HH:MM" in the body. No third "Add more items" button. When ASAP would be a request, the body adds ", if the shop approves".
- **Accepted:** `Order #N accepted · Pickup HH:MM–HH:MM · Pay ₹X within 2 minutes: <link>`, the same text for auto and manual accept.
- **Request:** the founder's sentence when the slot is full. When auto-accept is paused, the text says the shop is approving orders by hand, because "this slot's limit is full" would not be true then.
- **Rejected or timed out:** "The shop couldn't take this order. Nothing was charged." plus up to 2 free times as "Book …" buttons and "Other shops".
- **Slot list:** full slots are named in the text ("🔴 Full now: …") and are not rows, so they can't be picked. A slot that fills up between the list and the tap becomes a request. Paging uses "More times" and "Earlier times".

**Bugs fixed:**
- #1: invalid input still saves `updated_at`.
- #2: the exact-phone re-query is gone, and phones are normalised.
- #3: typed times are never list rows; ids are the only way to tap.
- #4: today only, in IST, from opening hours.
- #5: menu prices at checkout.
- #6: shop availability from opening hours and limits.
- #7: an unrecognised topping reply asks again.
- #8: sizes sorted, and more than 3 sizes come as a list.
- #9: no "(None)" in item names.
- #10: cancel finds every spelling of the number and resets the conversation.
- #11: an honest message when the payment link fails.
- #12: an unknown step restarts.

Not fixed: #13 (in-memory WhatsApp dedup), left for Task 11.

**Tests:**
- `tests/bot/test_pickup_slots.py` replaces `test_scheduled.py`; each replaced test is mapped in its docstring.
- `tests/bot/test_order_lifecycle.py`: sample conversations (a) to (f).
- Updated `test_navigation.py`, `test_menu_and_cart.py` and `test_resets_and_cancel.py`, each listing what changed and why.
- Every outgoing payload is checked against WhatsApp limits in the harness.

### Task 10: Lifecycle replays

**Files:**
- Test: `tests/bot/test_order_lifecycle.py` (bot, webhook, vendor API and jobs with the fake sender)

Done on `feat/bot-complete`: the lifecycle replays are `tests/bot/test_order_lifecycle.py` (Task 9), and the
"already paid" and status notices are `tests/bot/test_order_status.py`: after an order is placed, the main
menu's first line is the latest active order's status (waiting, pay by, Already paid ✓, preparing, ready).

- [x] **Step 1: Write the replay tests**
  - `test_auto_path`: A1, pay, P1, M1 at 12:20, R1, QR, existing pickup texts
  - `test_request_accepted_path`: Q1, accept, A2, pay, P1
  - `test_request_rejected_then_book_suggestion`: V1, tap `Book 12:45 PM`, A1
  - `test_request_timeout`: V2
  - `test_unpaid`: E1
  - `test_no_show`: N1
- [x] **Step 2:** Run. Failures point at Tasks 5 to 9: fix them there.
- [x] **Step 3:** Commit: `test(bot): accept-first lifecycle replays`.

### Task 11: Student cancel policy and the remaining bot fixes

**Files:**
- Modify:
  - `app/bot/handlers/cancel.py`: section 3.5; normalised phone; state reset (#10)
  - `app/bot/dispatcher.py`: `updated_at` touch on every handled message (#1); unknown step restarts (#12); dedup in the DB (#13)
  - `app/api/webhook.py`: #13
  - `app/bot/handlers/topping.py` (#7); `app/bot/catalog.py` (#8: `ORDER BY current_price, variant`); `app/bot/handlers/menu.py` and `variant.py` (#8: more than 3 variants are sent as a list; #9: label without "(None)")
  - `app/bot/messages.py`: C1, C2, C3
- Create: `app/core/phone.py` with `normalize_phone(raw: str) -> str` (#2, #10)
- Test: `tests/bot/test_cancel_policy.py`, `tests/bot/test_bug_fixes.py`

- [x] **Step 1: Write the failing tests**
  - `test_cancel_request_or_unpaid_c2`
  - `test_cancel_paid_before_deadline_full_refund_c1`
  - `test_cancel_at_deadline_boundary` (Review Focus 5): exactly at `cancel_deadline` is refused with C3; one second before is allowed
  - `test_cancel_preparing_refused_c3`
  - `test_invalid_input_refreshes_staleness_window`
  - `test_unknown_step_restarts`
  - `test_duplicate_message_id_processed_once_across_restart`
  - `test_state_and_orders_use_normalized_phone`
  - `test_unrecognised_topping_reply_reprompts`
  - `test_variants_sorted_and_list_when_more_than_3`
  - `test_topping_prompt_without_variant_has_no_none`
- [x] **Step 2 to 5:** Run (FAIL), implement, run (PASS), commit: `fix(bot): cancel policy, staleness, dedup, phone normalisation, topping/variant fixes`.

Done on `feat/bot-complete`. #13: `app/bot/dedup.py` claims each message id in `processed_whatsapp_messages`
(`INSERT … ON CONFLICT DO NOTHING`) before the dispatcher does anything; the in-memory set in `webhook.py` is
gone. Tests: `tests/bot/test_bug_fixes.py`, `tests/test_whatsapp_dedup_postgres.py` (10 concurrent deliveries,
one reply). The other fixes landed with Task 9; their replays are listed at the top of `test_bug_fixes.py`.

### Task 12: Vendor controls, settings and slot API

**Files:**
- Create: `app/api/shop_controls.py`, `app/api/shop_slots.py`, `app/schemas/slots.py`
- Modify: `app/main.py`
- Test: `tests/test_shop_controls.py`, `tests/test_shop_controls_postgres.py`, `tests/test_shop_slots_api.py`

- [ ] **Step 1: Write the failing tests**
  - `test_limit_plus_minus_bounds`: 1 and 200 are respected
  - `test_controls_concurrent_taps_postgres` (Review Focus 4): 2 concurrent +1 taps give +2
  - `test_busy_add_and_reset_moves_next_asap`: 12:07 with lead 10 gives ASAP 12:30; after +10 it gives 12:30 (12:27 rounds up); after +5 more (lead 25, 12:32) it gives 12:45
  - `test_auto_accept_pause_makes_next_booking_a_request`
  - `test_online_closed_blocks_booking`
  - `test_settings_roundtrip_and_validation`
  - `test_slot_limit_override_and_stop`
  - `test_slots_timeline_counts`
  - `test_prep_list_paid_only`
  - `test_every_route_uses_staff_shop`
- [ ] **Step 2 to 5:** Run (FAIL), implement sections 5.1 and 5.2, run (PASS), commit: `feat(shop): one-tap controls, slot settings and slot timeline API`.

### Task 13: Vendor dashboard

- [ ] Write a failing escaping test in `tests/test_xss_escaping.py` for slot, request and prep-list names.
- [ ] Build the controls bar, requests panel with countdown, timeline, prep list and settings in `static/dashboard.html` (section 5.4). Move from `toggle-accepting-orders` and `/orders/scheduled/aggregated` to the new routes, then remove both old routes.
- [ ] Check by hand at 375 px and desktop width with the seeded campus.
- [ ] Run `pytest -q`, then commit: `feat(dashboard): controls, requests, slot timeline and prep list`.

### Task 14: Admin heatmap, no-shows and legacy removal

**Files:**
- Modify: `app/api/admin.py`, `static/admin.html`; remove the legacy job branch from `app/main.py`, the old grid and functions from `app/bot/slots.py`, and the old 90% / 50% cancel rule. Narrow `ALLOWED` to v2 edges.
- Test: `tests/test_admin_slots.py`

- [ ] **Step 1: Write the failing tests**
  - `test_heatmap_utilization`: 2 Mondays, limit 10, 5 and 7 paid orders give 0.6
  - `test_heatmap_admin_only_and_max_31_days`
  - `test_no_shows_masked_and_counted`
  - `test_admin_cancel_paid_refunds_full`
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement. Remove legacy code **only after** a production query, run by you, shows no orders left in `scheduled`, `scheduled_awaiting_payment`, or without `pickup_slot_id` and not finished.
- [ ] **Step 4:** Run `pytest -q` and `ruff`.
- [ ] **Step 5:** Commit: `feat(admin): slot heatmap and no-show list; remove legacy scheduled flow`.

**Deploy notes:**
- **Migration:** 0005 only adds tables and columns.
- **Order of release:** Tasks 1 to 8 keep the old flow working. Task 9 is the switch-over: deploy it outside meal hours. Old orders finish through the legacy branches until Task 14.

---

## 8. Founder decisions (recorded) and open questions

**Decided:**

| Topic | Decision |
|---|---|
| Order flow | Accept first, then pay. Auto-accept when the slot has room and auto-accept is ON; otherwise a request the vendor answers within 2 minutes. Pay within 2 minutes of acceptance. |
| Q1 Vendor confirmation | Only for requests (slot full or auto-accept paused). There is no auto-pause rule: unanswered requests simply expire after 2 minutes. |
| Q2 Pay window | 2 minutes. |
| Q3 Late payment | Full refund, no order. |
| Q4 No-show | No refund, clear message (N1), counted per phone, no blocking yet. |
| Q5 Student cancel | 100% refund before `slot start − prep lead`. After that, not allowed (C3). |
| Q6 Defaults | 10 orders per 15-minute slot, 10-minute prep lead. |
| Q7 Peak presets | None. Vendor or admin set peak overrides. |
| Q8 Emoji | 🟢 🟡 🔴 with words in the slot list; exception noted in CLAUDE.md. |
| Q9 "Notify me when a spot opens" | Later, not in this plan. |
| Q10 Booking opens | Today's slots bookable from 6:00 AM IST (`SLOT_BOOKING_OPENS_AT`). |
| Vendor payouts | Razorpay Route, behind `RAZORPAY_ROUTE_ENABLED` (off for the demo/test account), with a per-shop platform commission %. See Task 7b. |

**Still open (small, can be answered while Tasks 2 to 8 are built):**

1. **Busy minutes reset.** Should "+5 / +10 min busy" reset to normal by itself (for example after 60 minutes, or at closing), or stay until the vendor taps "Normal"? The plan keeps it **until the vendor taps "Normal"**, and resets it overnight with the daily cleanup job.
2. **Cancel deadline when busy.** The cancel deadline is fixed when the order is placed, using the lead time at that moment (including busy minutes). If the vendor taps "+10 busy" later, existing orders keep their original deadline. Is that fair?
3. **Suggestions while auto-accept is paused.** After a reject or timeout, the plan offers only "Other shops", because any time at the same shop would be another request. Do you want to offer the same shop's times anyway, as new requests?
4. **Student withdrawing a request.** "cancel" while waiting withdraws the request. Should the vendor's dashboard show withdrawn requests for a moment ("withdrawn by student"), or remove them at once? The plan removes them at once.
