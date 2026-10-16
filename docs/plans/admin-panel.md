# Admin panel

The super admin's console for running the campus: areas, shops, hours, vendor logins, any shop's
menu, order support, platform switches, analytics and the audit trail. Replaces `static/admin.html`
(same URL) with `static/admin/` modules built on the vendor dashboard's tokens and `ui.js`.

## What exists today (before this branch)

| Piece | Where | Keep / change |
|---|---|---|
| Admin login (password + TOTP or recovery code), lockout, anomaly alert | `app/api/admin.py` `/admin/login` | keep |
| `/admin/verify-pin` (master PIN + TOTP), `/admin/accounts` | `app/api/admin.py` | keep |
| `get_current_super_admin` (JWT `is_admin` + `admin_id`) | `app/api/deps.py` | keep; every new route uses it |
| Shops list / create / `PUT` / toggle / toggle-all | `app/api/admin.py` | rewrite: one query per list, `PATCH`, status, commission |
| Staff list / create / reset password (PIN + TOTP) | `app/api/admin.py` | rewrite: generated passwords, enable/disable |
| `audit_log` (order_id, staff_id, action) | `app/models/audit_log.py` | extend: who / what / old → new |
| `staff.is_active` column | `app/models/staff.py` | exists but nothing checks it (bug) |
| Opening hours + capacity rules | `app/api/shop_settings.py` | reuse `_view` and the validators |
| Menu API (vendor) | `app/api/menu.py` | refactor to a scope so admin uses the same handlers |
| Refunds (`start_refund` / `execute_refund`) | `app/orders/refunds.py` | reuse; `admin_cancelled` already a reason |
| Vendor cancel with refund | `app/orders/vendor_actions.py` | generalise to take the reason |
| No-show counting | `app/orders/no_shows.py` | reuse |
| Old admin page (string HTML + `escHtml`) | `static/admin.html` | replaced |

## Migration `0009_admin_panel` (single head after 0008)

| Table | Change |
|---|---|
| `areas`, `sub_areas` | `display_order INTEGER NOT NULL DEFAULT 0` |
| `shops` | `status VARCHAR(12) NOT NULL DEFAULT 'onboarded'` with `CHECK status IN ('onboarded','demo','hidden')`; backfill `hidden` where `is_active = false` |
| `shops` | `commission_percent NUMERIC(5,2) NULL` with `CHECK commission_percent BETWEEN 0 AND 30` (null = platform default) |
| `audit_log` | `admin_id UUID NULL REFERENCES admin_users ON DELETE SET NULL`, `entity_type VARCHAR(30)`, `entity_id VARCHAR(64)`, `shop_id UUID NULL` (no FK, so a log row outlives anything), `old_value TEXT`, `new_value TEXT` (JSON); indexes on `admin_id`, `(entity_type, created_at)`, `shop_id` |
| `platform_settings` (new) | `key VARCHAR(40) PRIMARY KEY`, `value TEXT NOT NULL`, `updated_at TIMESTAMPTZ`; row `ordering_paused` |

`shops.is_active` stays and is kept equal to `status != 'hidden'`, so every existing filter keeps working.

## Settings (`app/core/config.py` + `.env.example`)

- `DEMO_TEST_PHONES` (comma-separated, digits only compared): phones that also see `demo` shops in the bot.
- `RAZORPAY_ROUTE_ENABLED=false`: stored for Task 7b; nothing reads the linked account id while it is false.
- `PLATFORM_COMMISSION_PERCENT=0`: shown as the default when a shop has no commission.

## Audit rule

`app/admin/audit.py` `record(db, admin, action, entity_type, entity_id, old, new, shop_id=None)` adds one
`audit_log` row in the caller's transaction. Every admin write calls it; `old`/`new` are small dicts of the
fields that changed (JSON). Passwords are never in them: a reset writes `{"password": "reset"}`.

## Endpoints (all under `/admin`, all `Depends(get_current_super_admin)`)

