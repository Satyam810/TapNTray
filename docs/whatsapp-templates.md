# WhatsApp templates

WhatsApp lets the bot send free text only within 24 hours of the student's last message. After
that, Meta accepts only a pre-approved **template**, and every template message is billed. So:

- Every incoming message records its time in `whatsapp_contacts` (`app/services/whatsapp_window.py`).
- `send_order_whatsapp` sends the normal text while the window is open (we treat it as closed
  10 minutes early). Outside it, the message's template is sent instead. A message with no
  template is not sent at all, because free text would be refused anyway.
- Only the five **UTILITY** templates below exist in code (`UTILITY_TEMPLATES` in
  `app/services/whatsapp.py`). Never create or send a MARKETING template: no offers, no
  "we miss you", no promotions.

Wording follows `docs/bot-copy.md`: short, plain, and the same text as the free-form message
where possible. Meta rejects a body that starts or ends with a variable, so each one starts and
ends with fixed words. A variable can't contain new lines, so the code joins any line breaks.

## Setting them up in Meta

1. WhatsApp Manager → Message templates → Create template → Category **Utility** → name and
   language as below (language **English**, code `en`; if you pick "English (US)" set
   `WHATSAPP_TEMPLATE_LANGUAGE=en_US`).
2. Body: paste the text exactly. Add the sample values when Meta asks for them.
3. No header, no footer, no buttons.
4. After approval, if Meta made you use a different name (for example `order_ready_v2`),
   set the matching env var on Render. No code change is needed.

| Env var | Default name |
|---|---|
| `WHATSAPP_TEMPLATE_ORDER_READY` | `order_ready` |
| `WHATSAPP_TEMPLATE_PICKUP_REMINDER` | `pickup_reminder` |
| `WHATSAPP_TEMPLATE_REFUND_STARTED` | `refund_started` |
| `WHATSAPP_TEMPLATE_REFUND_DELAYED` | `refund_delayed` |
| `WHATSAPP_TEMPLATE_ORDER_CANCELLED_BY_SHOP` | `order_cancelled_by_shop` |
| `WHATSAPP_TEMPLATE_LANGUAGE` | `en` |

Until a template is approved, sending it fails and is logged. Inside the 24-hour window
nothing changes.

## The templates

### order_ready (UTILITY)

When the shop marks the order ready.

```
Order #{{1}} is ready at {{2}}.
Show this QR at the counter: {{3}}
Please pick it up soon.
```

| Variable | Value | Sample |
|---|---|---|
| `{{1}}` | order number | `42` |
| `{{2}}` | shop name | `Alpha Cafe` |
| `{{3}}` | receipt (QR) link | `https://tapntray.onrender.com/receipt/3f2a...` |

### pickup_reminder (UTILITY)

`REMINDER_LEAD_MINUTES` before the pickup time.

```
Order #{{1}} at {{2}} is due at {{3}}.
See you at the counter.
```

| Variable | Value | Sample |
|---|---|---|
| `{{1}}` | order number | `42` |
| `{{2}}` | shop name | `Alpha Cafe` |
| `{{3}}` | pickup time | `12:30 PM` |

### refund_started (UTILITY)

When Razorpay accepts a refund that was retried later, or one started by the admin.

```
Order #{{1}}: {{2}} refund started ({{3}} working days).
Ref: {{4}}
Your bank can trace the refund with this Ref.
```

| Variable | Value | Sample |
|---|---|---|
| `{{1}}` | order number | `42` |
| `{{2}}` | amount, fee included | `₹122.91` |
| `{{3}}` | working days | `5–7` |
| `{{4}}` | Razorpay refund id | `rfnd_ABC123xyz` |

### refund_delayed (UTILITY)

When a refund could not be started yet (Razorpay refused or was unreachable; it is retried).

```
Refund for order #{{1}} is delayed.
We're on it and will message you when it starts.
```

| Variable | Value | Sample |
|---|---|---|
| `{{1}}` | order number | `42` |

### order_cancelled_by_shop (UTILITY)

When the shop (or the admin) cancels an order.

```
Order #{{1}} was cancelled by {{2}}.
{{3}}
Reply here if you have a question.
```

| Variable | Value | Sample |
|---|---|---|
| `{{1}}` | order number | `42` |
| `{{2}}` | shop name | `Alpha Cafe` |
| `{{3}}` | what happens to the money | `₹122.91 refund started (5–7 working days), Ref rfnd_ABC123xyz.` |

`{{3}}` is one of:
- `You were not charged.` (unpaid order)
- `₹X refund started (5–7 working days), Ref rfnd_….` (refund accepted)
- `Your refund is delayed. We're on it.` (refund not started yet)

The last line invites a reply, and a reply reopens the 24-hour window.

## Not templated

Everything else is sent only inside the window: replies to the student's own messages, the
payment link, payment confirmations, and "dropped, not paid in time". All of these follow a
student action within minutes. A late-payment refund message uses `refund_started` or
`refund_delayed` if the window has closed.
