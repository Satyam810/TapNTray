# Tap N Tray: notes for Claude

Tap N Tray is campus food pre-ordering over WhatsApp. Students order and pay through a Razorpay payment link, the vendor accepts and prepares the order, and the student picks it up by showing a QR code. The roadmap is in ROADMAP.md, so check which phase we're in.

## Stack
- FastAPI, async SQLAlchemy 2.0, asyncpg and Postgres (Neon). SQLite is used for local runs and tests.
- Alembic is the **only** way to change the schema. No raw ALTER TABLE in app code.
- Meta WhatsApp Cloud API: `app/services/whatsapp.py`. The webhook endpoint is `app/api/webhook.py`; the bot itself is in `app/bot/` (dispatcher, one handler module per step, all outgoing texts in `messages.py`). Replay tests with message snapshots are in `tests/bot/`.
- Razorpay Payment Links and Route: `app/services/payment.py`.
- The vendor dashboard (`static/dashboard.html`) gets live updates over SSE (`app/core/events.py`).
- The super admin page (`static/admin.html`) uses JWT plus TOTP.
- The static pages are vanilla HTML/CSS/JS in `static/`.

## Layout
- `app/api/`: routers (the Razorpay webhook is `app/api/razorpay_webhook.py`)
- `app/bot/`: the WhatsApp bot (see Stack)
- `app/models/`: ORM models
- `app/services/`: external integrations
- `app/core/`: config, db, security, rate limiting
- `scripts/seed_from_excel.py`: seeds campus data from `data/*.xlsx`
- `tests/`: the pytest suite. All new checks go here, never into scratch scripts.

## Rules
- Never read, print or commit `.env`. Add new settings to `app/core/config.py` and `.env.example`.
- Order status changes must go through one transition function that does a conditional update, so concurrent requests can't overwrite each other.
- Money paths (payment, refund, webhooks) must be idempotent and covered by tests.
- Every vendor route checks that the staff member owns that shop.
- Escape user-controlled data in any HTML that is rendered.
- Use `logging`, not `print`, and mask phone numbers in logs.
- Don't create one-off debug scripts in the repo root or `scratch/`. Write a test instead.
- Keep UI copy plain and honest: no fake badges, no "enterprise-grade", no emoji as icons.
- Bot copy lives in app/bot/messages.py and follows docs/bot-copy.md: ≤3 short lines, ₹ via format_inr, no filler, one message per step. Every extra message sent outside the 24h window costs money.
  - Approved exceptions, WhatsApp bot only, always next to words: the slot list's 🟢 / 🟡 / 🔴 ("🟢 Available", "🟡 Only 2 left", "🔴 Full") and the checkout buttons "⚡ ASAP" / "⏰ Choose a time". Nowhere else.

## Commands
- Run: `uvicorn app.main:app --reload`
- Test: `pytest -q`
- Lint: `ruff check app tests`
- Migrate: `alembic revision --autogenerate -m "..."` then `alembic upgrade head`

## Working rules
- Before every push: run `scripts/prepush_check.sh` (PowerShell: `scripts/prepush_check.ps1`). Fix whatever it blocks.
- After every push: `gh run watch <id> --exit-status --compact`. On failure, only `gh run view <id> --log-failed | tail -80`, then fix and repeat until green.
- Rigor by risk: money, concurrency and slots get the full test suite plus the Postgres tests (`tests/*_postgres.py`); UI and copy changes get the normal tests.
- Locate code with grep/rg and read only the line ranges you need.
- Feature branches go through a PR into `develop`. Never push or merge to `main`. Never use Copilot PRs.