### Areas
| Method | Path | Body / notes |
|---|---|---|
| GET | `/areas` | `[{id, name, is_active, display_order, shop_count, sub_areas: [{id, name, is_active, display_order, shop_count}]}]` |
| POST | `/areas` | `{name}` |
| PATCH | `/areas/{id}` | `{name?, is_active?}` (hide = `is_active:false`) |
| PUT | `/areas/order` | `{ids}` every area once |
| POST | `/areas/{id}/sub-areas` | `{name}` |
| PATCH | `/sub-areas/{id}` | `{name?, is_active?}` |
| PUT | `/areas/{id}/sub-areas/order` | `{ids}` every sub-area of that area once |

Names are unique case-insensitively (areas globally, sub-areas within an area): 409.

### Shops
| Method | Path | Body / notes |
|---|---|---|
| GET | `/shops` | `[{id, name, status, sub_area_id, sub_area_name, area_name, commission_percent, razorpay_account_id, is_accepting_orders, hours_configured, staff_count, orders_30d, revenue_30d, created_at}]` (fixed number of queries) |
| POST | `/shops` | `{name, sub_area_id, status='demo', commission_percent?, razorpay_account_id?}` |
| PATCH | `/shops/{id}` | any of `name, sub_area_id, status, commission_percent, razorpay_account_id, is_accepting_orders` |

`status`: `onboarded` (everyone sees it in the bot), `demo` (only `DEMO_TEST_PHONES`), `hidden` (nobody).
`commission_percent`: 0–30, at most 2 decimals, or null. `razorpay_account_id`: `acc_` + 14 alphanumerics, or null.

### Hours
| Method | Path | Body / notes |
|---|---|---|
| GET | `/shops/{id}/hours` | same shape as the vendor `GET /shop/settings` |
| POST | `/hours/apply` | `{shop_ids: [..] (1–200), days: [0..6], ranges: [{opens_at, closes_at}], breaks: [{starts_at, ends_at}]}` |

Apply: ranges minus breaks gives the day's windows; the listed days of every selected shop are replaced,
other days are left alone; an empty `ranges` closes the listed days. One transaction, shops locked in id
order; any unknown shop id → 404 and nothing changes. One audit row per shop (old → new windows).

### Vendor logins
| Method | Path | Body / notes |
|---|---|---|
| GET | `/staff` | `[{id, username, shop_id, shop_name, is_active, created_at}]` |
| POST | `/staff` | `{username, shop_id}` → `{..., password}` generated, shown once |
| POST | `/staff/{id}/reset-password` | `{master_pin, totp_code}` → `{password}` generated, shown once |
| POST | `/staff/{id}/active` | `{active}` |

Passwords are generated server-side (`secrets`), returned once, never logged or audited.
`is_active=false` blocks `/auth/login` and every staff route on the next request (the token dependency
re-reads the staff row).

### Menus (same handlers as the vendor menu API)
`/admin/shops/{shop_id}/menu/...` mirrors `/menu/...`: `GET ""`, `POST ""`, `PUT /{item_id}`,
`PUT /{item_id}/stock`, `POST /{item_id}/active`, `DELETE /{item_id}`, `POST /bulk/price`, `POST /bulk/stock`,
`GET /check`, `GET /history`, `GET/POST /categories`, `PUT /categories/order`, `PATCH /categories/{id}`.
`app/api/menu.py` builds both routers from one function with a scope (`shop_id`, `staff_id`, `admin`), so
there is one copy of the logic. Admin changes write menu history (staff empty) and an audit row.

### Menu import
| Method | Path | Body / notes |
|---|---|---|
| POST | `/shops/{id}/menu/import/preview?filename=menu.xlsx` | raw file bytes (`application/octet-stream`), ≤ 2 MB |
| POST | `/shops/{id}/menu/import/apply?filename=…&preview_hash=…` | same bytes; 409 if the diff changed since preview |

Columns (header row, any order, case-insensitive): `category`, `name`, `variant` (optional), `price`.
Preview → `{hash, summary: {new, changed, unchanged, errors}, rows: [{row, kind, category, name, variant, price, old_price, message}]}`.
`kind` is `new | changed | unchanged | error`. Apply refuses while there are errors, then creates
categories/items and updates prices in one transaction (menu history + one audit row).
CSV is read as UTF-8 (BOM allowed); `.xlsx` with the stdlib zip/XML reader (no new dependency).

