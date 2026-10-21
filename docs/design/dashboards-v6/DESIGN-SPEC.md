# Dashboards v6: design spec (vendor and admin), approved 20 Oct 2026

The prototypes in this folder are the visual source of truth:

- `DVendorLight`, `DVendorDark`, `DVendorMobile`, `DVendorMobileDark`: vendor Orders
- `DAdminOverview`, `DAdminOverviewDark`, `DAdminShops`: admin

They are design-runtime files. Port them to the real dashboard code and do not ship them. Numbers in the prototypes are sample data. The real screens use real data.

## Tokens

| Token | Light | Dark |
|---|---|---|
| bg (page) | #FAFAF7 | #0E0D0C (warm, not blue-black) |
| sidebar | #FFFFFF | #121110 |
| surface (cards, panels) | #FFFFFF | #1A1917 |
| subtle (hover, table head, tabs, chips) | #F4F1EC | #242220 |
| raised (secondary big buttons) | #0E0E10 | #2B2927 |
| border | #ECE8E1 | rgba(255,255,255,.08) |
| text | #0E0E10 | #EDEBE7 (not pure white) |
| muted text | #6B6862 | #A3A09A |
| accent (orange) | #FF6A1F | #FF7A33 |
| accent text | #C2410C | #FDBA74 |
| success | #16A34A / text #15803D / bg #DCFCE7 | #2FB463 / text #86EFAC / bg rgba(47,180,99,.14) |
| warning | text #A16207 / bg #FEF3C7 | text #FCD34D / bg rgba(251,191,36,.12) |
| danger | text #B91C1C / bg #FEE2E2 | text #FCA5A5 / bg rgba(248,113,113,.14) |
| card depth | 0 1px 2px rgba(14,14,16,.04), 0 8px 24px rgba(14,14,16,.04) | no shadows; use inset 0 1px 0 rgba(255,255,255,.05) as a top highlight, plus the border |

- **Font:** Manrope.
- **Radii:**
  - cards 16
  - buttons and inputs 11–12
  - pills 6
  - chips 999
- **Spacing:** 4 / 8 grid.

## Button roles

| Role | Light | Dark |
|---|---|---|
| Start (primary kitchen action) | ink #0E0E10 background, white text | orange #FF7A33 background, dark text #1A0B03 |
| Ready | green #16A34A, white text | #2FB463, dark text #04140A |
| Picked up and secondary actions | outline (border plus text) | outline (border plus text) |
| Start shift | orange, with a soft pulsing ring until the shift is started | orange, with a soft pulsing ring until the shift is started |
| Admin primary (Add shop, and so on) | ink | #EDEBE7 background, dark text |

Avoid big pure-white surfaces in dark mode.

## Vendor Orders
- **Header:** title, then "date · sorted by ready-by time". On the right: search with the `/` shortcut, Scan pickup, Start shift.
- **Controls card:** one row with four cells.
  - Online orders (toggle)
  - Auto-accept (toggle)
  - Orders per slot (− n +)
  - Kitchen busy (+5 / +10)
- **Next slots strip:** the next 8 slots as compact chips showing time, booked/limit and a fill bar (green under 50%, orange from 50%, red at 90% and above). The current slot is highlighted. This replaces the long slot list. Tapping a chip still opens the prep list.
- **Kanban:** New / Preparing / Ready, with a count chip on each column.
- **Order card:**
  - `#num`, a PAID pill, and a countdown pill. The countdown reads "in 18 min" (neutral), "in ≤5 min" (warning) or "N min late" (danger). In Ready it reads "waiting N min" (success).
  - "Ready by" with the time big (30px/800).
  - Dashed divider, then the items.
  - Preparing cards show a cooking progress bar.
  - Total plus the action button.
- **New order arrival:** the card slides in with a short orange glow ring, plus the existing sound.
- **Sidebar:** shop card with a live dot ("Open · taking orders"), nav with an orange 2px left indicator on the active item, a Light/Dark segmented switch, and Sign out. Remove the keyboard-hint list from the sidebar. Keep the shortcuts working and show them in a tooltip or help instead.
- **Mobile (390):**
  - Header: shop and status, plus a Start shift pill.
  - A scrollable row of status chips.
  - Segmented tabs New / Preparing / Ready.
  - Cards with full-size buttons, at least 48px tall.
  - A bottom area with a big "Scan pickup QR" button (ink in light, raised in dark) and the bottom nav.

## Admin
- **Sidebar groups:**
  - OPERATIONS: Overview, Orders, Shops, Menus
  - PARTNERS: Vendors, Leads (count badge), Areas
  - MONEY: Earnings, Analytics
  - SYSTEM: Audit log, Settings
- **Footer:** theme switch, then the user row with sign-out.
- **Overview:**
  - Greeting and date.
  - Global search (⌘K).
  - Campus status pill and a Pause campus button.
  - 4 KPI cards with a sparkline and a comparison (orders today, paid today, shops open now, ready on time).
  - An "Orders, last 7 days" bar chart, with today in orange.
  - "Needs attention" grouped by type, with a count tile and one action button per group.
  - A live orders table.
- **Shops:**
  - Filter chips with counts: All, Open now, No login, No hours, Demo, Hidden.
  - Search.
  - Table columns: shop (initials tile), area, status pill, open now, hours (red "Not set"), login (red "No login"), plan, 30-day orders, revenue, and a row menu.
  - Selecting rows shows a floating bulk bar: Set hours, Change status, Export CSV, Clear.
