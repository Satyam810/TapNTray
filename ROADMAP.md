# Tap N Tray: Finish-and-Launch Roadmap

Written 15 Oct 2026 after a full read of the codebase (backend, frontend, legal pages).
Work top to bottom. Don't start a phase until the one before it is done.

---

## Where the project stands

**What's good:**

- The idea is solid: no app to download, ordering over WhatsApp, and real campus data (57 outlets, 3,559 items).
- The basic structure is right: FastAPI, async SQLAlchemy, Razorpay, server-sent events (SSE) and an admin panel with 2FA.

**What's wrong:**

1. **It isn't safe to take real money yet.** There are payment bugs where a student pays but no order gets made, and refund bugs where the student is told a refund went through when it didn't.
2. **Several code paths crash.** Some imports are missing, so a few endpoints have never actually run.
3. **There are no real tests.** The 75 scripts in `scratch/` are one-off checks, not a test suite.
4. **The UI looks like a template.** It has glassmorphism, emoji icons, fake trust badges and "Enterprise Suite" copy, and the vendor screen doesn't work on a phone at a busy counter.
5. **The legal pages won't pass Razorpay KYC.** There's no legal entity or address, and the refund rules contradict each other.
6. **The repo is messy.** It has 8 `.db` files, an Excel file and scratch scripts in the root, and the README overclaims.

---

## Phase 0: Clean up (½ day)

Goal: a repo you'd be comfortable showing an investor or a developer you're hiring.

- [ ] Commit everything as it is now (`git add -A && git commit -m "snapshot before cleanup"`).
- [ ] Check that `.env` was **never** committed: `git log --all -- .env`. If it shows anything, rotate **every** key: JWT, Razorpay, WhatsApp token.
- [ ] Remove the `*.db` files and `Project2_merged_data.xlsx` from git, add them to `.gitignore`, and move the Excel file to `data/` (ignored).
- [ ] Delete `scratch/`. Turn any check worth keeping into a test in Phase 2.
- [ ] Rewrite the README in plain language: what it is, how to run it, how to deploy it. Drop "enterprise-grade" and "100% pass rate".

**Claude Code prompt:**
> Read CLAUDE.md. Clean up the repo: untrack all *.db files and the xlsx (move xlsx to data/), update .gitignore, add a .dockerignore (exclude .env, venv, *.db, scratch, data), and delete the scratch/ folder. Then rewrite README.md to be short and honest: what the product does, local setup, env vars, deploy steps. Show me the diff before committing.

---

## Phase 1: Security and money bugs (2–4 days) 🔴 must do before real users

These issues come from the code review, ordered by risk.

