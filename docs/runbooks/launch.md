# Runbook: launch

A checklist you can follow alone, top to bottom. Tick each box. Don't skip ahead: every
section assumes the one before it is done. Allow about 2 hours, outside meal times.

Business model at launch: the student pays all costs and the platform takes no profit while
shops are on trial. Total = items / (1 − `PAYMENT_GATEWAY_FEE_RATE`) + nothing else
(`PLATFORM_FEE_FLAT=0`), shown as "incl. ₹X fee". The shop gets the full item total. Every
shop's commission is 0 (migration 0012). A refund always returns the full amount, fee included.
That means the platform pays the gateway fee on refunded orders (Razorpay keeps it).

## 0. Before the day

- [ ] The launch PR is merged into `develop`, then `develop` into `main` the usual way, and CI is
      green on the commit you will deploy (including the Postgres `migrations` job).
- [ ] Submit the five WhatsApp templates in `docs/whatsapp-templates.md` to Meta (Utility
      category). Approval can take from minutes to a day. The bot works without them; only
      messages sent more than 24 hours after a student's last message need them.
- [ ] Laptop: the repo on the deploy commit, `venv` set up, and a connection to Neon that works
      (see "Where to run it" in `db-migration-production.md`).

## 1. Render: always-on web service

The scheduler (payment expiry every 15 s, reminders, refund retries) and both webhooks run
inside the web process. **A free instance sleeps after 15 minutes idle and loses all of that.**

- [ ] Instance type: a paid, always-on instance (Starter or above). One instance is enough.
      More than one is safe (jobs take a Postgres advisory lock) but not needed.
- [ ] Health check path: `/health`.
- [ ] Start command: leave the Dockerfile's (`alembic upgrade head && uvicorn ...`).
- [ ] Environment variables. With `ENV=production` the app **refuses to start** if any of the
      starred ones is missing, still a placeholder, or (for Razorpay) doesn't match `PAYMENTS_LIVE`.

| Variable | Value |
|---|---|
| `ENV` * | `production` |
| `DATABASE_URL` * | Neon production, **pooled** connection string (Postgres, never SQLite) |
| `DB_SSL` | `true` |
| `PRODUCTION_DB_HOST_MARKER` | leave **empty** on Render |
| `JWT_SECRET` * | 48+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `RAZORPAY_KEY_ID` * | test first: `rzp_test_...`; later the live-mode key id |
| `RAZORPAY_KEY_SECRET` * | matching secret |
| `RAZORPAY_WEBHOOK_SECRET` * | the secret you type in Razorpay's webhook form (section 4) |
| `PAYMENTS_LIVE` | `false` with test keys; `true` only with live keys |
| `PAYMENT_GATEWAY_FEE_RATE` | `0.0236` (2% + 18% GST); match your Razorpay plan |
| `PLATFORM_FEE_FLAT` | `0` during the trial (starting value only: after 0013, prices are set in Admin → Earnings → Pricing) |
| `PLATFORM_COMMISSION_PERCENT` | `0` (starting value only, as above) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `ADMIN_ALERT_EMAIL` | optional: admin alerts by email as well as WhatsApp (docs/earning-plans.md) |
| `RAZORPAY_ROUTE_ENABLED` | `false` (turn on only after linked accounts are set up, section 7) |
| `WHATSAPP_PHONE_NUMBER_ID` * | Meta app → WhatsApp → API setup |
| `WHATSAPP_BUSINESS_ACCOUNT_ID` | same page |
| `WHATSAPP_ACCESS_TOKEN` * | a **permanent** System User token, not the 24-hour test token |
| `WHATSAPP_APP_SECRET` * | Meta app → Settings → Basic → App secret |
| `WHATSAPP_WEBHOOK_VERIFY_TOKEN` * | any long random string; you type it into Meta (section 4) |
| `WHATSAPP_TEMPLATE_*`, `WHATSAPP_TEMPLATE_LANGUAGE` | only if Meta approved different names (see `docs/whatsapp-templates.md`) |
| `ADMIN_ALERT_PHONE` | your number, `+91...`, for admin alerts |
| `SENTRY_DSN` | optional; Sentry project DSN (section 8) |
| `SENTRY_TRACES_SAMPLE_RATE` | `0` |
| `JOB_FAILURE_ALERT_MINUTES` | `60` |
| `SITE_URL` | the public URL, e.g. `https://tapntray.onrender.com` |
| `WHATSAPP_PUBLIC_NUMBER` | the bot's number, digits with country code |
| `LEGAL_DRAFT` | `false` once the legal pages are reviewed |
| `LEGAL_ENTITY_NAME`, `LEGAL_ADDRESS`, `SUPPORT_EMAIL`, `GRIEVANCE_OFFICER_NAME`, `GRIEVANCE_OFFICER_EMAIL` | real details (shown on the legal pages) |
| `DEMO_TEST_PHONES` | your test numbers, comma-separated |