### Orders
| Method | Path | Body / notes |
|---|---|---|
| GET | `/orders?q=&date=YYYY-MM-DD&shop_id=` | `q` digits ≤ 4 → order number (on `date`, IST, default today); ≥ 6 digits → phone (last 10 digits). ≤ 50 rows, phones masked |
| GET | `/orders/{id}` | order, items, masked phone, timeline (audit rows), refunds |
| POST | `/orders/{id}/cancel` | paid → `cancelled` + full refund `admin_cancelled` + message C4; unpaid → `cancelled` |
| POST | `/orders/{id}/refund` | full refund of the order's payment for a `cancelled` or `abandoned` order without one; idempotent |

Both go through `transition_order` / `start_refund`. A second refund click finds the existing claim and
returns it without calling Razorpay again.

### Platform
| Method | Path | Body / notes |
|---|---|---|
| GET | `/overview` | today's orders and revenue, shops by status, hours not set, refunds needing a person, paused flag, flagged items |
| GET/PUT | `/platform/ordering` | `{paused}`; the bot and booking refuse new orders while paused |
| GET | `/analytics?from=&to=&shop_id=` (≤ 92 days) | `{days: [{date, shop_id, shop_name, orders, revenue}], totals}` |
| GET | `/slots/heatmap?from=&to=&shop_id=` (≤ 31 days) | `{cells: [{weekday, hour, orders}]}` paid orders by pickup hour |
| GET | `/no-shows?days=30&min=1` | `[{phone_masked, no_shows, last_no_show_at}]` |
| GET | `/audit?entity_type=&admin=&shop_id=&from=&to=&q=&limit=&offset=` | newest first |
| GET | `/exports/orders.csv?from=&to=&shop_id=` | one row per order |
| GET | `/exports/revenue.csv?from=&to=` | one row per shop per day |

CSV cells starting with `=`, `+`, `-`, `@`, tab or CR get a leading `'`.

### Data quality
`GET /menu-check` → `[{shop_id, shop_name, problems: [...]}]` using the vendor menu check.

## Screens (`static/admin.html` + `static/admin/*.js`)

Sidebar (desktop ≥ 1024) / bottom sheet menu (phone): Overview · Shops · Areas · Vendors · Menus ·
Orders · Analytics · Audit · Settings. Same tokens and `h()` helper as the dashboard; no `innerHTML`.

- **Overview:** figure row (orders today, revenue today, shops onboarded, hours not set), then "Needs you" list
  (failed refunds, shops without hours, flagged items), paused banner.
- **Shops:** table with search, status filter, sort; checkbox column for bulk "Apply hours"; row → side sheet
  (edit fields, hours view). "Hours not set" badge.
- **Areas:** areas with their sub-areas, rename inline, up/down reorder, hide.
- **Vendors:** table, create (password shown once in a sheet with Copy), reset, disable.
- **Menus:** shop picker → items table (price edit, active, stock), check results, Import (preview diff table → Apply).
- **Orders:** search box (order # + date, or phone) → result list → detail sheet with timeline, Cancel, Refund.
- **Analytics:** date range, per-day table + bar strip, heatmap grid (value printed in each cell), no-show table, CSV buttons.
- **Audit:** filters + table (who, what, old → new).
- **Settings:** pause/resume ordering, data quality list, theme, sign out.

## Legacy (Task 14 of pickup-slots-v2)

Only what tests show nothing uses: `GET /orders/scheduled/aggregated` and `POST /shop/toggle-accepting-orders`
(no caller in `static/`, `app/` or `tests/`). The old-order branches (`scheduled`, `scheduled_awaiting_payment`,
90/50 cancel rule) stay: Task 14 gates their removal on a production query that no unfinished old orders
remain, which only the founder can run.

## Tests

`tests/test_admin_*.py` per section (auth required on every route, audit row per write), plus
`tests/test_admin_refund_postgres.py` (double refund click → one refund row, one Razorpay call) and
`tests/test_admin_hours_postgres.py` (bulk apply is all-or-nothing on real Postgres).
