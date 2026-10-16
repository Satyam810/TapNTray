# Vendor dashboard API (Stream B1, backend only)

Builds the backend for the vendor dashboard: slots, menu, shop settings and reports.
No UI changes here; `static/dashboard.html` moves to these routes in a later task (pickup-slots-v2 Task 13).

Every route uses `get_current_staff` and works on `staff.shop_id` only. A row of another shop
(item, category, order) answers 404, the same as a row that doesn't exist, so a vendor can't
probe other shops' ids. No route takes a shop id.

## 1. Slot API (pickup-slots-v2 Task 12, section 5.2) — `app/api/shop_slots.py`

| Method and path | Returns |
|---|---|
| `GET /shop/slots` | Today's (IST) full timeline, past slots too: `[{starts_at, ends_at, limit, booked, accepted_paid, accepted_unpaid, requests, fill, over_limit_by, stopped}]`. `booked` = orders holding a spot (`HOLDING`). |
| `PUT /shop/slots/{HHMM}/limit` | `{"max_orders": int \| null}`: 0 stops online orders for that slot, null goes back to the shop rules. 404 if not one of today's slots. |
| `GET /shop/slots/prep-list` | `[{starts_at, ends_at, orders: [{id, order_number, status}], items: [{name, variant, qty}]}]`, paid orders only (`confirmed`, `preparing`, `ready`). |
| `GET /shop/slots/requests` | Requests (`pending_vendor`) oldest first: `{id, order_number, slot_start, expires_in_seconds, items, item_total, slot_booked, slot_limit, over_limit_if_accepted}`. `expires_in_seconds` is never negative. |
| `POST /orders/{id}/accept`, `POST /orders/{id}/reject` | Existing. Both already go through `transition_order` (`accept_request` / `decline_request`). |

Deviation from 5.2: requests get their own route instead of extending `GET /orders/pending`,
so the order list's response shape doesn't change under the current dashboard.

## 2. Menu API — `app/api/menu.py` (extended) and `app/menu/`

| Method and path | Notes |
|---|---|
| `GET /menu/categories` | All categories with item counts, in display order. |
| `POST /menu/categories` | `{name}`; name trimmed and non-empty. Same name (any case) → 409 (the DB already has a unique index). Goes to the end of the order. |
| `PATCH /menu/categories/{id}` | `{name?, is_active?}`: rename, hide/show. |
| `PUT /menu/categories/order` | `{ids: [...]}`: must list every category of the shop exactly once (422), another shop's id is 404; sets `display_order` 0..n. |
| `GET /menu` | Existing, now also returns `category_id`, `display_name`, `variant`, `in_stock`, `back_at`, `stock_label`. |
| `POST /menu` | Existing, extended: `display_name` (≤24), `variant`, `category_id`. Returns the item plus `warnings`. |
| `PUT /menu/{id}` | Existing, extended the same way; `category_id` moves the item. Each changed field is written to the history. |
| `PUT /menu/{id}/stock` | `{mode: "1h" \| "tomorrow" \| "until" \| "manual" \| "in_stock", until?}`. Send again to change the time. |
| `POST /menu/{id}/active` | `{active: bool}`. |
| `DELETE /menu/{id}` | Existing: deleted only if it was never ordered, else made inactive. Now checks `order_items` up front instead of relying on the foreign-key error. |
| `POST /menu/bulk/price` | `{item_ids, amount}` or `{item_ids, percent}`. Rounded to the paisa. All-or-nothing: if any new price would be ≤ 0 → 422, nothing changes. |
| `POST /menu/bulk/stock` | `{item_ids, mode, until?}`, same modes. |
| `GET /menu/check` | Problems: `zero_price`, `duplicate` (same name + variant), `price_mismatch` (same name + variant, different prices), `long_name` (shown name > 24 chars). Active items only. |
| `GET /menu/history?limit=` | Newest first: `{at, staff, item, category, field, old, new}`. |

Validation: price > 0 (2 decimals), names trimmed and non-empty, `display_name` ≤ 24.
A duplicate item name (same name + variant, any case) is returned in `warnings` and does not block.
Bulk routes take ids of the staff's own shop only; one foreign id → 404 for the whole call.