Everything else has a sensible default (`.env.example` lists them all).

**Don't deploy yet.** The database comes first.

## 2. Neon: backup, then migrate production

Follow `docs/runbooks/db-migration-production.md`, section B, with these values for this
release. The newest migration is **`0012_launch_ready`**.

- [ ] **B1 backup branch**: Neon console → production branch → Create branch
      `pre-launch-YYYYMMDD` from current data. This is the rollback.
- [ ] Check where production is now. Neon SQL Editor:
      ```sql
      SELECT version_num FROM alembic_version;
      ```
  - `a3b1c9d8e7f2` (the old chain): do **B2** (stamp `0001_baseline`) and **B3** (upgrade) exactly as written.
  - `0001_baseline` … `0011_vendor_leads`: skip B2 and go straight to B3's `upgrade head`.
  - `0012_launch_ready`: nothing to do.
- [ ] After the upgrade, from the production PowerShell window:
      ```powershell
      venv\Scripts\alembic current      # 0012_launch_ready (head)
      venv\Scripts\alembic check        # No new upgrade operations detected.
      ```
- [ ] 0012 also sets **every shop's commission to 0**. Check it in the SQL Editor:
      ```sql
      SELECT count(*) FROM shops WHERE commission_percent IS DISTINCT FROM 0;   -- 0
      SELECT count(*) FROM whatsapp_contacts;                                  -- 0 (fills as students write)
      ```

## 3. Task 14 check: old-flow orders

The old "scheduled" checkout is still in the code until Task 14 removes it. Before that code is
removed, no order may still be using it. Run this in the SQL Editor (now, and again right before
merging Task 14):

```sql
SELECT status, count(*) AS orders, min(created_at) AS oldest
FROM orders
WHERE status IN ('scheduled', 'scheduled_awaiting_payment')
   OR (pickup_slot_id IS NULL
       AND status NOT IN ('rejected', 'vendor_expired', 'payment_expired',
                          'picked_up', 'abandoned', 'cancelled'))
GROUP BY status
ORDER BY status;
```

- [ ] **No rows** = safe to remove the legacy code later.
- [ ] Rows = finish or cancel those orders first (admin → Orders), refunding any that were paid.
      Don't launch the Task 14 removal until this query is empty.

## 4. Webhooks, test mode first

Deploy now: Render → Manual deploy → the commit from section 0. The container runs
`alembic upgrade head` (nothing to do, already at head) and starts.

- [ ] Render's deploy log shows `Application startup complete`. If it shows
      `Refusing to start with ENV=production: ...`, fix the setting it names and redeploy.
- [ ] `https://<your-app>/ready` returns `{"status":"ready", ...}`.

**Razorpay (test mode, `rzp_test_` keys, `PAYMENTS_LIVE=false`):**
- [ ] Dashboard (Test mode) → Settings → Webhooks → Add:
  - URL: `https://<your-app>/webhook/razorpay`
  - Secret: the value of `RAZORPAY_WEBHOOK_SECRET`
  - Active events: `payment_link.paid`, `payment.captured`
- [ ] Settings → Payment Links: partial payments off.

**Meta WhatsApp:**
- [ ] Meta app → WhatsApp → Configuration → Webhook → Edit:
  - Callback URL: `https://<your-app>/webhook/whatsapp`
  - Verify token: the value of `WHATSAPP_WEBHOOK_VERIFY_TOKEN` → Verify and save
- [ ] Webhook fields: subscribe to `messages`.

**Test order in test mode** (with a number in `DEMO_TEST_PHONES` and a `demo` shop):
- [ ] Message the bot "hi", order, pay with Razorpay's test UPI/card, see "Paid ✓".
- [ ] Vendor dashboard: the order appears live; mark it ready; the student gets the QR link;
      mark it picked up.
- [ ] Cancel a paid test order from the vendor dashboard: the refund of the **full amount
      including the fee** shows in Razorpay (Test mode → Refunds).

