# Runbook: move a database onto the new migration chain

This moves an existing database (dev branch, then production) from the old Alembic chain
(`alembic_version = a3b1c9d8e7f2`) to the new one:

| Revision | What it does |
|---|---|
| `0001_baseline` | Creates today's production schema on an **empty** database. Existing databases never run it; they are stamped to it. |
| `0002_reconcile` | Pre-flight check, then: drops `food_courts`, the unused `order_status` enum type and `orders.is_advance_scheduled`; makes `reminder_sent` and `refund_eligible_after_prep` NOT NULL; adds CHECK constraints; switches 4 foreign keys from ON DELETE CASCADE to RESTRICT; adds `staff.is_active`; adds unique and lookup indexes. |
| `0003_deactivate_zero_price` | Deactivates active menu items priced at 0 and records them in `zero_price_deactivations` (about 191 on the dev branch). |
| `0004_menu_cleanup` | Adds `menu_items.display_name` and applies the approved safe menu cleanup, keyed by row id: deactivates the redundant copy of 3 duplicated categories and same-category duplicates, changes ALL CAPS names to normal case, fills short display names. Its pre-flight aborts if any expected row differs; every change is logged in `menu_cleanup_log` for an exact downgrade. |

All four run in one transaction with `lock_timeout = 5s`. The tables are small (largest: 3,559 menu items), so locks last milliseconds.

## Where to run it

**Primary: your laptop on the mobile hotspot.** Port 5432 is blocked on the usual network but open on the hotspot.

1. Switch to the hotspot, then confirm the port is reachable:
   ```powershell
   Test-NetConnection <dev-host> -Port 5432
   ```
   `TcpTestSucceeded` must be `True`. For production, test the production host the same way.
2. Run everything from the repo root, on the `phase-1-db` commit, with `venv\Scripts\alembic`.
3. Set the connection for the current PowerShell window only. Variables set this way override `.env` and disappear when the window closes:
   ```powershell
   $env:DATABASE_URL = '<non-pooled URL>'
   $env:ENV = 'development'                 # 'production' only for section B
   ```
   Close the window when you're done, so a production URL never lingers.

**Alternative: GitHub Actions.** Hosted runners can reach port 5432. This would need a manual (`workflow_dispatch`) workflow that runs the same `alembic` commands, with the connection string stored as a repository secret. That workflow doesn't exist yet; add it only if the hotspot isn't available.

**SQL-only fallback:** the Neon SQL Editor (browser, HTTPS) works on any network. Use it for the version checks and verification queries below, and for the stamp in B2 if needed.

