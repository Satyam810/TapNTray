# Pickup Slots v2: design and implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every order gets a pickup slot with a hard capacity limit, so a shop never takes more orders for a 15-minute window than it can make, and students stop queueing at rush hour.

**Architecture:** Slots are computed from each shop's opening hours. A `pickup_slots` row per (shop, day, start time) is the database lock that serializes bookings for that slot. Capacity is always counted from the orders themselves, never from a separate counter. Orders are paid first. Every status change goes through one conditional-update function, and every background job is guarded by a Postgres advisory lock, so duplicate webhooks, concurrent students and two app instances cannot double-book, double-refund or double-message.

**Tech Stack:** FastAPI, async SQLAlchemy 2.0, Postgres (Neon) with SQLite for tests, Alembic, APScheduler, Razorpay Payment Links and Refunds, Meta WhatsApp Cloud API.

**Spec:** this document. Sections 1 to 6 are the design, section 7 is the task list, and section 8 is the open questions.

**Status:** plan only. Nothing here is implemented yet. Based on branch `phase-2-bot` at `dc042b4`.

---

## 0. Where we start (what the code does today)

Read before designing. File references are to `phase-2-bot`.

| Area | Today | Problem for v2 |
|---|---|---|
| Slot grid | `app/bot/slots.py` `SLOTS_GRID`: fixed 30-min slots 09:00 to 17:00, same for every shop. A second copy is in `orders.py` `get_scheduled_orders_aggregated`. | Slots don't follow opening hours, have no per-shop length, and the grid is defined twice. |
| Capacity | Per item only: `menu_items.default_slot_capacity`, `item_slot_overrides` (by `"HH:MM"` start). Counted with a plain `SELECT SUM(qty)` and checked in Python. No limit on orders per slot. | No order cap. Two students can both see the last spot and both book it, because nothing locks. |
| Instant vs scheduled | Instant: `pending_vendor`, then the vendor accepts, then `awaiting_payment`, then `confirmed`. Scheduled: `scheduled_awaiting_payment`, then paid, then `scheduled`, then the job moves it to `confirmed` 20 min before the slot. | Two flows and two drop-off points. Instant orders have no time. |
| Order fields | `scheduled_date` (IST date stored as UTC midnight), `scheduled_slot_start/end` (strings), `reminder_sent`, `razorpay_payment_link_id`, `checkout_amount`, `refund_amount`. | No payment id, no refund status, no slot FK. |
| Status changes | Direct `order.status = ...` in `orders.py`, `main.py` and `razorpay_webhook.py`. | Breaks the CLAUDE.md rule (one conditional transition function). Concurrent requests overwrite each other. |
| Jobs | One `auto_expire_orders` every 30 s (`main.py`): vendor expiry, payment expiry, abandoned, scheduled auto-activation, reminders. Sends WhatsApp **before** commit, and commits only if certain lists are non-empty. | **Reminder bug:** `reminder_sent=True` is never committed when it is the only change, so the reminder is resent every 30 s until the order changes. No guard against two instances running the job. Messages go out even if the commit later fails. |
| Payment webhook | `razorpay_webhook.py`: HMAC check, finds the order, guards on status, sets the status. | Status guard is a read-then-write (race). No event dedup. A payment that arrives after expiry is ignored and the student is never refunded. The payment id is not stored. |
| Order number | `get_next_order_number`: `MAX(order_number)+1`. | Two orders placed at the same moment get the same number. |
| WhatsApp dedup | In-memory set, cleared at 10k (bug #13). | Lost on restart, not shared between instances. |

Refactor bug list (from the step-1 report) and where this plan fixes each one:

| # | Bug | Fixed in |
|---|---|---|
| 1 | Invalid input doesn't refresh `updated_at` | Task 11 |
| 2 | Scheduled "done" re-reads state by exact phone | Task 9 (the re-query is removed) and Task 11 (phone normalised once) |
| 3 | "1:15" read as slot #1 | Task 9 (slots picked by list-row id; typed text is only ever a time) |
| 4 | Before 7 AM, "Tomorrow" label on today's slots | Task 2 and Task 9 (today only, from opening hours, no day labels) |
| 5 | Prices as float in `cart_json` | Task 9 (cart keeps ids and qty; prices are read from the DB when the order is created) |
| 6 | Shop availability checks one arbitrary item | Task 9 (`shop_has_bookable_slot` uses order capacity) |
| 7 | Unrecognised topping reply adds the pizza silently | Task 11 |
| 8 | Variant order not fixed; more than 3 variants hidden | Task 11 |
| 9 | "(None)" in the topping prompt | Task 11 |
| 10 | Cancel matches phone exactly and leaves the state | Task 11 |
| 11 | "Your slot is saved" when nothing was saved | Task 9 |
| 12 | Unknown step: no reply | Task 11 |
| 13 | In-memory WhatsApp dedup | Task 11 |
| new | Reminder resent every 30 s | Task 7 |
| new | Duplicate order numbers under concurrency | Task 1 |
| new | Status changes without a conditional update | Task 1, then used everywhere |
| new | Jobs could run twice and send before commit | Task 7 |

---

## 1. Data model and migration 0005

One migration, `alembic/versions/0005_pickup_slots_v2.py`. It only adds things: no column is dropped and no status is removed, so old rows stay valid. Models are updated to match, and `tests/test_models_match_migrated_schema.py` keeps them in sync.

### 1.1 Shop slot settings: new columns on `shops`

| Column | Type | Default | Check |
|---|---|---|---|
| `slot_length_minutes` | int not null | 15 | `IN (10, 15, 20, 30)` |
| `max_orders_per_slot` | int not null | 10 | `> 0` |
| `prep_lead_minutes` | int not null | 10 | `BETWEEN 0 AND 120` |
| `vendor_accept_minutes` | int not null | 5 | `BETWEEN 1 AND 30` |

These are columns, not a separate table: there is exactly one value per shop and every slot query needs them.

### 1.2 `shop_opening_hours` (new)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk shops, `ON DELETE CASCADE` | indexed |
| `weekday` | smallint not null | 0 = Monday … 6 = Sunday, `CHECK BETWEEN 0 AND 6` |
| `opens_at` | time not null | IST wall-clock time |
| `closes_at` | time not null | `CHECK closes_at > opens_at` (no overnight opening) |

Several rows per day are allowed, for example a lunch break: 08:00 to 11:00 and 12:00 to 17:00. Unique on `(shop_id, weekday, opens_at)`. Overlapping rows are rejected by the API (Task 12), not by the database.
**Backfill:** every existing shop gets 09:00 to 17:00 on all 7 days, so nothing changes for students on day one.

### 1.3 `shop_capacity_rules` (new): peak-hour overrides

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk, cascade | indexed |
| `weekday` | smallint null | null = every day |
| `starts_at`, `ends_at` | time not null | `CHECK ends_at > starts_at` |
| `max_orders` | int not null | `CHECK >= 0` (0 = closed in that window) |

### 1.4 `pickup_slots` (new): one row per real slot, created when first needed

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `shop_id` | uuid fk shops | |
| `slot_date` | date not null | IST date |
| `starts_at`, `ends_at` | time not null | IST |
| `capacity_override` | int null | `CHECK >= 0`. Null = use rules. 0 = vendor paused this slot. |
| `created_at` | timestamptz | |

Unique on `(shop_id, slot_date, starts_at)`. This row is what bookings lock (section 2.4). There is no booked-count column on purpose: the count always comes from `orders`, so it can never drift.

### 1.5 `orders`: new columns

| Column | Type | Notes |
|---|---|---|
| `pickup_slot_id` | uuid fk pickup_slots null | indexed. Null for old orders. |
| `ready_by` | timestamptz null | Slot start, shown as "Ready by". |
| `pickup_deadline` | timestamptz null | Slot end + grace. After this the order is a no-show. |
| `payment_expires_at` | timestamptz null | Replaces the "`updated_at` older than N min" rule. |
| `paid_at` | timestamptz null | |
| `razorpay_payment_id` | text null | Unique where not null. Used for refunds, so we stop resolving the payment through the link. |
| `refund_status` | varchar(20) not null default `'none'` | `CHECK IN ('none','pending','processed','failed')` |
| `razorpay_refund_id` | text null | |
| `refund_reason` | varchar(40) null | `vendor_rejected`, `vendor_timeout`, `late_payment`, `duplicate_payment`, `student_cancelled`, `no_show` |
| `reminder_sent_at` | timestamptz null | Replaces `reminder_sent` for v2 orders. The old column stays and the old job keeps reading it. |
| `cancel_reason` | varchar(40) null | For example `payment_link_failed`. |

New index: `(pickup_slot_id, status)` for capacity counts.
The existing `scheduled_date` and `scheduled_slot_start/end` are **also written** for v2 orders until Task 13 switches the dashboard over, so the current dashboard keeps working.

### 1.6 `OrderStatus`: no new values

v2 uses only existing statuses (section 3). `scheduled` and `scheduled_awaiting_payment` stay in the enum and CHECK constraint for old rows, but no new order uses them.

### 1.7 Idempotency tables (new)

| Table | Columns | Purpose |
|---|---|---|
| `payment_events` | `event_id` text pk, `event_type` text, `order_id` uuid null, `received_at` timestamptz | Razorpay sends `X-Razorpay-Event-Id`. Insert first with `ON CONFLICT DO NOTHING`: a conflict means a duplicate delivery, so answer 200 and do nothing. |
| `processed_whatsapp_messages` | `message_id` text pk, `received_at` timestamptz | Replaces the in-memory set (bug #13). Cleaned after 2 days. |
| `shop_order_counters` | `shop_id` uuid, `day` date, `last_number` int, pk `(shop_id, day)` | `INSERT … ON CONFLICT (shop_id, day) DO UPDATE SET last_number = shop_order_counters.last_number + 1 RETURNING last_number`. Atomic order numbers. |

### 1.8 Settings (`app/core/config.py` and `.env.example`)

| Setting | Default | Meaning |
|---|---|---|
| `PAYMENT_WINDOW_MINUTES` | 3 → **5** | How long a slot is held while unpaid (open question Q2). |
| `PICKUP_GRACE_MINUTES` | 20 | After slot end, before no-show. |
| `REMINDER_LEAD_MINUTES` | 10 | |
| `SLOT_FEW_LEFT_THRESHOLD` | 2 | "Few left" when this many or fewer spots remain. |
| `SLOT_LIST_PAGE_SIZE` | 8 | Slot rows per WhatsApp list (plus up to 2 navigation rows, 10 rows total). |

`VENDOR_ACCEPT_TIMEOUT_MINUTES` becomes the default for the new per-shop `vendor_accept_minutes`.

---

## 2. Slot and capacity algorithm

All of this lives in a new module, `app/slots/` (not `app/bot/`), because the bot, the vendor API, the admin API and the jobs all use it.

### 2.1 Today's slots for a shop (pure function, no DB)

```
generate_slots(day, hours_for_weekday, slot_length) -> list[(start, end)]
  for each opening window (opens_at, closes_at), sorted:
      t = opens_at
      while t + slot_length <= closes_at:
          yield (t, t + slot_length);  t += slot_length
```

A window that isn't a whole number of slots loses its last partial slot. For example, 09:00 to 16:50 with 15-minute slots ends at 16:30 to 16:45.

### 2.2 Effective capacity of one slot

The first match wins:
1. `pickup_slots.capacity_override`, if the row exists and the value isn't null. 0 means paused.
2. A `shop_capacity_rules` row whose `[starts_at, ends_at)` contains the slot start, and whose `weekday` equals the slot's weekday or is null. A weekday-specific rule beats an every-day rule. If two rules still tie, the later `starts_at` wins.
3. `shops.max_orders_per_slot`.

### 2.3 What students see

- **Bookable from:** `earliest_start = now_ist + prep_lead_minutes`, rounded up to the next slot boundary. Slots starting earlier aren't offered.
- **Booked:** the number of orders with `pickup_slot_id = slot` and `status IN HOLDING`, where:

  ```
  HOLDING = {awaiting_payment, pending_vendor, confirmed, preparing, ready, picked_up, abandoned}
  ```

  `abandoned` (no-show) and `picked_up` still used the kitchen's time, so they count. Expired, rejected and cancelled orders free their spot automatically, with no release step to forget.
- **Item caps:** keep `default_slot_capacity` and `item_slot_overrides` (keyed by the slot's `"HH:MM"` start, which still works with 15-minute slots). Item units booked = `SUM(order_items.qty)` over holding orders in that slot. A slot is full **for this cart** if any cart item would go over its cap.
- **Fill level** (orders only, the same for every student):
  - remaining = capacity − booked
  - `full` if remaining ≤ 0 or capacity = 0
  - `few_left` if remaining ≤ `SLOT_FEW_LEFT_THRESHOLD`
  - otherwise `available`
- **For this cart:** a slot that has order spots but fails an item cap is shown as full.
- **ASAP:** the first slot from `earliest_start` that is bookable for this cart. Shown as "Ready by {slot start}".
- **Nearest free** to a time T: bookable slots sorted by `|start − T|`, with the earlier one first on a tie. Return the top 2.

Fixes #6: "does this shop have any slot today?" is `any(bookable)` over all remaining slots with an empty cart (orders only).

### 2.4 Booking with a database guarantee (the last-spot race)

Booking happens in **one transaction**, inside `reserve_slot()`:

```
BEGIN;
INSERT INTO pickup_slots (id, shop_id, slot_date, starts_at, ends_at)
     VALUES (...) ON CONFLICT (shop_id, slot_date, starts_at) DO NOTHING;
SELECT * FROM pickup_slots
 WHERE shop_id = :shop AND slot_date = :day AND starts_at = :start
   FOR UPDATE;                                   -- (1) one booking per slot at a time
cap    := effective_capacity(...)                -- reads capacity_override from the locked row
booked := SELECT count(*) FROM orders WHERE pickup_slot_id = :slot AND status IN HOLDING;
IF booked >= cap THEN ROLLBACK; RETURN Full;
FOR each capped item in the cart (sorted by id):
    used := SELECT coalesce(sum(oi.qty),0) FROM order_items oi JOIN orders o ...
            WHERE o.pickup_slot_id = :slot AND o.status IN HOLDING AND oi.menu_item_id = :item;
    IF used + qty > item_cap THEN ROLLBACK; RETURN Full;
INSERT order (status = awaiting_payment, pickup_slot_id = :slot, payment_expires_at = now + window, ...);
INSERT order_items (prices read from menu_items now, never from the cart);
COMMIT;                                          -- releases (1)
```

Why this is safe:
- `SELECT … FOR UPDATE` on the slot row means a second transaction booking the **same slot** blocks at (1) until the first commits.
- It then counts again and sees the first order. Postgres runs each statement in READ COMMITTED with a fresh snapshot, so the count after the lock includes the committed row.
- Bookings for different slots don't block each other.
- The order count comes from `orders`, so expiry, cancellation and rejection free the spot with no bookkeeping.
- There is no counter column that could drift and no `UPDATE … SET booked = booked - 1` that could run twice.

Two more rules:
- **The Razorpay call happens after COMMIT, never while holding the lock.** If link creation fails, the order is moved `awaiting_payment → cancelled` with `cancel_reason='payment_link_failed'` through `transition_order`. That frees the spot, and the student gets an honest message (bug #11).
- **ASAP under contention:** try the ASAP slot. If `Full`, try the next bookable slot, up to 3 attempts, then show the slot list.

Vendor lowering capacity below the current bookings is allowed. Existing orders stay; new bookings are refused.

**SQLite (tests):** `FOR UPDATE` is not emitted, and SQLite serializes writers anyway. The real race is tested on Postgres in CI (Task 3) with two sessions racing for the last spot via `asyncio.gather`. Exactly one must win.

### 2.5 Order numbers

`next_order_number(db, shop_id, day) -> int` uses `shop_order_counters` (section 1.7), in the same transaction as the order insert. This replaces `get_next_order_number` (the max + 1 race).

---

## 3. Order state machine (pay-first)

### 3.1 States used by v2

```
                   payment link sent
 (cart) ──reserve──► awaiting_payment ──paid (webhook)──► pending_vendor ──accept──► confirmed ──► preparing ──► ready ──QR scan──► picked_up
                         │   │                                │    │                    │  (optional step)      │
          window over ───┘   └─ link failed                   │    └─ no answer in      │                       └─ pickup_deadline passed ──► abandoned (no-show)
                         ▼        ▼                           │       vendor_accept_    └─ student cancel ──► cancelled (+ partial refund, existing policy)
                 payment_expired  cancelled                   │       minutes ──► vendor_expired (+ full refund)
                                                              └─ reject ──► rejected (+ full refund)
```

- **Allowed transitions:** a single table `ALLOWED: dict[OrderStatus, set[OrderStatus]]` in `app/orders/transitions.py`. Anything not listed is refused.
- **Change function:** `transition_order(db, order_id, to, *, expected: set[OrderStatus], **fields) -> Order | None`. It runs one statement:
  `UPDATE orders SET status=:to, updated_at=now(), <fields> WHERE id=:id AND status IN (:expected) RETURNING *`.
  It returns `None` when another request moved the order first, and the caller treats that as "already handled". It also writes the `AuditLog` row in the same transaction. Every status change in the app goes through it, which meets the CLAUDE.md rule.
- **Messages and notifications after commit:** WhatsApp messages and `manager.notify` are sent only **after** the transaction commits, and only by the caller whose `transition_order` returned a row. Duplicate requests therefore never send duplicate messages.
- **When the vendor sees an order:** vendors see only paid orders (`pending_vendor` and later). `awaiting_payment` orders appear only as "held" in the slot fill level.

### 3.2 Payment link expiry

- **Hold window:** at booking, `payment_expires_at = now + PAYMENT_WINDOW_MINUTES` (5).
- **Razorpay backstop:** the link is also created with Razorpay `expire_by`. Razorpay requires `expire_by` to be at least 15 minutes in the future (to be confirmed against current Razorpay docs in Task 4), so set it to `max(payment_expires_at, now + 16 min)`. Our own job, not Razorpay, enforces the 5-minute hold.
- **Expiry job (section 6):** `awaiting_payment → payment_expired`, conditional on `payment_expires_at < now`. Then cancel the link through the API (best effort; it already exists as `cancel_razorpay_payment_link`) and send the student a message. The spot is freed by the status change.

### 3.3 Webhook handling (`POST /webhook/razorpay`)

1. Verify the HMAC (unchanged). Accept `payment_link.paid` and `payment.captured`. Ignore other events with 200.
2. Insert into `payment_events(event_id)` with `ON CONFLICT DO NOTHING`. If nothing was inserted, return `{"status":"ok","detail":"duplicate event"}`.
3. Find the order (reference_id, then notes.order_id, then the link id; unchanged). Extract `payment_id`.
4. Call `transition_order(order, pending_vendor, expected={awaiting_payment}, paid_at=now, razorpay_payment_id=payment_id)`.
   - If it moved: commit, notify the dashboard, send message P1 to the student. Done.
5. If the order did not move, read its current status:
   - **Already paid** (`pending_vendor`, `confirmed`, `preparing`, `ready`, `picked_up`) and `razorpay_payment_id` equals this payment: duplicate. Do nothing.
   - **Already paid and the payment id is different** (the student paid twice through two tabs): refund the **second** payment in full, `refund_reason='duplicate_payment'`, and send message P6.
   - **`payment_expired` or `cancelled`** (payment arrived late): store `razorpay_payment_id` and `paid_at`, call `start_refund(order, full, 'late_payment')`, and send message P5. The order is **not** brought back to life: the spot may be gone (open question Q3).
6. Always return 200 after step 2, so Razorpay stops retrying. Errors after the event row is stored are logged, and the refund job picks up anything stuck.

The event row and the transition are in the **same** transaction. If processing crashes, the event row is rolled back too, and Razorpay's retry is processed normally.

### 3.4 Refunds (one path for every reason)

```
start_refund(db, order, amount, reason) -> bool
  UPDATE orders SET refund_status='pending', refund_amount=:amount, refund_reason=:reason
   WHERE id=:id AND refund_status='none' RETURNING id      -- only one caller wins
  commit; if won: await execute_refund(order)               -- the Razorpay call, outside the transaction
execute_refund(order):
  refund_id = create_razorpay_refund(order.razorpay_payment_id, amount, notes={order_id, reason})
  UPDATE ... SET refund_status='processed', razorpay_refund_id=:rid WHERE id=:id AND refund_status IN ('pending','failed')
  on error: SET refund_status='failed'
```

- **Retry:** the refund job retries `pending` rows older than 2 minutes and `failed` rows, every 5 minutes, at most 5 times. The attempt count is the number of `refund_attempt` audit rows.
- **Before each retry:** call Razorpay `GET /payments/{id}/refunds`. If a refund with `notes.order_id` already exists, record it instead of creating a second one. This covers "Razorpay refunded but we crashed before saving".
- **Who triggers it:** vendor reject (full), vendor timeout (full), late payment (full), duplicate payment (full, second payment), student cancel (existing 90% / 50% rule, Q5), and no-show (Q4).
- **Over-refund guard:** the existing `CHECK refund_amount <= checkout_amount` still blocks it.

### 3.5 Vendor accept and reject (paid orders)

- **Accept:** `pending_vendor → confirmed`, then message P2.
- **Reject:** `pending_vendor → rejected`, then `start_refund(full, 'vendor_rejected')`, then message P3.
- **Timeout:** the job moves `pending_vendor` orders whose `paid_at + vendor_accept_minutes < now` to `vendor_expired`, then `start_refund(full, 'vendor_timeout')`, then message P4.
- **Payment link at accept:** the old accept endpoint created the payment link. Now, accepting an order that has no `paid_at` returns 409. Old pre-v2 orders still in `pending_vendor` with no payment are handled by the old code path until they expire, within 2 minutes of deploy.

### 3.6 Ready, pickup and no-show

- **Mark ready:** `confirmed|preparing → ready` sends message R1 with the QR link and "pick up by".
- **QR scan:** `ready → picked_up` (unchanged, now through `transition_order`).
- **No-show:** the job moves `ready|confirmed|preparing → abandoned` when `pickup_deadline < now`. `pickup_deadline` = slot end + `PICKUP_GRACE_MINUTES` (20). Message N1. What happens to the money depends on Q4. The default in this plan is no refund, and the vendor dashboard keeps showing the order under "Not collected" so the vendor can still hand it over.

---

## 4. Bot flow and exact WhatsApp messages

### 4.1 Platform limits we design to

| Item | Limit |
|---|---|
| Reply buttons | at most 3; title at most 20 characters |
| List message | at most 10 rows in total across sections; row title at most 24, row description at most 72, button label at most 20, section title at most 24 |
| Interactive body | at most 1024 characters |

A test asserts every payload the bot builds against these limits (Task 9).

**Emoji:** CLAUDE.md says "no emoji as icons". You asked for 🟢 🟡 🔴, so they're used, but always next to a word ("🟢 Available"), never alone. The meaning doesn't depend on colour and is read out properly by screen readers. See Q8.

### 4.2 Flow change

```
hi → area → sub-area → shop → category → items … → "done"
   → [P0 buttons: ASAP | Choose a time | Add more items]
        ASAP          → reserve ASAP slot → [payment message]
        Choose a time → [slot list] → tap a row → reserve → [payment message]
                                  └ or type "1:15 pm" → nearest free → [confirm buttons] → reserve → [payment message]
        Add more items→ back to the menu page
```

- **Mode question removed:** the "Order Now / Schedule for Later" question is gone, because every order now has a slot. "hi" goes straight to the area list. The rest of the browse redesign (Browse/Search/Reorder, no sub-area) is a separate plan.
- **New conversation steps:** `awaiting_pickup_choice` and `awaiting_slot_choice`. `awaiting_mode` and `awaiting_slot_selection` are removed from the dispatcher table. A message arriving in a removed step goes to the welcome restart (Task 11, bug #12).
- **After booking:** the conversation state is deleted when the payment link is sent (as today). If link creation fails, the state is kept at `awaiting_pickup_choice` so "done" works again.

### 4.3 Messages

Placeholders: `{shop}` is the shop name, `{n}` the order number, `{time}` like `1:00 PM` (format `%-I:%M %p`), and `{lines}` one line per item, `{qty} x {name} - Rs. {line_total:.2f}`, with the variant in brackets when present.

**P0: pickup choice** (buttons, after "done" with a non-empty cart)

```
Your order from {shop}:
{lines}
Items total: Rs. {item_total:.2f}

When do you want to pick it up?
```

| Button id | Title (max 20) |
|---|---|
| `when_asap` | `ASAP, ready {h:mm}` (for example `ASAP, ready 12:45` is 17 characters; no AM/PM, to stay at 20 or less) |
| `when_choose` | `Choose a time` |
| `when_more` | `Add more items` |

If no slot is bookable today, send this text instead and keep the cart:

```
Sorry, {shop} has no pickup times left today. Reply 'hi' to choose another shop.
```

**S1: slot list** (list message, button label `See times`)

```
Pickup times at {shop} today:
🟢 Available   🟡 Few left
{full_line}
You can also type a time, like 1:15 pm.
```

- `{full_line}` is `🔴 Full: 12:30 PM, 12:45 PM` (the full slots inside this page's time range, at most 6 listed, then `and more`). It is left out when no slot is full.
- **Rows:** up to 8 bookable slots in time order, from ASAP onwards:

  | Row id | Title (max 24) | Description |
  |---|---|---|
  | `slot_{HHMM}` | `{start} - {end}` (for example `12:45 PM - 1:00 PM`, 18 characters) | `🟢 Available` or `🟡 Only {k} left` |
  | `slots_after_{HHMM}` (only if more slots follow) | `Later times` | `After {time}` |
  | `slots_before_{HHMM}` (only on page 2 or later) | `Earlier times` | `Before {time}` |

- **Full slots are never rows**, so they can't be picked.

**S2: tapped a slot that filled up in the meantime** (text, then S1 again)

```
Sorry, {time} just filled up. Nearest free times: {alt1} and {alt2}.
```

With one alternative it reads `Nearest free time: {alt1}.` With none, P0's "no pickup times left" text is sent instead.

**S3: typed a time** (`parse_pickup_time` reads `1:15`, `1:15 pm`, `13:15`, `1 pm`; bare numbers 1 to 7 mean PM, as today)
- **Exact free slot:** go straight to booking.
- **Otherwise, buttons:**

  ```
  {typed} is not available. The nearest free time is {alt1}.
  ```

  | Button id | Title |
  |---|---|
  | `slot_{HHMM}` | `Book {alt1}` (for example `Book 1:30 PM`) |
  | `when_choose` | `See all times` |

- **Not a time:** `Please tap a time from the list, or type one like 1:15 pm.` followed by S1.

**P-link: order placed, pay now** (text)

```
Order #{n} from {shop}
{lines}
Items: Rs. {item_total:.2f}
Payment fee: Rs. {fee:.2f}
Total: Rs. {checkout_amount:.2f}

Ready by {ready_time}. Please pick up by {deadline_time}.
Pay within {window} minutes to keep this time:
{short_url}
```

The fee is shown separately, as the roadmap asks ("show the fee clearly before payment").

**P-fail: payment link could not be created** (text, bug #11)

```
We could not create the payment link, so the order was not placed and nothing was charged. Your cart is still here: reply 'done' to try again.
```

| Id | When | Text |
|---|---|---|
| P1 | paid | `Payment received for order #{n}. Waiting for {shop} to confirm it.` |
| P2 | vendor accepted | `{shop} accepted order #{n}. It will be ready by {ready_time}.` |
| P3 | vendor rejected | `Sorry, {shop} could not take order #{n}. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |
| P4 | vendor timeout | `{shop} did not confirm order #{n} in time, so it was cancelled. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |
| P5 | late payment | `Your payment for order #{n} arrived after the time ran out, so the order was not placed. Your full payment of Rs. {amount:.2f} will be refunded, usually within 5-7 working days. Reply 'hi' to order again.` |
| P6 | paid twice | `We received two payments for order #{n}. The extra Rs. {amount:.2f} will be refunded, usually within 5-7 working days.` |
| E1 | payment window over | `The payment time for order #{n} ran out, so the {ready_time} pickup time was released. Nothing was charged. Reply 'hi' to order again.` |
| M1 | reminder (10 min before) | `Reminder: order #{n} from {shop} will be ready at {ready_time}. Please pick up by {deadline_time}.` |
| R1 | ready | `Your order #{n} is ready! Please pick up by {deadline_time}.\nShow this QR code at the counter:\n{receipt_url}` |
| N1 | no-show | `Order #{n} was not picked up by {deadline_time}. {no_show_policy_sentence}` (wording follows Q4; default: `Please contact {shop} if this is a mistake.`) |

Unchanged texts (welcome, area/shop/category lists, menu pages, cancel replies) keep their current snapshots, except that the welcome loses the mode question.

### 4.4 Ids and parsing rules (bug #3)

- **Row and button ids** are the only way a slot is selected by number: `slot_{HHMM}` (for example `slot_1245`), `when_asap`, `when_choose`, `when_more`.
- **Typed text** at `awaiting_slot_choice` is parsed **only** as a time, never as a list position.
- **`HHMM` resolution:** the slot is looked up against today's generated slots for that shop. An id that isn't a real slot today is "not available".

---

## 5. Vendor and admin API

All vendor routes require a staff JWT, and the shop comes from `staff.shop_id`, never from the request. Admin routes require the admin JWT plus TOTP session (existing `deps`).

### 5.1 Vendor (`app/api/shop_slots.py`, prefix `/shop`)

| Method and path | Body / query | Returns |
|---|---|---|
| `GET /shop/slot-settings` | – | `{slot_length_minutes, max_orders_per_slot, prep_lead_minutes, vendor_accept_minutes, opening_hours: [{weekday, opens_at, closes_at}], capacity_rules: [{id, weekday, starts_at, ends_at, max_orders}]}` |
| `PUT /shop/slot-settings` | same shape (opening hours and rules replaced as a whole) | the saved settings. 422 on overlapping hours, `closes_at <= opens_at`, a slot length not in {10,15,20,30}, or values out of range. |
| `GET /shop/slots?date=YYYY-MM-DD` (default today; today only for now, any other date → 422) | – | `[{starts_at, ends_at, capacity, booked, held_unpaid, fill: available\|few_left\|full\|paused\|past, item_caps_hit: [names]}]` |
| `PUT /shop/slots/{HHMM}/capacity` | `{max_orders: int\|null}` (0 = pause, null = back to rules) | the slot row. Today only. A slot that isn't in today's generated slots → 404. |
| `GET /shop/slots/prep-list?date=` | – | `[{starts_at, ends_at, orders: [{id, order_number, status}], items: [{name, variant, qty}]}]`. Only paid orders (`pending_vendor` and later, not `abandoned`). Replaces `/orders/scheduled/aggregated` (kept until the dashboard switches, then removed in Task 14). |

Existing order actions (`/orders/{id}/accept|reject|mark-ready|mark-picked-up|mark-abandoned`, `/orders/verify-pickup`, `/orders/{id}/cancel`, `/orders/{id}/reschedule`) keep their URLs but use `transition_order`. Reject now refunds. Reschedule uses `reserve_slot`-style locking on the target slot.

### 5.2 Dashboard (`static/dashboard.html`)

- **Slot timeline:** the day's slots as a row of blocks with a fill bar (`booked/capacity`) and a text label ("6 of 10"). Paused slots are hatched, with a "Paused" label. Clicking a block opens pause/resume and the capacity override.
- **Prep list:** per slot, item totals, then order numbers.
- **Settings panel:** opening hours per weekday, slot length, max orders per slot, peak rules, prep lead time and accept time.
- **Live updates:** SSE `refresh` (unchanged).
- **Escaping:** all names are escaped (CLAUDE.md).

### 5.3 Admin (`app/api/admin.py`)

| Method and path | Returns |
|---|---|
| `GET /admin/slots/heatmap?shop_id=&from=&to=` (max 31 days) | `{weekdays: [0..6], slot_starts: ["08:00",…], cells: [[{utilization: 0..1, orders, capacity, no_shows}]]}`. Utilization = paid orders ÷ capacity, averaged over the dates in range for that weekday and slot start. |
| `PUT /admin/shops/{id}/slot-settings` | Same body as the vendor PUT (for onboarding). |

`static/admin.html` draws the heatmap as a weekday × time grid, with the value printed in each cell and not shown by colour alone.

---

## 6. Background jobs

Replace the single `auto_expire_orders` with small jobs in `app/jobs/`. Each job:

1. Opens its own session and takes `pg_try_advisory_xact_lock(<job key>)`. If the lock isn't granted, another instance is running it, so return. SQLite skips this.
2. Selects candidate ids with `LIMIT 100`.
3. For each id, calls `transition_order(..., expected={...})` (or a conditional `UPDATE … RETURNING` for non-status fields), and commits per order.
4. Sends the WhatsApp message **after** that commit, and only when the row was actually updated.

Even if the lock were bypassed (two instances, a crash mid-run), the conditional update means each order changes and is messaged at most once. The lock just saves wasted work.

| Job | Every | Picks | Change | Message |
|---|---|---|---|---|
| `expire_unpaid` | 30 s | `awaiting_payment` and `payment_expires_at < now` | → `payment_expired`, then cancel the link (best effort) | E1 |
| `vendor_timeout` | 30 s | `pending_vendor` and `paid_at + shop.vendor_accept_minutes < now` | → `vendor_expired`, then `start_refund(full)` | P4 |
| `send_reminders` | 60 s | `status IN (confirmed, preparing, ready)`, `reminder_sent_at IS NULL`, `ready_by - REMINDER_LEAD_MINUTES <= now < pickup_deadline` | `UPDATE … SET reminder_sent_at=now WHERE id=:id AND reminder_sent_at IS NULL RETURNING` | M1 (fixes the reminder spam) |
| `mark_no_shows` | 60 s | `status IN (confirmed, preparing, ready)` and `pickup_deadline < now` | → `abandoned`, plus a refund per Q4 | N1 |
| `retry_refunds` | 5 min | `refund_status IN ('pending','failed')` (pending only if older than 2 min), fewer than 5 attempts | `execute_refund` | – |
| `cleanup` | 12 h | `processed_whatsapp_messages` and `payment_events` older than 2 days, plus the rate-limit cleanup (existing) | delete | – |
| Legacy (remove in Task 14) | 30 s | old `scheduled` orders (auto-activate) and old `pending_vendor` unpaid orders | existing logic, but through `transition_order` | existing texts |

Job keys are stable integers in `app/jobs/locks.py`, for example `EXPIRE_UNPAID = 72001`.

---

## 7. Implementation plan

### Global Constraints

- Alembic is the only way to change the schema: one migration, `0005_pickup_slots_v2`, plus later revisions only if a task needs one. No raw ALTER in app code.
- Every order status change goes through `transition_order` (conditional `UPDATE … WHERE status IN … RETURNING`).
- Money paths (webhook, refund, payment expiry) are idempotent and covered by tests, including duplicate delivery.
- Every vendor route checks the shop from `staff.shop_id`.
- WhatsApp sends happen after commit, and only by the request or job that won the conditional update.
- Mask phone numbers in logs; use `logging`, not `print`.
- Bot copy is exactly as in section 4.3. Changing it means re-recording snapshots with `BOT_SNAPSHOT_UPDATE=1 pytest tests/bot` and reviewing the snapshot diff in the PR.
- WhatsApp limits: 3 buttons with titles of 20 characters or less; 10 list rows, row titles of 24 or less, descriptions of 72 or less, body of 1024 or less.
- Times are IST (`Asia/Kolkata`) for slots. Timestamps are stored as timestamptz in UTC.
- `ruff check app tests alembic scripts` and `pytest -q` are green after every task. Postgres-only tests run in the CI Postgres job.
- Do not push to main.

### Review Focus

1. **Two students tapping the last spot at once:** exactly one order is created and the other gets S2. Test: `test_reserve_last_spot_race_postgres` (Task 3).
2. **Razorpay delivering `payment_link.paid` twice, or `payment.captured` plus `payment_link.paid` for one payment:** one transition, one P1, no refund. Test: `test_webhook_duplicate_and_double_event_types` (Task 5).
3. **A payment that lands after the hold expired:** a full refund exactly once, and the order stays expired. Test: `test_late_payment_refunds_once` (Task 5).
4. **Vendor shrinks capacity or pauses a slot while students are booking:** existing orders are untouched and new bookings are refused. Test: `test_pause_slot_blocks_new_bookings_keeps_existing` (Task 12).
5. **Clock edges:** booking at closing time, prep lead pushing past the last slot, and a shop with a lunch break. The student sees "no pickup times left", not an error. Test: `test_slots_edges_close_lead_and_break` (Task 2).

---

### Task 1: `transition_order` and atomic order numbers

**Files:**
- Create: `app/orders/__init__.py`, `app/orders/transitions.py`, `app/orders/numbers.py`
- Modify: `app/api/orders.py`, `app/api/razorpay_webhook.py`, `app/main.py`, `app/bot/handlers/checkout.py`, `app/bot/handlers/slot.py` (every `order.status =` and `get_next_order_number` use)
- Create migration part: `shop_order_counters` (this task adds `alembic/versions/0005_pickup_slots_v2.py` with this table only; Task 2 extends the same revision before it is ever deployed)
- Test: `tests/test_order_transitions.py`

**Interfaces:**
- Produces:
  - `ALLOWED: dict[OrderStatus, frozenset[OrderStatus]]`
  - `async def transition_order(db, order_id: uuid.UUID, to: OrderStatus, *, expected: set[OrderStatus], staff_id: uuid.UUID | None = None, action: str | None = None, **fields) -> Order | None`. It doesn't commit; the caller commits. It raises `ValueError` if `to` isn't in `ALLOWED[s]` for some `s` in `expected`.
  - `async def next_order_number(db, shop_id: uuid.UUID, day: date) -> int`.

- [ ] **Step 1: Write failing tests**
  - `test_transition_moves_only_from_expected`: an order in `confirmed`; `transition_order(..., to=ready, expected={confirmed})` returns the order with status `ready`. A second identical call returns `None`.
  - `test_transition_writes_audit_row`: the action defaults to `to.value`.
  - `test_transition_rejects_disallowed_edge`: `picked_up → pending_vendor` raises `ValueError`.
  - `test_next_order_number_increments_per_shop_and_day`: 1, 2 for shop A, 1 for shop B, and 1 again for the next day.
  - `test_next_order_number_concurrent_postgres` (marked `postgres`, skipped on SQLite like `test_menu_cleanup_postgres.py`): 20 concurrent calls give 20 distinct numbers.
- [ ] **Step 2:** Run `pytest tests/test_order_transitions.py -v`. Expect FAIL (module missing).
- [ ] **Step 3:** Implement. On SQLite use `UPDATE … RETURNING` (SQLite 3.35+); on Postgres the same SQLAlchemy `update().returning()`. The counter uses `insert().on_conflict_do_update` per dialect (`sqlalchemy.dialects.postgresql` / `sqlite`).
- [ ] **Step 4:** Replace every direct status assignment and `get_next_order_number` with the new functions. Behaviour is unchanged, so run `pytest -q`: all existing tests, including the 39 bot replay tests, still pass.
- [ ] **Step 5:** Commit: `feat(orders): conditional transition_order and atomic per-shop order numbers`.

### Task 2: Migration 0005 and the slot engine (pure)

**Files:**
- Modify: `alembic/versions/0005_pickup_slots_v2.py` (all of section 1)
- Modify: `app/models/shop.py`, `app/models/order.py`, `app/models/__init__.py`
- Create: `app/models/opening_hours.py`, `app/models/capacity_rule.py`, `app/models/pickup_slot.py`, `app/models/payment_event.py`, `app/models/processed_message.py`, `app/models/order_counter.py`
- Create: `app/slots/__init__.py`, `app/slots/engine.py`
- Modify: `app/core/config.py`, `.env.example` (section 1.8)
- Test: `tests/test_slot_engine.py`, `tests/test_migrations.py` (extend)

**Interfaces:**
- Produces (pure, no DB):
  - `@dataclass(frozen=True) class SlotTime: start: time; end: time`
  - `def generate_slots(windows: list[tuple[time, time]], slot_length: int) -> list[SlotTime]`
  - `def effective_capacity(slot: SlotTime, weekday: int, default: int, rules: list[CapacityRule], override: int | None) -> int`
  - `def earliest_bookable_start(now_ist: datetime, prep_lead: int, slots: list[SlotTime]) -> time | None`
  - `def fill_level(capacity: int, booked: int, few_left: int) -> Literal["available","few_left","full"]`
  - `def nearest_free(target: time, free: list[SlotTime], k: int = 2) -> list[SlotTime]`

- [ ] **Step 1: Write failing tests**
  - `test_generate_slots_15min_drops_partial_tail`: 09:00 to 10:10 gives 4 slots, the last 09:45 to 10:00.
  - `test_generate_slots_lunch_break`: windows 08:00–09:00 and 12:00–12:30 give 4 + 2 slots, none between them.
  - `test_effective_capacity_precedence`: override 0 beats the rules; a weekday rule beats an every-day rule; with no rule, the default.
  - `test_earliest_bookable_rounds_up`: now 12:07, lead 10, gives 12:30 with 15-minute slots (12:17 rounded up to the next boundary is 12:30).
  - `test_fill_level`: (10,10) full; (10,8) few_left with threshold 2; (10,7) available; (0,0) full.
  - `test_nearest_free_tie_prefers_earlier`.
  - `test_slots_edges_close_lead_and_break` (Review Focus 5): now 16:40, shop closes 17:00, lead 10, gives `None`. Now 11:55 with a break until 12:00 gives 12:00.
  - `test_migration_0005_backfills_hours`: after upgrade, each existing shop has 7 rows of 09:00–17:00. A downgrade to 0004 removes the new tables and columns.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement the migration (with downgrade), models and `engine.py`.
- [ ] **Step 4:** Run `pytest -q`, including `test_models_match_migrated_schema.py`. Expect PASS.
- [ ] **Step 5:** Commit: `feat(slots): migration 0005 and pure slot engine`.

### Task 3: Slot availability and `reserve_slot` with row locking

**Files:**
- Create: `app/slots/availability.py`, `app/slots/reserve.py`
- Test: `tests/test_slot_reserve.py`, `tests/test_slot_reserve_postgres.py`

**Interfaces:**
- Consumes: Task 1 `next_order_number`, Task 2 engine.
- Produces:
  - `HOLDING: frozenset[OrderStatus]` (section 2.3)
  - `@dataclass class SlotView: slot: SlotTime; capacity: int; booked: int; fill: str; bookable_for_cart: bool`
  - `async def slots_for_today(db, shop: Shop, cart: dict[uuid.UUID, int] | None, now_ist: datetime) -> list[SlotView]`. It includes past slots marked `past`.
  - `async def shop_has_bookable_slot(db, shop: Shop, now_ist: datetime) -> bool`
  - `class SlotFull(Exception)`
  - `async def reserve_slot(db, *, shop: Shop, slot: SlotTime, day: date, phone: str, cart: dict[uuid.UUID, int], now_utc: datetime) -> Order`. It inserts the order in `awaiting_payment` with prices from `menu_items`, `ready_by`, `pickup_deadline`, `payment_expires_at`, and the legacy `scheduled_*` mirror fields. It flushes but doesn't commit. Raises `SlotFull`.

- [ ] **Step 1: Write failing tests**
  - `test_booked_counts_holding_statuses_only`: expired, rejected and cancelled orders don't count.
  - `test_item_cap_makes_slot_full_for_cart_only`.
  - `test_reserve_creates_order_with_db_prices` (fixes #5): a cart claims 1.00 and the DB says 80.00, so `price_at_order_time` is 80.00.
  - `test_reserve_raises_slot_full_at_capacity`.
  - `test_reserve_last_spot_race_postgres` (Review Focus 1, marked `postgres`): capacity 1, two sessions call `reserve_slot` through `asyncio.gather`, each commits. Exactly one order exists and the other call raised `SlotFull`.
  - `test_different_slots_do_not_block_postgres`: two bookings for different slots both succeed concurrently.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement as in section 2.4. Use `.with_for_update()` on the `pickup_slots` select. Lock item rows in a fixed order (only one lock is taken; item caps are counted under the same slot lock).
- [ ] **Step 4:** Run on SQLite locally, and the Postgres test via `TEST_POSTGRES_URL` as in CI. Expect PASS.
- [ ] **Step 5:** Commit: `feat(slots): availability view and reserve_slot with slot row lock`.

### Task 4: Payment link with expiry, and refund primitives

**Files:**
- Modify: `app/services/payment.py`
- Create: `app/orders/refunds.py`
- Test: `tests/test_refunds.py`

**Interfaces:**
- Produces:
  - `create_razorpay_payment_link(..., expire_by: datetime | None = None)`. It sends `expire_by` as a unix timestamp. First check the current Razorpay minimum and note it in the docstring.
  - `async def find_existing_refund(payment_id: str, order_id: uuid.UUID) -> str | None` (Razorpay `GET /payments/{id}/refunds`; mock returns None).
  - `async def start_refund(db, order_id: uuid.UUID, amount: Decimal, reason: str) -> bool` (conditional claim plus commit; returns whether this call won).
  - `async def execute_refund(db, order_id: uuid.UUID) -> None`.

- [ ] **Step 1: Write failing tests**
  - `test_start_refund_only_once`: two calls give True then False, and the Razorpay mock is called once.
  - `test_execute_refund_failure_marks_failed_then_retry_succeeds`.
  - `test_execute_refund_reuses_existing_razorpay_refund`: `find_existing_refund` returns `rfnd_x`, so no new refund is created and the status is processed.
  - `test_refund_amount_never_exceeds_checkout`: an IntegrityError from the CHECK is surfaced, not swallowed.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement. Refunds use `razorpay_payment_id`. Fall back to resolving through the link only for old orders without one.
- [ ] **Step 4:** Run. Expect PASS.
- [ ] **Step 5:** Commit: `feat(payment): link expiry and idempotent refunds`.

### Task 5: Pay-first webhook

**Files:**
- Modify: `app/api/razorpay_webhook.py`
- Modify: `app/bot/messages.py` (P1, P5, P6)
- Test: `tests/test_razorpay_webhook.py` (extend)

**Interfaces:**
- Consumes: Task 1 `transition_order`, Task 4 `start_refund`/`execute_refund`.

- [ ] **Step 1: Write failing tests** (send signed payloads with an `X-Razorpay-Event-Id` header)
  - `test_paid_moves_awaiting_payment_to_pending_vendor`: stores `razorpay_payment_id` and `paid_at`, and sends P1 once.
  - `test_webhook_duplicate_and_double_event_types` (Review Focus 2): the same event id twice, then `payment.captured` with the same payment id. One transition, one P1, refund_status `none`.
  - `test_late_payment_refunds_once` (Review Focus 3): the order is `payment_expired`, a paid event arrives, and it is delivered twice. The order stays `payment_expired`, `refund_reason=late_payment`, there is one refund call and one P5.
  - `test_second_different_payment_is_refunded`: P6.
  - Keep the existing 6 tests. The old `scheduled_awaiting_payment → scheduled` path stays for old orders.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement section 3.3. Run the refund after the commit, in the request (`execute_refund`), so the student hears quickly. The job retries failures.
- [ ] **Step 4:** Run. Expect PASS.
- [ ] **Step 5:** Commit: `feat(payment): pay-first webhook with event dedup and late-payment refunds`.

### Task 6: Vendor accept and reject for paid orders

**Files:**
- Modify: `app/api/orders.py` (accept, reject, mark-ready, mark-picked-up, mark-abandoned, cancel, reschedule)
- Modify: `app/bot/messages.py` (P2, P3, R1)
- Test: `tests/test_vendor_order_actions.py`

- [ ] **Step 1: Write failing tests**
  - `test_accept_paid_order_confirms_and_sends_p2`.
  - `test_accept_unpaid_v2_order_is_409`.
  - `test_reject_paid_order_refunds_full_once`: reject twice gives 200 then 400, and one refund.
  - `test_concurrent_accept_and_reject_one_wins`: two requests through `asyncio.gather`; one 200, one 400, and the final status matches the winner.
  - `test_mark_ready_sends_r1_with_deadline`.
  - `test_reschedule_respects_capacity_with_lock`.
  - `test_vendor_routes_check_shop_ownership`: staff from another shop gets 403 on every changed route.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement with `transition_order`. Old unpaid `pending_vendor` orders (no `paid_at`, created before the deploy) keep the old accept path (create link → `awaiting_payment`), so in-flight orders finish.
- [ ] **Step 4:** Run `pytest -q`. Expect PASS.
- [ ] **Step 5:** Commit: `feat(orders): vendor actions for pay-first orders with full refund on reject`.

### Task 7: Jobs with advisory locks

**Files:**
- Create: `app/jobs/__init__.py`, `app/jobs/locks.py`, `app/jobs/orders.py`, `app/jobs/cleanup.py`
- Modify: `app/main.py` (scheduler registers the new jobs; `auto_expire_orders` is reduced to the legacy branch)
- Modify: `app/bot/messages.py` (E1, P4, M1, N1)
- Test: `tests/test_jobs.py`, `tests/test_jobs_postgres.py`

**Interfaces:**
- Produces: `async def expire_unpaid(now_utc)`, `vendor_timeout(now_utc)`, `send_reminders(now_utc)`, `mark_no_shows(now_utc)`, `retry_refunds(now_utc)`, `cleanup(now_utc)`. Each returns the number of orders changed, takes `now_utc` for tests, and opens its own session from `AsyncSessionLocal`.
- `async def with_job_lock(db, key: int) -> bool` (Postgres `pg_try_advisory_xact_lock`; always True on SQLite).

- [ ] **Step 1: Write failing tests**
  - `test_expire_unpaid_frees_slot_and_messages_once`: running the job twice gives 1 then 0, one E1, and the slot's booked count drops by 1.
  - `test_vendor_timeout_refunds_full`.
  - `test_reminder_sent_once` (the reminder-spam bug): running 3 times sends one M1, and `reminder_sent_at` is set.
  - `test_no_show_after_deadline_only`: deadline minus 1 min gives no change; plus 1 min gives `abandoned` and N1.
  - `test_retry_refunds_stops_after_5_attempts`.
  - `test_job_lock_skips_second_runner_postgres`: two concurrent `expire_unpaid` runs, one returns 0 without touching rows.
  - `test_message_not_sent_when_commit_fails`: patch commit to raise, and no message is sent.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement section 6.
- [ ] **Step 4:** Run. Expect PASS.
- [ ] **Step 5:** Commit: `feat(jobs): split order jobs, advisory locks, send after commit`.

### Task 8: Bot test campus gets opening hours (no behaviour change)

**Files:**
- Modify: `tests/bot/campus.py` (opening hours, slot length 15, max 3 orders per slot for "Alpha Cafe" so capacity tests are short)
- Test: `tests/bot/*` (unchanged snapshots must still pass)

- [ ] **Step 1:** Add the seed rows.
- [ ] **Step 2:** Run `pytest tests/bot`. Expect 39 passed (the old flow ignores the new tables).
- [ ] **Step 3:** Commit: `test(bot): seed opening hours and slot settings`.

### Task 9: Bot checkout with ASAP / Choose a time / pay

**Files:**
- Create: `app/bot/handlers/pickup.py` (`awaiting_pickup_choice`), `app/bot/handlers/slot_choice.py` (`awaiting_slot_choice`)
- Modify: `app/bot/handlers/checkout.py` ("done" → P0; the exact-phone re-query is removed, fixing #2), `app/bot/dispatcher.py` (step table), `app/bot/messages.py` (P0, S1, S2, S3, P-link, P-fail), `app/bot/slots.py` (keep `parse_time_to_minutes`; add `parse_pickup_time(text) -> time | None`)
- Modify: `app/bot/handlers/shop.py` (scheduled-availability gate replaced by `shop_has_bookable_slot`, fixing #6)
- Delete: `app/bot/handlers/slot.py`, the mode step (`app/bot/handlers/mode.py`); welcome goes straight to areas
- Test: `tests/bot/test_pickup_slots.py`, `tests/bot/test_whatsapp_limits.py`; re-record affected snapshots

**Interfaces:**
- Consumes: Task 3 `slots_for_today`, `reserve_slot`, `SlotFull`; Task 4 link creation; Task 1 `transition_order` (link failure → `cancelled`).
- Produces:
  - `def pickup_choice(shop_name: str, lines: list[str], item_total: Decimal, asap: SlotTime | None) -> Reply`
  - `def slot_list(shop_name: str, views: list[SlotView], page_start: time | None) -> Reply`
  - `def payment_message(order: Order, shop_name: str, fee: Decimal, short_url: str) -> str`

- [ ] **Step 1: Write failing replay tests** (frozen time 12:07 IST; Alpha Cafe open 09:00 to 17:00, 15-minute slots, lead 10, cap 3)
  - `test_done_offers_asap_choose_more`: the exact P0 payload; the ASAP title is `ASAP, ready 12:30`.
  - `test_asap_books_and_sends_payment_link`: the order is `awaiting_payment` with slot 12:30–12:45, `ready_by` 12:30 IST, `pickup_deadline` 13:05, prices from the DB, and the P-link text matches section 4.3.
  - `test_choose_time_lists_8_rows_plus_later`: 9 rows; ids `slot_1230`…`slot_1415`, `slots_after_1415`; descriptions 🟢/🟡; `{full_line}` lists full slots.
  - `test_full_slot_is_not_a_row` (3 orders already in 12:45).
  - `test_tapping_slot_that_just_filled_shows_s2`.
  - `test_typed_time_exact_and_nearest` (fixes #3). Setup: 13:15 is full (3 orders), 13:00 and 13:30 are free.
    - "1:15 pm", "13:15" and "1:15" all mean 1:15 PM, never row 1. Each gets S3: `1:15 PM is not available. The nearest free time is 1:00 PM.` (tie with 1:30 PM goes to the earlier one), with buttons `Book 1:00 PM` / `See all times`.
    - "1:30 pm" is an exact free slot and books straight away.
  - `test_typed_garbage_reprompts_with_list`.
  - `test_no_slots_left_today_message` (fixes #4): at 16:55, the "no pickup times left" text, and the cart is kept.
  - `test_link_failure_cancels_order_and_keeps_cart` (fixes #11): the order is `cancelled` with `payment_link_failed`, the spot is free, the P-fail text is sent, and "done" works again.
  - `test_cart_prices_not_trusted` (fixes #5).
  - `test_every_outgoing_payload_within_whatsapp_limits`: replays all bot tests' outboxes and asserts the section 4.1 limits.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement. Re-record changed snapshots with `BOT_SNAPSHOT_UPDATE=1 pytest tests/bot`, then **read the diff**: only the welcome (mode question gone) and the checkout/slot snapshots may change. Delete the snapshots of removed scheduled-flow tests together with those tests.
- [ ] **Step 4:** Run `pytest -q`. Expect PASS.
- [ ] **Step 5:** Commit: `feat(bot): unified pickup slots at checkout (ASAP or choose a time, pay first)`.

### Task 10: Bot "already paid" messages and status notices end to end

**Files:**
- Test: `tests/bot/test_order_lifecycle.py` (bot, then webhook, then vendor, then jobs, all with the fake sender)

- [ ] **Step 1: Write the replay test** `test_full_lifecycle_messages`: ASAP, pay (webhook) P1, accept P2, reminder M1 at 12:20, ready R1, QR scan, then the existing pickup texts. A second test covers reject → P3, and a third covers no-show → N1.
- [ ] **Step 2:** Run. It should pass if Tasks 5 to 9 are right. Any failure is a bug in those tasks: fix it there.
- [ ] **Step 3:** Commit: `test(bot): pay-first lifecycle replay`.

### Task 11: Remaining bot bug fixes

**Files:**
- Modify: `app/bot/dispatcher.py` (#1: commit an `updated_at` touch on every handled message, including invalid input; #12: unknown or removed step leads to the welcome restart; #13: dedup via `processed_whatsapp_messages`)
- Modify: `app/api/webhook.py` (#13: replace the in-memory set)
- Create: `app/core/phone.py` with `normalize_phone(raw: str) -> str` (digits only, adds `91` for 10-digit numbers). It is used for state lookup, order `phone_number` and cancel (#2, #10).
- Modify: `app/bot/handlers/topping.py` (#7: unrecognised reply re-sends the topping list), `app/bot/catalog.py` (#8: `ORDER BY current_price, variant`), `app/bot/handlers/menu.py` and `variant.py` (#8: more than 3 variants are sent as a list message; #9: label is `name` or `name (variant)`, never "(None)"), `app/bot/handlers/cancel.py` (#10: normalised phone, and the conversation state is reset after a successful cancel)
- Test: `tests/bot/test_bug_fixes.py`, plus re-recorded snapshots

- [ ] **Step 1: Write failing tests**, one per bug:
  - `test_invalid_input_refreshes_staleness_window`
  - `test_unknown_step_restarts_with_welcome`
  - `test_duplicate_message_id_processed_once_across_restart`: clear module state, and the DB row still blocks it
  - `test_state_and_orders_use_normalized_phone`: payloads from `919…` and `+919…` reach the same state and orders
  - `test_unrecognised_topping_reply_reprompts`
  - `test_variants_sorted_by_price_and_list_when_more_than_3`
  - `test_topping_prompt_without_variant_has_no_none`
  - `test_cancel_resets_conversation`
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement. Add a data migration in the same task (`0006_normalize_phones`) only if production rows hold mixed formats. Check first with a read-only count query, run by you.
- [ ] **Step 4:** Run `pytest -q`. Expect PASS.
- [ ] **Step 5:** Commit: `fix(bot): staleness touch, unknown steps, durable dedup, phone normalisation, topping/variant fixes`.

### Task 12: Vendor slot API

**Files:**
- Create: `app/api/shop_slots.py`, `app/schemas/slots.py`
- Modify: `app/main.py` (include router)
- Test: `tests/test_shop_slots_api.py`

**Interfaces:**
- Consumes: Task 3 `slots_for_today`; Task 2 models.
- Produces: the routes in section 5.1.

- [ ] **Step 1: Write failing tests**
  - `test_get_and_put_settings_roundtrip`
  - `test_put_settings_rejects_overlaps_and_bad_lengths`: 422 with a field-level message
  - `test_slots_timeline_counts_paid_and_held_separately`
  - `test_pause_slot_blocks_new_bookings_keeps_existing` (Review Focus 4)
  - `test_prep_list_counts_items_per_slot_paid_only`
  - `test_every_route_uses_staff_shop`: staff A cannot read or change shop B (there is no shop id in the path to tamper with; tokens of other shops get their own data only)
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expect PASS.
- [ ] **Step 5:** Commit: `feat(shop): slot settings, timeline, pause and prep list API`.

### Task 13: Vendor dashboard UI

**Files:**
- Modify: `static/dashboard.html`
- Test: `tests/test_xss_escaping.py` (extend: slot and item names with `<script>` are escaped in the timeline and prep list)

- [ ] **Step 1:** Write the failing escaping test.
- [ ] **Step 2:** Build the timeline, prep list and settings panel against the Task 12 API, using text labels with fill bars and no emoji icons. Switch the prep view from `/orders/scheduled/aggregated` to `/shop/slots/prep-list`.
- [ ] **Step 3:** Check manually in the browser at 375 px and desktop widths with the seeded campus.
- [ ] **Step 4:** Run `pytest -q`. Expect PASS. Commit: `feat(dashboard): slot timeline, prep list and slot settings`.

### Task 14: Admin heatmap and legacy cleanup

**Files:**
- Modify: `app/api/admin.py`, `static/admin.html`
- Modify: `app/main.py` (remove the legacy job branch), `app/api/orders.py` (remove `/orders/scheduled/aggregated` and the second `SLOTS_GRID`), `app/bot/slots.py` (remove `SLOTS_GRID`, `get_open_slots_for_cart`, `is_shop_has_scheduled_availability`, `compute_checkout_slots`, `offered_slots`, `pick_slot` once nothing imports them)
- Test: `tests/test_admin_heatmap.py`

- [ ] **Step 1: Write failing tests**
  - `test_heatmap_utilization_by_weekday_and_slot`: 2 Mondays, cap 10, 5 and 7 paid orders at 12:30 give 0.6.
  - `test_heatmap_requires_admin`
  - `test_heatmap_range_max_31_days`: 422 when over 31 days.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3:** Implement. Remove the legacy code **only after** a production check (run by you) shows no orders left in `scheduled`, `scheduled_awaiting_payment`, or unpaid `pending_vendor`.
- [ ] **Step 4:** Run `pytest -q` and `ruff`. Expect PASS. Commit: `feat(admin): slot utilization heatmap; remove legacy scheduled flow`.

**Deploy notes:**
- **Migration:** 0005 only adds tables and columns (safe to run before the code).
- **Order of merging:** Tasks 1 to 7 can ship before the bot switches (Task 9), because they keep the old flows working. Task 9 is the switch-over.
- **When to deploy Task 9:** outside meal hours. Old in-flight orders are covered by the legacy branches until Task 14.

---

## 8. Open questions (business decisions for you)

1. **Q1 Vendor confirmation.** After a student pays, must the vendor still tap "Accept"? Or should paid orders be accepted automatically when the slot has room, with the vendor only able to reject? Auto-accept means fewer refunds from vendors who are too busy to tap. The plan assumes **the vendor taps Accept within 5 minutes**, per shop.
2. **Q2 How long to hold a slot while the student pays.** The plan uses **5 minutes**, up from 3. Longer means fewer lost orders but more slots held by people who never pay.
3. **Q3 Payment arrives after the hold ran out.** The plan **refunds in full and does not place the order**, because that slot may have gone to someone else. The alternative: place the order anyway if the slot still has room. That's nicer for the student but adds a rare, hard-to-test path.
4. **Q4 No-shows** (not picked up 20 minutes after the slot ends). Options:
   - (a) no refund; the vendor keeps the money (plan default);
   - (b) partial refund;
   - (c) after 3 no-shows in 30 days, the student must pay before the vendor sees the order, or is blocked for a week.

   Which one, and what should the WhatsApp message say?
5. **Q5 Student cancels a paid order.** Today it's a 90% refund before preparation and 50% after. The roadmap says the 10% fee is too high when Razorpay charges about 2%. Keep, or change, for example full refund until the vendor accepts and 90% after?
6. **Q6 Default capacity.** What should a new shop start with: **10 orders per 15-minute slot**? And what default lead time: **10 minutes** for prep?
7. **Q7 Peak hours.** Do you want ready-made peak presets (for example 12:30 to 14:00 at half capacity), or will vendors set them themselves?
8. **Q8 Emoji in the slot list.** CLAUDE.md says "no emoji as icons". The plan uses 🟢 🟡 🔴 as you asked, but always with words ("🟢 Available"). OK to note this as an exception in CLAUDE.md?
9. **Q9 Shop closed for the day or all slots full.** Should the bot offer "notify me if a spot opens"? Not in this plan; it would be a later step.
10. **Q10 Pre-ordering before opening.** If a shop opens at 9:00, can students order at 8:00 for 9:15? The plan says **yes**: today's slots are bookable any time before they start. Should there be an earliest time to start taking orders?
