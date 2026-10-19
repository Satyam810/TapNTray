# Tap N Tray website v5: approved design spec

The 5 `*.dc.html` files in this folder are the **approved design prototypes**:

- Home
- How it works
- Shops
- For shop owners
- Shop login

Each one is a self-contained page made in a design tool. Treat them as the visual source of truth.

They are not production code. They use a design runtime (`support.js`, `<x-dc>`, `{{ }}` holes, `<sc-for>`/`<sc-if>`, and a `class Component extends DCLogic` block). Port them to the site's real stack: plain HTML, CSS and a small amount of vanilla JS. Keep the markup, copy, spacing, colours and animations as close as possible.

## Brand

| Item | Value |
|---|---|
| Font | Manrope 400–800, self-hosted and subset, `font-display: swap` |
| Ink | `#0E0E10` |
| Page background | `#FAFAF7` |
| Body grey | `#4A4843` |
| Muted grey | `#6B6862` |
| Borders | `#ECE8E1` / `#E4E1DA` |
| Ribbon gradient | `linear-gradient(110deg, #FFB020, #FF8A3D, #FF6A1F, #FF4D2E, #FF8A3D)`, `background-size: 300%`, animated `background-position` |
| Accent text | `#C2410C` |
| "Ready" green | `#16A34A` / `#15803D`, used **only** for ready/live/paid-ok states |
| Logo | 36px rounded square with a `linear-gradient(135deg, #FFB020, #FF5A1F)` background and a white tray SVG (in the files). The **same mark is the WhatsApp profile photo** in phone mocks. |

## Copy (keep exactly)

- **Eyebrow:** "Pre-order & pickup · not delivery"
- **Hero H1:** "Skip the line, not the meal."
- **Hero sub:** "Pre-order from your campus canteen on WhatsApp, pick a pickup time and pay by UPI. It's cooked for your slot, so you just walk up and collect. No delivery, no waiting."
- **For shops H1:** "Cook to the clock, not to the queue."
- **WhatsApp CTA:** `https://wa.me/<WHATSAPP_PUBLIC_NUMBER>?text=hi`. Read the number from config; don't hardcode it.

## Pages → routes

| Prototype file | Route | Notes |
|---|---|---|
| `Home.dc.html` | `/` | Hero (ribbon, auto-typing WhatsApp chat, kitchen "New order" card that turns green), 3 steps, pickup-clock section, "Open right now" (4 real open shops from DB), for-shops ribbon band, final CTA, footer |
| `HowItWorks.dc.html` | `/how-it-works` | Clock hero; **live timeline** (playhead across YOU/KITCHEN lanes + campus clock 12:46→1:05, events pop as the playhead passes); delivery vs Tap N Tray table; FAQ accordion |
| `Shops.dc.html` | `/shops` | Search + area filter pills + "Open now only" toggle, all client-side over real shop data; each card has a slot-fill ring (next slot time + % full) |
| `ForShops.dc.html` | `/for-shops` | Dashboard mock with 3 numbered callouts; "Same kitchen. Different 1 PM." before/after; money-flow (₹122 → Razorpay → ₹120, animated coin); pricing (free trial → per-order or monthly); lead form posting to the existing leads endpoint |
| `VendorLogin.dc.html` | `/shop-login` (or restyle the existing vendor login) | Split screen; +91 mobile + password; show/hide; uses the **existing vendor auth API**; redirects to the existing vendor dashboard. "Forgot password?" goes to WhatsApp support. |

The nav on every page has these links:

- How it works
- Shops
- For shop owners
- **Shop login** (outlined pill)
- Order on WhatsApp (black pill)

The footer also links to Shop login and the legal pages: Terms, Refunds, Privacy, Contact. Keep the existing legal routes.

## Real data, not sample

- The prototype uses sample shops, slots and fill %. Wire these to real data:
  - shops
  - open/closed (from hours)
  - next free slot
  - slot fill = booked / capacity
  - areas
- If the DB is unreachable, render gracefully: hide the section or show an empty state. Never show fake numbers.
- Pricing amounts on /for-shops are marked "Example amounts". Keep that note.

## Motion rules

- All motion is CSS keyframes, as in the files. Use no animation library.
- Every animation must respect `prefers-reduced-motion`. The files contain the reduced-motion fallbacks.

## Mobile (must design; not in prototypes)

- **Width:** 390px. No horizontal scroll. 16–20px side padding.
- **Nav:** collapses to logo + "Order" pill + a menu button. The sheet lists all links, including Shop login.
- **Hero:** text first, then the phone mock scaled to ~260px wide. The kitchen card overlaps the phone's bottom-left. The ribbon becomes a diagonal band behind the phone.
- **Grids:** 3/4-column grids become 1 column, or a horizontal scroll-snap row for "Open right now".
- **Clock section:** dial ~280px, centred, chips wrap under it.
- **Live timeline:** becomes vertical. The playhead moves top→bottom, YOU events sit on the left and KITCHEN events on the right of a centre line, and the campus clock sticks at the top.
- **Shop login:** the brand panel shrinks to a 160px header strip, and the form takes the full width.
- **Touch targets:** ≥ 44px.

## Quality bar

- Lighthouse mobile: Performance ≥ 90 and Accessibility ≥ 95, with production-like compression.
- Zero layout shift. WCAG AA contrast.
- Real `<button>`, `<a>` and `<label>` elements.