General rules:
- Use the **non-pooled** connection string (host without `-pooler`) for migrations.
- Look up both endpoint IDs in the Neon console (Branches → each branch's compute endpoint, `ep-...`). They are referred to here as `<dev-endpoint-id>` and `<production-endpoint-id>`; `<dev-host>` / `<production-host>` are the full non-pooled host names. Don't write them into the repo.
- Keep `PRODUCTION_DB_HOST_MARKER=<production-endpoint-id>` in your laptop's `.env`. Anything run with `ENV` other than `production` then refuses to touch production.
- CI must be green on the commit you use. The `migrations` job proves the chain on empty Postgres 16 and rehearses stamp, upgrade and downgrade.

## A. Rehearsal on a Neon child branch of dev

1. Neon console → the dev branch → **Create child branch** named `migration-rehearsal`. Copy its non-pooled connection string.
2. Laptop on the hotspot, `phase-1-db` checked out:
   ```powershell
   $env:DATABASE_URL = '<rehearsal non-pooled URL>'
   $env:ENV = 'development'
   ```
3. Confirm the starting point. It must print `a3b1c9d8e7f2`:
   ```powershell
   venv\Scripts\alembic current
   ```
4. Stamp. This only rewrites the `alembic_version` row; no DDL runs:
   ```powershell
   venv\Scripts\alembic stamp --purge 0001_baseline
   ```
5. Upgrade. Watch for the pre-flight check and the `0003: deactivated N active menu items` log lines:
   ```powershell
   venv\Scripts\alembic upgrade head
   ```
   If the pre-flight check fails, nothing changed. Read the listed problems, fix the data or the migration, and start again from step 1 on a fresh child branch.
6. Prove the result matches the models. Both must succeed, and `alembic current` must print `0004_menu_cleanup (head)`:
   ```powershell
   venv\Scripts\alembic check
   venv\Scripts\alembic current
   ```
7. Spot checks (Neon SQL Editor on the rehearsal branch):
   ```sql
   SELECT count(*) FROM zero_price_deactivations;                         -- about 191
   SELECT count(*) FROM menu_items WHERE is_active AND current_price = 0; -- 0
   SELECT conname FROM pg_constraint WHERE conname LIKE 'ck_%' ORDER BY 1; -- 9 rows
   ```
8. Rehearse the rollback, then go forward again:
   ```powershell
   venv\Scripts\alembic downgrade 0003_deactivate_zero_price   # undoes the menu cleanup exactly
   venv\Scripts\alembic downgrade 0002_reconcile   # re-activates exactly the recorded items
   venv\Scripts\alembic downgrade 0001_baseline    # back to today's schema
   venv\Scripts\alembic upgrade head
   venv\Scripts\alembic check
   ```
9. With the same window, start the app against the rehearsal branch and smoke-test: dashboard login, menu, place and accept an order.
   ```powershell
   venv\Scripts\uvicorn app.main:app --port 8000
   ```
10. Close the PowerShell window and delete the `migration-rehearsal` branch.

## B. Production

### B0. Preconditions
- The rehearsal (A) passed, on the same commit you are about to deploy.
- **Render environment variables are set for the new code.** This deploy also ships the `phase-1-security` changes, and with `ENV=production` the app refuses to start without:
  - `WHATSAPP_APP_SECRET`
  - `JWT_SECRET` of 32 or more characters
  - real Razorpay and WhatsApp secrets
  - `PRODUCTION_DB_HOST_MARKER` left **empty** on Render
- Render health check path is `/health`, so a failed deploy leaves the previous instance serving.
- The laptop is on the hotspot, and `Test-NetConnection` to the production host on port 5432 succeeds.
- Pick a quiet time. Expected migration time is a few seconds.

### B1. Backup branch (instant)
Neon console → production branch → **Create branch** `pre-migration-YYYYMMDD` from **current data (head)**. This is the last-resort rollback.

### B2. Stamp production (laptop)
Open a **new** PowerShell window used only for production. `ENV=production` is required: with any other `ENV`, the `PRODUCTION_DB_HOST_MARKER` in `.env` blocks the production URL.
```powershell
$env:DATABASE_URL = '<production non-pooled URL>'
$env:ENV = 'production'
venv\Scripts\alembic current                        # must print a3b1c9d8e7f2, otherwise stop
venv\Scripts\alembic stamp --purge 0001_baseline
```
Fallback if the laptop can't connect: in the Neon SQL Editor on production, run the equivalent of `stamp --purge`:
```sql
BEGIN;
SELECT version_num FROM alembic_version;   -- must be a3b1c9d8e7f2, otherwise ROLLBACK and stop
DELETE FROM alembic_version;
INSERT INTO alembic_version (version_num) VALUES ('0001_baseline');
COMMIT;
```

From here until B4 finishes, **do not restart the old Render service**. Its start command runs the old `alembic upgrade head`, which does not know the new revisions.

### B3. Upgrade production (laptop, same window)
```powershell
venv\Scripts\alembic upgrade head
venv\Scripts\alembic current      # 0004_menu_cleanup (head)
venv\Scripts\alembic check        # No new upgrade operations detected.
```
- Keep the output. The `0003: deactivated ...` lines list every item that was hidden, and `0004: applied N menu changes` summarises the cleanup.
- **Never pass `-x skip_menu_cleanup=1` on production.** If 0004's pre-flight fails, production's menu changed after the dev branch was copied. Nothing was changed; regenerate the 0004 change set from a fresh dev branch and start again.
- If the pre-flight check fails, the transaction rolls back and nothing changes. Go to **Rollback R1**.
- The old code keeps serving during this window. The new schema is compatible with it: it only adds constraints and defaults, drops things the old code doesn't use, and hides zero-price items.

### B4. Deploy the new code
Deploy the same commit on Render. The container runs `alembic upgrade head && uvicorn ...`. Because the database is already at head, the upgrade does nothing and uvicorn starts.

Then close the production PowerShell window.

### B5. Verify
1. Neon SQL Editor (production):
   ```sql
   SELECT version_num FROM alembic_version;                               -- 0004_menu_cleanup
   SELECT count(*) FROM zero_price_deactivations;                         -- matches the B3 output
   SELECT count(*) FROM menu_items WHERE is_active AND current_price = 0; -- 0
   SELECT count(*) FROM pg_tables WHERE tablename = 'food_courts';        -- 0
   ```
2. `GET /health` returns 200. Then do a real order end to end with a test number: order, accept, pay (test mode if available), mark ready, pick up.
3. Keep the backup branch for at least a week, then delete it.

## Rollback

**R1. The pre-flight check or migration failed (B3).** Nothing in the schema changed. Put the old version back so the old service can restart safely. `alembic stamp` can't do this, because the old revision no longer exists in the code, so use the Neon SQL Editor:
```sql
UPDATE alembic_version SET version_num = 'a3b1c9d8e7f2' WHERE version_num = '0001_baseline';
```
Don't deploy. Fix the cause, then repeat A and B.

**R2. The migration succeeded but the new app misbehaves.** Restore the old schema, then the old code.
1. Laptop on the hotspot, production window (`ENV=production`, production URL):
   ```powershell
   venv\Scripts\alembic downgrade 0001_baseline
   ```
   This first undoes the 0004 menu cleanup exactly (it refuses if a vendor edited a cleaned value since; `-x force_menu_cleanup_downgrade=1` keeps those edits), then re-activates exactly the items 0003 deactivated, restores the CASCADE foreign keys, `food_courts`, the enum type and `is_advance_scheduled`, and drops the new constraints and indexes. Rows are kept.
2. Neon SQL Editor:
   ```sql
   UPDATE alembic_version SET version_num = 'a3b1c9d8e7f2' WHERE version_num = '0001_baseline';
   ```
3. Redeploy the previous commit on Render.

**R3. Data is wrong.** Last resort; it loses writes made after B1.
Neon console → production branch → **Restore** from the `pre-migration-YYYYMMDD` branch (or point-in-time restore to just before B2). Then follow R1 if the restored data still shows `0001_baseline`, and redeploy the previous commit.

## Notes
- New databases (local, CI, a new Neon project) need nothing special: `alembic upgrade head`, then seed once with `python -m scripts.seed_from_excel`.
- Runtime schema patching is gone. The app no longer runs `create_all` or `ALTER TABLE` at startup, and the seed refuses to run on an unmigrated database.