**Out of stock.** The vendor chooses when the item comes back. Columns `menu_items.out_of_stock_until
TIMESTAMPTZ` and `out_of_stock_manual BOOL`. Modes: `1h` (now + 1 hour), `tomorrow` (the shop's first
opening time on a later day; 06:00 IST if it has no hours), `until` (a time in the future; a time
without a zone is IST), `manual` (off until the vendor turns it on), `in_stock`. An item can be ordered
when it is active, not manual, and `until` is empty or has passed, so it comes back by itself at that
moment with no job (`app/menu/stock.py`: `available` in SQL, `is_available` for a loaded row). Bot list
queries, the cart re-price, `book_order` and the public search all use it, so a change shows in the bot
on the next message. Responses carry `back_at` and a label: "Back at 3:00 PM", "Back tomorrow",
"Back on Sat 17 Oct", "Off until you turn on".

**Prices of existing orders.** Orders keep `order_items.price_at_order_time`; menu edits never touch
order rows. Tested.

**History.** Table `menu_change_log` (shop, item or category, staff, field, old, new, at). Written in
the same transaction as the change.

## 3. Shop settings API — `app/api/shop_settings.py`

| Method and path | Notes |
|---|---|
| `GET /shop/settings` | `{hours_configured, slot_length_minutes, prep_lead_minutes, pickup_instructions, opening_hours: [{weekday, opens_at, closes_at}], capacity_rules: [...]}` |
| `PUT /shop/settings` | Same shape; hours and rules replaced as a whole. 422 on overlapping ranges in one day, `closes_at <= opens_at`, a slot length outside {10,15,20,30}, prep outside 0–120, instructions over 60 chars. |

Several ranges per weekday are breaks (09:00–14:00 and 15:00–20:00 = a 14:00–15:00 break). The slot
engine already builds slots per range (`generate_slots`); tests check the timeline and booking skip
a break. A shop with no opening hours at all is closed for online orders (no slots), and
`hours_configured: false` says so in the settings and the admin shop list; a weekday without ranges
is closed that day.

New column `shops.pickup_instructions VARCHAR(60)`. When set, the "Paid ✓" message gets one more
line, `Pickup: {instructions}` (no extra message; docs/bot-copy.md).

## 4. Reports API — `app/api/shop_reports.py`

`GET /shop/reports` → `{today: {orders, revenue, refunded, net}, week: {...}, best_sellers: [{name, variant, qty, revenue}]}`.

- Paid order = it has `paid_at`, or (old flow) its status is `confirmed / preparing / ready / picked_up / abandoned`.
- Revenue = item totals (`price_at_order_time × qty`), not the student's checkout amount (that includes the gateway fee).
- Refunded = item totals of paid orders with a refund row that is `pending` or `processed` (refunds are always full).
- Day and week are IST; the week starts Monday 00:00. An order counts on its `paid_at` (else `created_at`).
- Best sellers: this week, top 10 by quantity, net of refunded orders.

## 5. Migration `0006_vendor_dashboard`

- `menu_items.out_of_stock_until TIMESTAMPTZ NULL`, `menu_items.out_of_stock_manual BOOL NOT NULL DEFAULT false`
- `shops.pickup_instructions VARCHAR(60) NULL`
- `menu_change_log` + index `ix_menu_change_log_shop_created (shop_id, created_at)`

Adds only; downgrade drops them.

## 6. Tests

- `tests/test_shop_slots_api.py`: timeline counts, limit override and stop, prep list paid only, requests with seconds left, breaks skipped by timeline and booking.
- `tests/test_vendor_requests_postgres.py`: accept vs auto-expire at the same moment, exactly one wins.
- `tests/test_vendor_menu.py`: categories (create, duplicate 409, rename, reorder, hide), item create/edit validation, display_name ≤ 24, duplicate warning, move category, out of stock in every mode (incl. back at the exact time), inactive toggle, delete vs deactivate, bulk price (amount, percent, ≤0 rejected), bulk stock, menu check, history rows, bot reflects changes, old order keeps its price.
- `tests/test_shop_settings.py`: round trip, validation, break in slot engine.
- `tests/test_shop_reports.py`: paid only, refunds subtracted, today vs week, best sellers.
- `tests/test_vendor_ownership.py`: every new route → 401 without a token, and 404 for another shop's ids.
- `tests/test_vendor_dashboard_migration_postgres.py`: 0006 up and down on Postgres.
- Existing migration tests updated for 0006.
