<div align="center">

<img src="docs/readme/logo.svg" width="84" alt="Tap N Tray logo">

# Tap N Tray

### Skip the line, not the meal.

Campus food pre-ordering on **WhatsApp**. Students pick a shop, a pickup time and pay by UPI.<br>
The kitchen gets the paid order instantly and cooks for that slot. No app, no queue, no delivery.

[![CI](https://github.com/Satyam810/TapNTray/actions/workflows/ci.yml/badge.svg)](https://github.com/Satyam810/TapNTray/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Neon-4169E1?logo=postgresql&logoColor=white)
![WhatsApp](https://img.shields.io/badge/WhatsApp-Cloud%20API-25D366?logo=whatsapp&logoColor=white)
![Razorpay](https://img.shields.io/badge/Razorpay-Payment%20Links-0C2451?logo=razorpay&logoColor=white)
![Tests](https://img.shields.io/badge/tests-1%2C138%20passing-16A34A)

**[Live site → tapntray.onrender.com](https://tapntray.onrender.com)**

<br>

<img src="docs/readme/demo.gif" width="100%" alt="Tap N Tray demo: a student orders on WhatsApp, pays by UPI, the kitchen dashboard receives the paid order live, marks it ready, and the student gets a pickup message">

<sub>A full order in 18 seconds: WhatsApp → payment → kitchen dashboard (live) → ready → pickup. · <a href="docs/readme/tapntray-demo.mp4">MP4 version</a></sub>

</div>

---

## Contents

- [Why this exists](#why-this-exists)
- [What it does](#what-it-does)
- [Product tour](#product-tour)
- [Architecture](#architecture)
- [Engineering highlights](#engineering-highlights)
- [Quality and testing](#quality-and-testing)
- [Tech stack](#tech-stack)
- [How I built it](#how-i-built-it)
- [Run it locally](#run-it-locally)
- [Project structure](#project-structure)
- [Roadmap](#roadmap)

---

## Why this exists

At LPU, lunch is a 12:00–2:00 PM rush. Thousands of students hit the same counters between classes. They stand in line to order, stand again to pay, then wait while the food is made. Shops lose sales when the line looks too long.

Delivery apps don't fit a campus: the food is a five-minute walk away. What's missing is **timing**. Tap N Tray lets a student order from class, choose when they'll walk over, and pay first. The shop then cooks to the clock instead of to the queue.

| | Before | With Tap N Tray |
|---|---|---|
| **Student** | Queue to order, queue to pay, wait | Order on WhatsApp, walk up at the chosen time, show a QR |
| **Shop** | Cash, shouting, forgotten orders | Every order arrives **paid**, sorted by ready-by time |
| **Campus** | One crowd at 1 PM | Orders spread across 15-minute pickup slots |

---

## What it does

<table>
<tr>
<td width="33%" valign="top">

### 🎓 Students
- Order entirely in **WhatsApp**: browse by area → shop → category, search with typo tolerance, or reorder in one tap
- Choose **⚡ ASAP** or a pickup slot. Busy slots show 🟢 / 🟡 / 🔴
- Pay with **UPI, card or net banking** through a Razorpay link. The fee is shown before paying
- Get a **ready message with a QR receipt**, then walk up and collect

</td>
<td width="33%" valign="top">

### 🍳 Shops
- A **live kitchen dashboard** for phone or laptop. New orders arrive over SSE, with sound
- Kanban **New → Preparing → Ready**, sorted by ready-by time, with countdowns and late warnings
- One-tap controls: online on/off, auto-accept, orders per slot, kitchen busy +5/+10 min
- Menu editor, opening hours, **QR scan at pickup**, reports
- Light and warm dark mode

</td>
<td width="33%" valign="top">

### 🛠️ Admin
- Overview with KPIs, a 7-day chart, live orders and grouped **"needs attention"** items
- Shops, areas, vendor logins, menus with CSV/Excel import, bulk hours
- Orders, refunds, audit log, analytics
- **Earning plans** per shop: trial, commission or subscription, with a profit/loss report and a calculator
- **JWT + TOTP 2FA**, recovery codes, rate-limited login

</td>
</tr>
</table>

> Real campus data: **57 outlets** and **3,559 menu items** across LPU, cleaned and deduplicated through migrations.

---

## Product tour

### The website

<img src="docs/readme/site.jpg" alt="Tap N Tray website on desktop and mobile">

A fast, honest landing site: no fake badges or numbers, the shop list comes from the database, and every animation respects `prefers-reduced-motion`. **Lighthouse (mobile): Performance 97–100, Accessibility 100.** Verified at seven widths from 360 to 1920 px with no horizontal scroll.

### One order, two screens, same clock

<img src="docs/readme/live-flow.jpg" alt="How it works: the student's WhatsApp and the kitchen screen update together as the order moves from paid to cooking to ready">

### Dashboards: vendor and admin, light and dark

<img src="docs/readme/dashboards.gif" alt="Vendor orders board in light and dark mode, admin overview and admin shops with bulk actions">

The dark theme is warm and layered, not pure black: surfaces are #0E0D0C → #1A1917 with an inset top highlight instead of shadows. A contrast test in CI checks **23 text/button pairs for WCAG AA in both themes**.

### On the phone

<img src="docs/readme/mobile.jpg" alt="Mobile screens: landing page, shop login, vendor orders in light and dark">

---

## Architecture

<img src="docs/readme/architecture.svg" alt="Architecture: students, shops and admins connect through WhatsApp Cloud API, Razorpay and the browser to one FastAPI service on Render, backed by PostgreSQL on Neon">

It's a single FastAPI service, kept small on purpose. It handles both webhooks, the bot, the REST API for the dashboards, Server-Sent Events, eight background jobs and the public website. PostgreSQL is the only state store: chat state, slots, orders, payments, refunds and the audit trail all live there.

### Order lifecycle

Every status change goes through **one function** that runs a conditional `UPDATE ... WHERE status IN (expected)`. Two requests racing for the same order can't both win.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pending_vendor: slot full or auto-accept paused
    [*] --> awaiting_payment: auto-accepted
    pending_vendor --> awaiting_payment: shop accepts
    pending_vendor --> rejected: shop rejects
    pending_vendor --> vendor_expired: no answer in 2 min
    awaiting_payment --> confirmed: Razorpay webhook (HMAC ✓)
    awaiting_payment --> payment_expired: not paid in 2 min
    confirmed --> preparing: Start
    preparing --> ready: Ready
    confirmed --> ready
    ready --> picked_up: QR scanned
    ready --> abandoned: not collected
    confirmed --> cancelled: student cancels in time (full refund)
    picked_up --> [*]
```

### Payment and pickup, step by step

```mermaid
sequenceDiagram
    autonumber
    actor S as Student (WhatsApp)
    participant M as Meta Cloud API
    participant A as FastAPI
    participant DB as PostgreSQL
    participant R as Razorpay
    participant K as Kitchen dashboard

    S->>M: "2× Masala Dosa · ASAP"
    M->>A: POST /webhook/whatsapp (X-Hub-Signature-256)
    A->>DB: claim message id (dedup) · book slot · create order
    A->>R: create payment link (fee grossed up in paise)
    A-->>S: "Order #12 accepted · Pay ₹122.91 within 2 min"
    S->>R: pays by UPI
    R->>A: POST /webhook/razorpay (HMAC, event id dedup)
    A->>DB: awaiting_payment → confirmed (conditional UPDATE + audit row)
    A-->>K: SSE: new paid order (sound + glow)
    A-->>S: "Paid ✓ confirmed for 1:05 PM"
    K->>A: Start → Ready
    A-->>S: "Ready at South City Cafe · show QR"
    K->>A: scan QR → picked_up
```

---

## Engineering highlights

The parts I'm most proud of. These are the problems that separate a working demo from something that takes real money.

<details open>
<summary><b>💸 Money paths are idempotent</b></summary>

- The Razorpay webhook verifies the **HMAC-SHA256** signature and dedupes on the event id. A repeated delivery does nothing.
- A payment that arrives **after the 2-minute window**, or twice, is **refunded automatically** and never creates a ghost order.
- Refunds are recorded in their own table, and a background job retries any refund that failed to start.
- All amounts are **integers in paise**. The pricing engine is a pure function: the gateway gross-up rounds *up* to the paisa so the shop never pays the gateway, and the fee cap rounds *down* so it's never exceeded.
</details>

<details>
<summary><b>🔒 Concurrency-safe by design</b></summary>

- One `transition_order()` for every status change: a conditional `UPDATE ... RETURNING` plus an audit row. If another request moved the order first, it returns `None` and the caller sends no message.
- Eight APScheduler jobs (expiry, reminders, no-shows, refund retries, billing, cleanup) each take a **Postgres advisory lock**. Two app instances never run the same job.
- Order numbers come from a locked counter row, and a race test runs **on real Postgres in CI**.
</details>

<details>
<summary><b>💬 A WhatsApp bot that respects cost</b></summary>

- Every incoming message id is **claimed in the database** before handling, so Meta's retries and restarts don't cause double replies.
- A dispatcher routes by conversation step, with one handler module per step. All copy lives in one file under strict rules: at most 3 short lines, one message per step.
- **24-hour service window tracking.** Inside the window replies are free-form text, which is free. Outside it they fall back to approved **utility templates**. If the lookup itself fails, the bot sends text, because Meta refuses that for free while a template would be billed.
</details>

<details>
<summary><b>⏱️ Slot engine</b></summary>

- Pure functions, with no database and no clock. They work in IST wall-clock time.
- Slots are built from opening hours (with breaks), a per-slot limit, peak-hour rules and per-slot overrides.
- **Auto-accept** when a slot has room. Otherwise the order goes to the shop as a request with a 2-minute answer window, and the student is never charged unless the order is accepted.
</details>

<details>
<summary><b>🛡️ Security</b></summary>

- WhatsApp `X-Hub-Signature-256` and Razorpay HMAC are checked on every webhook.
- Admin access uses **JWT + TOTP 2FA**, single-use bcrypt-hashed recovery codes and a database-backed login rate limiter that reads the real client IP behind Render's proxy.
- Every vendor route checks that the staff member owns that shop.
- Strict security headers and CSP. User data is escaped in every rendered receipt.
- A **boot guard**: production refuses to start with placeholder secrets, mismatched test/live keys or SQLite. A dev process refuses to connect to the production database.
- Sentry events are scrubbed of phone numbers, tokens and payment ids. Phone numbers are masked in logs.
</details>

<details>
<summary><b>🧾 Earning plans</b></summary>

Each shop is on **trial**, **commission** or **subscription**. Every part of the fee has its own switch: a student fee with gateway gross-up, a flat fee, a fee cap, vendor commission and an overall cut. A per-shop profit/loss report puts WhatsApp message costs and refund losses next to income, so pricing decisions are based on real numbers.
</details>

---

## Quality and testing

| | |
|---|---|
| **1,138 tests** | pytest + pytest-asyncio on SQLite: bot replay tests with message snapshots, money paths, slots, auth, every UI route |
| **32 Postgres-only tests** | Run in CI against **PostgreSQL 16**: the order-number race, advisory locks and data migrations |
| **Migration safety** | CI enforces a single Alembic head. It runs `upgrade head` on an empty DB, then `alembic check` (models = schema), a full downgrade/upgrade round trip, and a **rehearsal of the production upgrade path** with production-shaped data |
| **13 migrations** | Schema changes only go through Alembic, never through raw `ALTER` in app code |
| **Accessibility** | A contrast test for both dashboard themes, plus a horizontal-scroll check across 190 page views (every page × 5 widths × 2 themes) |
| **Gates** | `ruff`, a pre-push script that blocks secrets and sensitive strings, a green CI before every merge, and a smoke test after every deploy |

---

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| API | **FastAPI**, Python 3.12, Uvicorn | Async I/O for webhooks and SSE in one process |
| Data | **PostgreSQL** on Neon, **SQLAlchemy 2.0 async** + asyncpg, **Alembic** | One source of truth. Advisory locks, `pg_trgm` search, conditional updates |
| Messaging | **Meta WhatsApp Cloud API** | Interactive lists and buttons; templates outside 24 h |
| Payments | **Razorpay** Payment Links (+ Route for shop payouts) | UPI first, with split settlement to shop bank accounts |
| Realtime | **Server-Sent Events** | One-way live updates without a WebSocket stack |
| Jobs | **APScheduler** + Postgres advisory locks | Timeouts, reminders, refund retries, billing |
| Frontend | Vanilla **HTML/CSS/JS**, **Jinja2** for the site | Fast and dependency-free. Self-hosted, subset Manrope font |
| Auth | JWT, **TOTP** (pyotp), bcrypt | 2FA for admins, scoped logins for shop staff |
| Ops | **Docker** on Render, GitHub Actions, Sentry | Migrations run before boot; a smoke test runs after deploy |

---

## How I built it

I treated this like a product, not a class project.

1. **Problem first.** I mapped the real LPU lunch rush and wrote a scope doc (`v1-scope`), then specs for pickup slots, payments, the WhatsApp flow and earning plans before writing code.
2. **Design before code.** Every screen was prototyped on a design canvas first. I explored and rejected many hero, palette and layout directions, approved one, and froze it in a `DESIGN-SPEC.md` (tokens, copy and motion rules) that the implementation follows.
3. **Small, reviewed PRs.** Feature branches → `develop` → a release PR → `main`. Every UI PR ships screenshots at 360 → 1920 px in both themes, and I review them before merging. CI must be green, and production is deployed by hand and smoke-tested.
4. **AI-assisted, human-directed.** I used Claude for design exploration, specs and reviews, and Claude Code for implementation, under a strict `CLAUDE.md`: money paths must be idempotent and tested, all status changes go through one transition function, no secrets are ever read, and nothing reaches `main` without my approval.
5. **Audit, then harden.** A full code audit early on found payment and concurrency bugs: missing auth on cancel, unverified webhooks, a late-payment money trap, race conditions. Fixing those came before any polish.

---

## Run it locally

```bash
git clone https://github.com/Satyam810/TapNTray.git && cd TapNTray
python -m venv venv && source venv/bin/activate      # Windows: .\venv\Scripts\activate
pip install -r requirements-dev.txt

cp .env.example .env            # then set DATABASE_URL to your Postgres (local or Neon)
alembic upgrade head            # the only way the schema changes
uvicorn app.main:app --reload   # http://127.0.0.1:8000
```

```bash
pytest -q                                   # full suite on SQLite
TEST_POSTGRES_URL=postgresql://... pytest -q tests/*_postgres.py
ruff check app tests
```

Seeding the campus data is a manual, one-time step (`python -m scripts.seed_from_excel`). Vendor logins are written to a gitignored file and never printed.

---

## Project structure

```text
app/
├── api/          REST routers · WhatsApp + Razorpay webhooks · SSE
├── bot/          WhatsApp bot: dispatcher, one handler per step, all copy in messages.py
├── orders/       transitions (one conditional UPDATE), payment events, refunds, links
├── slots/        pure slot engine (IST), availability, booking
├── billing/      pricing engine in paise, plans, subscriptions, P&L report
├── jobs/         APScheduler jobs + Postgres advisory locks
├── services/     WhatsApp Cloud API, Razorpay, 24-hour window
├── core/         config + boot guards, security, rate limiting, events, monitoring
├── models/       SQLAlchemy 2.0 models
└── site/         public website (Jinja2)
static/           vendor dashboard, admin panel, site assets
alembic/          13 migrations, CI-verified against PostgreSQL
tests/            1,138 tests + Postgres-only suite
docs/             specs, runbooks, design prototypes, WhatsApp templates
```

---

## Roadmap

- [x] WhatsApp ordering, slots, payments, refunds, QR pickup
- [x] Vendor dashboard and admin panel (v6, light + dark)
- [x] Public website v5 · earning plans · monitoring · CI on Postgres
- [ ] End-to-end pilot with real shops at LPU
- [ ] Shorter WhatsApp flow (fewer messages, lower cost) and a vendor-side cancel with refund
- [ ] Razorpay Route live for direct shop payouts
- [ ] WhatsApp Flows / web menu for faster browsing of large menus

---

<div align="center">

Built by **Satyam Kumar** · [@Satyam810](https://github.com/Satyam810)

<sub>Tap N Tray is pre-order and pickup only. It is not a delivery service.</sub>

</div>