| # | Problem | Where |
|---|---------|-------|
| 1 | Missing imports: `logger`, `datetime`, `timedelta` and `timezone` in orders.py, and `text` in main.py. Accept-failure, refund-failure and the aggregated endpoint all crash, and the schema sync silently does nothing. | `app/api/orders.py`, `app/main.py:243` |
| 2 | `/orders/{id}/cancel` and `/reschedule` have **no auth**. Anyone with an order id (it's in the receipt URL) can cancel and refund. | `orders.py:985+` |
| 3 | The WhatsApp webhook doesn't verify `X-Hub-Signature-256`, so anyone can fake messages from any number. | `webhook.py:563` |
| 4 | Default secrets: the app boots in production with `supersecretkeychangeitlater`. | `core/config.py` |
| 5 | **Student pays after expiry → the money is taken and no order exists.** The webhook ignores it and payment links have no `expire_by`. | `webhook.py:1539`, `main.py:72` |
| 6 | Cancel/refund logic tries to refund unpaid orders, tells the student "refund initiated" when it failed, and leaves live payment links active. | `orders.py:911-974` |
| 7 | Race conditions: there's no row lock on status changes, so vendor-accept and auto-expire can overwrite each other, and duplicate webhooks double-confirm. | accept, expiry job, Razorpay webhook |
| 8 | Scheduled reminders resend every 30 seconds because the commit is skipped. | `main.py:164-188` |
| 9 | Razorpay Route split is never passed, so all money lands in your account instead of the vendor's. | `orders.py:176`, `webhook.py:1411` |
| 10 | A Razorpay failure in production returns a **fake** `rzp.io/i/mock_` link. | `services/payment.py` |
| 11 | Stored XSS: menu item and shop names go into the receipt HTML unescaped. | `orders.py:573,736` |
| 12 | Order numbers can collide (`max()+1` with no lock or unique index). | `webhook.py:283` |
| 13 | The rate limiter sees every user as the same Render proxy IP, so 5 bad logins lock out **everyone**. | `rate_limiter.py`, Dockerfile |
| 14 | Admin `/verify-pin` treats a missing TOTP as valid, and the login error reveals whether the password was right. | `admin.py:125,180` |
| 15 | `echo=True` logs every SQL statement including phone numbers, SSL is forced on, and `print()` writes phone numbers to logs. | `core/database.py`, services |

**Claude Code prompts:** run them one at a time, in a new session each, and review every diff.

> **1.** Read CLAUDE.md. Fix all missing imports in app/api/orders.py (logger, datetime, timedelta, timezone) and app/main.py (sqlalchemy text). Then run `python -c "import app.main"` and ruff/pyflakes over app/ to find any other undefined names, and fix them.

> **2.** Add authentication to POST /orders/{id}/cancel and /orders/{id}/reschedule: staff must own the order's shop (reuse verify_order_ownership). Validate reschedule slots against SLOTS_GRID and capacity. Add verification of Meta's X-Hub-Signature-256 on POST /webhook/whatsapp using a new WHATSAPP_APP_SECRET setting. Add a startup check that refuses to boot when ENV=production and any secret is still a default or placeholder.

> **3.** Use superpowers:brainstorming, then plan before coding. Redesign the order state machine for correctness: (a) a single `transition(order_id, from_statuses, to_status)` function using a conditional UPDATE ... WHERE status IN (...) RETURNING; (b) use it in accept, reject, expiry job, webhooks, cancel; (c) Razorpay paid event for an order not awaiting payment → auto-refund + audit log; (d) pass expire_by on payment links; (e) idempotent webhook handling keyed on Razorpay payment id; (f) refund only orders that were actually paid, cancel live links otherwise, never tell the student a refund succeeded if it failed (add refund_pending status + retry); (g) fix reminder commit bug; (h) pass razorpay_account_id for Route; (i) mock payment links only when ENV=development. Write tests first for each case.

> **4.** Escape all user-controlled values in the HTML receipt (move it to a Jinja2 template with autoescape). Fix the rate limiter to use the real client IP behind Render's proxy (uvicorn --proxy-headers) and to key on username too. Make TOTP mandatory on /admin/verify-pin and use one generic login error. Run bcrypt in asyncio.to_thread. Set echo from ENV, make DB SSL configurable, replace print() with logging and mask phone numbers. Delete the dev-mark-paid route.

> **5.** Replace max()+1 order numbering with a per-shop-per-day counter using UPDATE ... RETURNING, plus a unique index. Add an Alembic migration. Remove the raw ALTER TABLE "schema sync" block from main.py; Alembic is the only source of schema changes.

---

## Phase 2: Tests and deploy safety (2 days)

- [ ] Add `tests/` with pytest and pytest-asyncio on SQLite. Use a fake Razorpay and a fake WhatsApp sender.
- [ ] Must-have tests:
  - the happy path order flow
  - vendor timeout
  - payment after expiry leads to a refund
  - a duplicate webhook
  - cancel/refund for each status
  - auth on every vendor route
  - one shop can't see another shop's orders
- [ ] Add a GitHub Actions workflow that runs ruff and pytest on every push.
- [ ] Pin dependency versions in `requirements.txt`.
- [ ] Dockerfile:
  - Run as a non-root user.
  - **Don't seed on every boot.** Run migrations as a release step and seed manually once.
  - Fix `EXPOSE`/`PORT`.

**Claude Code prompt:**
> Use superpowers:test-driven-development. Create a pytest suite in tests/ (pytest-asyncio, SQLite in-memory, fakes for Razorpay and WhatsApp). Cover: full order happy path, vendor accept timeout, payment arriving after expiry gets refunded, duplicate Razorpay webhook, cancel+refund for every status, auth required on every /orders /menu /shop route, shop A cannot access shop B's orders. Add .github/workflows/ci.yml running ruff + pytest. Pin requirements versions. Fix the Dockerfile (non-root, no seeding on boot, consistent port).

---

## Phase 3: Product changes that matter more than polish (1 week)

These are the changes that decide whether students actually use it.

1. **Browsing 3,559 items in WhatsApp lists is painful.** Students can't scroll a menu in a chat. Pick one:
   - **WhatsApp Flows** (native forms inside WhatsApp). This keeps the "no download" promise.
   - A **lightweight mobile web menu** opened from a WhatsApp link: search, add to cart, pay. WhatsApp then handles confirmations, "your order is ready" and the QR code.

   Both are faster than typing numbers. Keep the text chat as a fallback.
2. **Simplify the payment flow.** Right now it's: order → wait for the vendor (2 min) → pay (3 min). That's two places for the student to drop off. Consider **pay first, then auto-refund in full if the vendor rejects or times out**. It's one step for the student, and vendors only ever see paid orders.
3. **Reorder.** "Same as last time?" should be one tap. Most campus orders repeat.
4. **Live ETA and queue position** ("3 orders ahead of you, ~8 min"). This is the core value of skipping the queue.
5. **Fees.** Show the fee clearly before payment. The 10% cancellation "gateway fee" is too high when Razorpay charges about 2%. Make it fair or students will complain.

**Claude Code prompt (for #1, plan first):**
> Use superpowers:brainstorming. I want to replace number-typing menu browsing in WhatsApp with either WhatsApp Flows or a mobile web menu opened from a WhatsApp link (search, categories, cart, pay), while WhatsApp keeps doing notifications and the pickup QR. Compare both for our stack, then write a plan in docs/plans/.

---

## Phase 4: Make it look real, not AI-generated (3–5 days)

**Vendor dashboard.** This matters most, because it's used at a busy counter on a phone or tablet.

- Three columns (New / Preparing / Ready) in landscape, one big queue on a phone.
- Order number at 32px or more, items at 18–20px, buttons 56px or taller.
- Move revenue to an Analytics tab. Cooks need the queue, not the money.
- Add a **"Start shift" button** that unlocks sound. The alert should repeat until the order is accepted, show a 2-minute countdown, and keep the screen on with Wake Lock.
- Reject and Void need a confirmation with a reason.

**Landing page:**

- Remove the fake badges ("PCI-DSS", "256-bit SSL", "Campus Verified", "<2 min", "30s").
- Replace all emoji with one icon set, self-hosted and with pinned versions. Right now `lucide@latest` is loaded from a CDN.
- Use one brand: WhatsApp-style green plus neutrals, and one font. Drop the blobs, glass, glow and gradient text.
- Show the **real product**: a real chat screenshot or recording, a QR code that opens the WhatsApp chat, real outlets with real prices, and a "For vendors" section with a sign-up form.
- Write plain copy: "Order from any campus canteen on WhatsApp. Skip the line."

**Admin:** clean up the header, make "Emergency Pause All" require typing a confirmation, and fix the 2FA input on mobile.

**Code:** there are 86 inline styles in dashboard.html and 162 in admin.html. Move them into CSS classes.

**Claude Code prompts:**
> Use frontend-design. Redesign static/dashboard.html for a busy food counter on a phone/tablet: [paste the vendor dashboard bullets above]. Keep all existing API calls and SSE working. Self-host the chime sound. Remove inline styles in favour of classes in index.css.

> Use frontend-design. Redesign static/index.html: remove fake trust badges and emoji, one brand color system (WhatsApp green + neutrals), one font, no glassmorphism/blobs/gradient text. Add: real WhatsApp chat preview, QR to open chat, outlets with real prices from /api/v1/featured-dishes, a For Vendors section with a lead form. Plain, confident copy. Mobile first.

---

## Phase 5: Business and legal before taking money (in parallel with phases 1–4)

- [ ] **Legal entity.** Razorpay needs one for KYC: a sole proprietorship with Udyam + GST, or an LLP or Pvt Ltd. Ask a CA, because this decides what Razorpay will approve.
- [ ] **Legal pages.** Each page needs:
  - the entity name, a real address and a phone number
  - a support email on your domain, not Gmail
  - a grievance officer
  - governing law
  - **one** refund policy that agrees with the Terms
  - a privacy policy that names Meta and your hosting provider, states a retention period and explains how to delete data (DPDP Act 2023)

  Have a lawyer review the final text.
- [ ] **Razorpay Route.** Each vendor needs a linked account with KYC. Onboarding vendors one by one is your real bottleneck, so start early.
- [ ] **WhatsApp Business.** Get a verified business, an approved display name and approved message templates for "order ready", "payment link" and "reminder".
- [ ] **University permission.** Get written approval from the campus admin or food committee before launching on campus.

## Phase 6: Pilot, then sell

1. **Pilot small.** Start with 3–5 busy outlets in one area (for example BH1 or UniMall), not all 57. Run it for 2–3 weeks in person and watch the counters at lunch.
2. **Measure:**
   - orders per day
   - the share of orders that get completed (ordered → paid → picked up)
   - vendor accept time
   - repeat students per week
   - time saved compared with the queue
3. **Revenue model options:**
   - **Student convenience fee:** ₹2–5 per order. Simple, but students are price-sensitive.
   - **Vendor commission:** 3–8%. This is what vendors are used to from Swiggy and Zomato.
   - **Vendor SaaS:** a monthly plan for the dashboard, analytics and pre-orders.

   Most campus products start with a small student fee plus free vendor onboarding, and add vendor pricing once vendors depend on it.
4. **Sell to other campuses.** Once one campus works, the pitch to the next is a case study ("X orders per day, Y minutes saved, Z vendors"). The seed script already supports any campus's Excel data, which is a real advantage.

---

## How to work with Claude Code each day

1. Open the folder in Claude Code. It reads `CLAUDE.md` automatically.
2. **Use one task per session.** Paste one prompt from above, and run `/clear` between tasks.
3. **Use plan mode for anything big** (Shift+Tab). Read the plan and fix it before Claude writes code.
4. **Create a git branch per phase**: `git checkout -b phase-1-security`. Commit after each prompt that works.
5. **Ask for tests with every fix**, and run `pytest` yourself before merging.
6. **Review every diff.** If you don't understand a change, ask "explain this diff simply".
7. When a phase is done, ask Claude Code for a review: `/code-review` or "review all changes on this branch for bugs".
