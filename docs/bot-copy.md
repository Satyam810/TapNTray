# Bot copy

Every message the bot sends to a student lives in `app/bot/messages.py`. This page is the
standard that file follows. Tests in `tests/bot/test_copy_rules.py` and the replay harness
(`tests/bot/harness.py`) check the rules on every outgoing message.

## Rules

- At most 3 short lines per message.
- No "please", "kindly", "Reply 'hi'", "we'll message you", and no apologies.
- Money only through `format_inr()`: `₹120` when whole, `₹23.56` otherwise. Never "Rs." or "INR".
- Times look like `1:15 PM`; ranges like `1:15–1:30 PM` (one AM/PM when both ends share it).
- One message per step. Text that goes with a list or buttons is that message's body, never a
  separate text sent before it.
- Button titles at most 20 characters; list row titles at most 24.
- Emoji only: 🟢 🟡 🔴 in the slot list (always next to a word), ⚡ / ⏰ on the checkout buttons, ✓ for paid.
  The shop list says `Open` / `Closed` in words.
- Dead ends get a [Menu] button instead of "reply hi".
- Every extra message sent outside the 24-hour window costs money. Don't add one without a reason.
- Small talk lives in `app/bot/smalltalk.py`: acknowledgements ("ok", "thanks", 👍 …) get no reply,
  greetings restart at the main menu, and only text with a word of 3+ letters is searched.

## Fee

The student pays every cost; the shop always gets its full item total. One word for it: **fee**
(not "payment fee", "convenience fee" or "charges"). The cart says `Total ₹122.91 incl. ₹2.91 fee`.
The fee is the payment gateway's cut plus `PLATFORM_FEE_FLAT` (₹0 during the shop trial):
total = (items + flat) / (1 − `PAYMENT_GATEWAY_FEE_RATE`), rounded up to the paisa. Every refund is
the full amount paid, fee included. The refund policy page uses the same wording.

## Copy

| When | Message |
|---|---|
| Main menu | `What would you like to do?`, buttons [Browse] [Search] [Reorder] (Reorder only after a paid order). The latest active order's status goes on the line above (see Status). |
| Area list | `Pick your area.` Only areas with shops; with one such area, Browse goes straight to its shops. |
| Shops | `Shops in {area}`: every block of the area together, open shops first, then closed ones; rows say `Open` / `Closed`. 9 a page + `More shops`. |
| Categories | `{shop}: pick a category` |
| Items list | `{category}` / `Tap an item. Type 1 x2 for two.` / `Cart: 3 items · ₹140` (last line only with a cart; a Checkout row too) |
| Added | `Added 2× Masala Dosa ₹120` / `Cart: 3 items`, buttons [Checkout] [Add more] [Edit cart] |
| Edit cart | `Your cart · 3 items · ₹140` / `Tap an item to change it.`, rows per line + Checkout + Add items; a line: `2× Masala Dosa ₹120` [−1] [+1] [Remove]; after a change the list again with `Removed Tea.` or `Tea: 2 in cart.` on top |
| Cart | `{shop}` / `2× Masala Dosa ₹120` / `Total ₹122.91 incl. ₹2.91 fee`, buttons [⚡ ASAP · 10:15 AM] [⏰ Pick a time] [Edit cart]. What changed since the pick goes after the shop: `{shop} · Tea sold out, removed · Vada now ₹30` |
| Search prompt | `Type a dish or shop name, e.g. dosa.` |
| Search results | `Results for "{words}"` (+ ` at {shop}` inside a shop) / `Tap one to order.`; rows: shops `Shop · Open`, items `{shop} · ₹120` (inside a shop just the price), at most 10 |
| No results | `No match for "{words}". Try another word.` [Browse] [Menu]; inside a shop: `No match for "{words}" at {shop}.` / `{shop}: pick a category` with the categories |
| Reorder | `Pick an order to repeat. Today's prices apply.`, rows `#12 Alpha Cafe` / `15 Jan · 2× Samosa, Tea · ₹140` (last 5 paid orders); then the Cart message, with `{shop} · Samosa not available today` when something isn't sold today |
| Time list | `Pickup today · 🟢 open 🟡 few left` / `Or type a time, e.g. 1:15 pm` |
| Accepted | `Order #12 accepted · Pickup 1:15–1:30 PM` / `Pay ₹120 within 2 min: {link}` |
| Slot full | `1:15 PM is full. Asked {shop} to fit you in. Answer within 2 min.` |
| Auto-accept paused | `{shop} is confirming orders by hand. Answer within 2 min.` |
| Rejected / vendor timeout | `{shop} couldn't take this order. Not charged.`, buttons [10:30 AM] [10:45 AM] [Other shops] |
| Paid | `Paid ✓ Order #12 confirmed for 1:15 PM.` / `Pickup: {instructions}` (only when the shop set them; at most 60 characters, one line) |
| Already paid | `Already paid ✓ Order #12 · 1:15 PM` (on top of an extra-payment refund) |
| Status (above the main menu) | The latest active order for today, as it really is: `Order #12 · Waiting for {shop} to confirm` · `Order #12 · Pay ₹120 within 2 min: {link}` (time left) · `Order #12 · Confirmed for 1:15 PM` (paid or preparing) · `Order #12 is ready. Show QR: {link}`. No line without an active order today. |
| Reminder | `Order #12 at {shop} is due at 1:15 PM.` (not sent once the order is READY) |
| Ready | `Order #12 is ready at {shop}. Pick up by 1:50 PM.` / `Show QR at counter: {link}` |
| Cancelled | `Order #12 cancelled. ₹120 refund started (5–7 working days).` / `Ref: {refund_id}` |
| Cancel refused | `Can't cancel. {shop} has started preparing. Pick up by 1:50 PM.` |
| Unpaid expiry | `Order #12 dropped: not paid in 2 min. Not charged.` |
| Late payment | `Payment came after time ran out, so order #12 wasn't placed.` / `₹120 refund started (5–7 working days).` |
| Refund retrying | `Refund for #12 is delayed. We're on it.` |
| No-show | `Order #12 wasn't picked up. No refund for no-shows.` |
| Shop closed | `{shop} is closed. Opens {time}.` |
| Unknown input | `Didn't get that. Tap an option below.` + [Menu] |

`/` marks a line break. Steps not in the table follow the same rules; see `messages.py`.

## Vendors

Vendors hear about new orders and requests only on the dashboard (SSE). The bot never sends
WhatsApp messages to vendors.