**Switch to live:**
- [ ] Razorpay Live mode → create the same webhook (URL, secret, events) in Live mode.
- [ ] Render: `RAZORPAY_KEY_ID`/`RAZORPAY_KEY_SECRET` to the live-mode pair **and**
      `PAYMENTS_LIVE=true` in the same save. The app won't start with only one of them changed.
- [ ] One real ₹1–₹20 order from your own phone, then cancel it and see the refund arrive.

## 5. Shops, hours and vendor logins

All in the admin panel (`https://<your-app>/admin.html`, password + authenticator code).

- [ ] **Hours**: Shops → select every shop with the same hours → Set hours → ranges, breaks and
      weekdays → Apply. Repeat for each group. Overview's "Hours not set" must reach 0 for
      every shop that should take orders.
- [ ] **Trial dates**: open each shop → Trial ends on → the agreed date. Overview lists trials
      ending within 7 days, so you have a week to agree the commission.
- [ ] **Vendor logins**: Vendors → Add login for each shop. Give each vendor their username and
      password in person, and have them log in at `https://<your-app>/dashboard.html` while
      you watch.
- [ ] **Onboard**: open each ready shop → Status **Onboarded** → Save. Shops left on `demo` are
      seen only by `DEMO_TEST_PHONES`; `hidden` by nobody.
- [ ] Overview → "Needs attention" is empty, or each remaining item is understood.

## 6. Smoke test

From the laptop (read-only, needs no secrets):

```powershell
venv\Scripts\python scripts\smoke_test.py https://<your-app>
```

- [ ] `10/10 passed`. Any FAIL names the page or check; fix it before telling students.
- [ ] One real order end to end on a real shop (order → accept → pay → ready → pick up).

## 7. Razorpay Route (later, not on launch day)

Keep `RAZORPAY_ROUTE_ENABLED=false` until all of this is done:
- [ ] Razorpay confirms the account is eligible for Route.
- [ ] Each shop has a linked account (Razorpay → Route → Accounts), and its `acc_...` id is in
      admin → Shops → Razorpay linked account id.
- [ ] Test mode first: one order with Route on. Razorpay shows a transfer of exactly the item
      total minus commission, and a cancelled order's refund reverses the transfer.
- [ ] Then `RAZORPAY_ROUTE_ENABLED=true`. Overview lists any onboarded shop without a linked
      account; its payments stay with the platform until you pay it by hand.
- Razorpay charges a fee per Route transfer. With commission 0 and `PLATFORM_FEE_FLAT=0`, nothing
  covers it, so the platform pays it. Set `PLATFORM_FEE_FLAT` to cover it before turning Route on.

## 8. Monitoring

- [ ] **Uptime (free)**: UptimeRobot (or Better Stack's free tier) → New monitor:
  1. HTTP(s), URL `https://<your-app>/health`, every 5 minutes, alert by email (and the app's push
     notification).
  2. Keyword monitor, URL `https://<your-app>/ready`, keyword `"ready"` must exist, every
     5 minutes. This catches a database outage or a deploy whose migration didn't run.
- [ ] **Sentry (optional, free tier)**: create a Python project, copy its DSN to `SENTRY_DSN` on
      Render, redeploy. Phone numbers, tokens and Razorpay ids are scrubbed before sending
      (`app/core/monitoring.py`). Trigger nothing on purpose; the first real error will show up.
- [ ] **Job failures**: a background job that fails sends one WhatsApp alert to
      `ADMIN_ALERT_PHONE` per job per `JOB_FAILURE_ALERT_MINUTES`. WhatsApp only delivers free text
      if that phone messaged the bot in the last 24 hours, so message the bot "hi" from it each
      morning, or rely on Sentry and the Render logs.

## Rollback

Pick the smallest step that fixes it.

1. **The new deploy misbehaves, data is fine.** Render → Events → previous deploy → Rollback.
   0012 only adds columns and a table, so the previous code runs on the new schema.
   (Commissions stay at 0; set them again in admin if you need the old values.)
2. **You need the schema back too.** Production PowerShell window (`ENV=production`, production
   URL): `venv\Scripts\alembic downgrade 0011_vendor_leads`, then roll back on Render. This drops
   `trial_ends_on`, the split columns and `whatsapp_contacts`; commissions are not restored.
3. **Data is wrong.** Last resort; loses writes since the backup. Neon → production branch →
   Restore from `pre-launch-YYYYMMDD`, then redeploy the previous commit.
4. **Payments are the problem.** Admin → Settings → Pause ordering (stops new orders on every shop
   at once) while you fix it. Paid orders and refunds keep working.

After any rollback: run the smoke test again and check Overview → Needs attention for refunds.
