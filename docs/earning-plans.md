# Earning plans and cost tracking

How Tap N Tray earns money from each shop, what it spends, and where the admin changes it.
Everything here is set in the admin panel (**Earnings**); no code change or redeploy is needed to change a price.
Every change is in the audit log with its old and new values.

**A change reaches new orders and new billing periods only.** Each order keeps the money
snapshot taken when it was placed, and each billing period keeps the amount it was created with.

## Plans

Each shop is on one plan (Earnings → Plans).

| Plan | Student fee | Vendor commission | Overall cut | Monthly fee |
|---|---|---|---|---|
| **Trial** | if switched on | no | no | no |
| **Commission** | if switched on | if switched on | if switched on | no |
| **Subscription** | if switched on | no | no | yes, per shop |

- **Trial → next plan.** A trial has a last day (`trial_ends_on`) and the plan it moves to
  (`next_plan`). The day after the last day, the billing job (`app/billing/plans.py`, every
  15 minutes) switches the shop, once, with an audit row `plan_switched_after_trial`. Overview's
  *Needs attention* lists a trial 7 days before it ends, and any trial that can't switch by
  itself (no next plan chosen, or a subscription with no monthly amount).
- Existing shops became **Trial** in migration 0013, keeping their trial date.

## Prices (Earnings → Pricing)

Defaults apply to every shop. A shop can override any of them (Earnings → Plans → the shop →
*Own prices*). Empty means "use the default". All maths is in paise (`app/billing/pricing.py`).

**Student fee** (every plan)
- *Charge a student fee*: off = the student pays the item total and the platform pays Razorpay.
- *Student covers the Razorpay fee* (gross-up): `total = ceil((items + extra% × items + flat + route fee) / (1 − gateway%))`.
  Off: `total = items + extra% × items + flat`.
- *Fee cap*: the fee never goes above `max_total_fee_percent` of the items (rounded down).

**Vendor commission** (Commission plan): a percent of the items and/or a flat amount per order,
taken from the shop's payout.

**Overall cut** (Commission plan): a percent of the full amount the student pays, taken from the payout.

The shop's payout never goes below zero: commission, then cut, are reduced to fit, and a saved
combination of commission % + cut % must stay below 100%.

Rounding: the gross-up rounds **up** to the paisa (the shop never pays the gateway), percentages
round half up, the fee cap rounds down.

## Costs (Earnings → Pricing → Platform costs)

| Setting | Used for |
|---|---|
| Razorpay fee % | the gross-up and the gateway estimate on each order |
| Route fee per transfer (₹, GST included) | added to the student fee when Route is on and the shop has a linked account |
| WhatsApp rates per message kind | `service` (inside the 24-hour window, usually ₹0) and `utility_template` |
| Hosting share per shop, margin % | the suggested subscription price |
| Grace days | when an unpaid subscription period turns overdue |

## The order snapshot

When an order is created (`app/slots/booking.py`), `app/billing/snapshot.py` stores on the order:
`pricing_plan, items_total_paise, student_fee_paise, gateway_fee_estimate_paise,
transfer_fee_estimate_paise, vendor_commission_paise, overall_cut_paise, shop_payout_paise,
platform_net_paise` and `checkout_amount`.

- The payment link charges `checkout_amount`; the Route transfer is `shop_payout_paise`.
- A refund is always the full amount paid. It records `gateway_fee_lost_paise` (Razorpay keeps its fee).
- Reports read only these columns, never today's settings.
- Orders from before 0013 were given a snapshot from what they paid (plan trial, gateway 2.36%).

## Subscriptions (Earnings → Subscriptions)

One period per month from the day the shop moved to the plan. Status: **due** (from its first
day) → **overdue** (unpaid after due date + grace days) → **paid**. No automatic pause in v1.

- *Send payment link*: a Razorpay payment link (`reference_id = sub_<period id>`). When Razorpay's
  webhook reports it paid, the period becomes paid once (conditional update; a repeat is ignored,
  a short payment is left for the admin).
- *Mark paid*: for cash or UPI outside Razorpay, with a required note.

## WhatsApp cost log

Every message Meta accepts is logged in `whatsapp_message_log` (`app/billing/wa_costs.py`): shop
(when the message is about an order), masked phone, kind, billable, the rate at the time, and
the IST month. Mocked sends (no credentials) are not logged.

## Earnings report (Earnings → Report)

Per day, per month or per shop, with a CSV for each:
- **Income**: student fees, vendor commission, overall cut (paid orders), subscriptions (periods paid).
- **Costs**: Razorpay fee estimate, Route transfer estimate, refund losses, WhatsApp.
- **Net** = income − costs. A refunded order earns nothing; its gateway fee counts once, as a refund loss.

Suggested subscription price per shop = (average monthly WhatsApp cost over the last 3 months
\+ hosting share) × (1 + margin), rounded up to the rupee. It is a suggestion only.

## Calculator (Earnings → Calculator)

Pick a plan, an item total (₹100 by default) and optionally a shop: it shows what the student
pays, what Razorpay takes, what the shop gets and what the platform keeps, using the same engine
as real orders. A red warning appears when the platform would lose money.

## Admin alerts by email

WhatsApp text only reaches the admin inside the 24-hour window, so alerts (failed jobs, repeated
failed logins) also go by email when `SMTP_HOST` and `ADMIN_ALERT_EMAIL` are set
(`app/core/email.py`). WhatsApp stays the second channel. See `.env.example`.

## Code map

| | |
|---|---|
| `app/billing/pricing.py` | the pure pricing engine |
| `app/billing/config.py` | defaults, overrides, costs (platform_settings) |
| `app/billing/snapshot.py` | prices an order and stores the snapshot |
| `app/billing/plans.py` | trial switch-over, the billing job |
| `app/billing/subscriptions.py` | periods, overdue, paid by link or by hand |
| `app/billing/report.py` | the earnings report and price suggestion |
| `app/billing/wa_costs.py` | WhatsApp cost log |
| `app/api/admin_billing.py` | admin API |
| `static/admin/earnings.js` | admin screens |
| `alembic/versions/0013_earning_plans.py` | migration |

Screenshots: `docs/screenshots/admin/earnings-*-1280.jpg` and `earnings-*-390.jpg`.
