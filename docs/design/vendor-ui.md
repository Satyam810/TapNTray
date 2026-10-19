# Vendor dashboard UI

## Idea

A kitchen ticket rail, not a SaaS dashboard. Each order is a ticket: the order number and the pickup
time are set big, in tabular figures, so a cook can read them from arm's length; everything else is quiet.
The Tap N Tray brand from the website (cream and ink with the v5 orange and amber accents; the gradient tray logo) kept calm:
it is a tool, so no stickers beyond the logo and a small one on empty screens.

The vendor dashboard and the admin panel share `static/dashboard/tokens.css` and `static/dashboard/brand.css`.

## Theme

Light, dark or System (the default). The toggle in the sidebar (desktop) or top bar (phone), and
Settings → Theme, store the choice in `localStorage` key `tnt_theme` (no key = System). An inline script
in each page's `<head>` applies it before first paint; `static/dashboard/theme.js` wires up the toggle.

## Colour tokens

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#FBF6EE` | `#14100D` | page |
| `--surface` | `#FFFFFF` | `#1D1814` | cards, bars, sheets |
| `--sunken` | `#F4ECDF` | `#271F19` | inputs, segmented track, skeletons, table heads |
| `--line` | `#E8DDCB` | `#3A2F27` | hairlines |
| `--line-strong` | `#CDBEA6` | `#524437` | input borders, dividers that must show |
| `--text` | `#1A1410` | `#F7F0E6` | body, numbers |
| `--text-2` | `#5A4D42` | `#C9BBA8` | secondary |
| `--text-3` | `#6C5E52` | `#AE9F8D` | hints, counters (4.5:1 on `--bg` and `--surface`) |
| `--accent` | `#1A1410` | `#F7B32B` | primary buttons, focus |
| `--accent-ink` | `#FFFDF7` | `#1A1410` | text on accent |
| `--accent-soft` | `#FCE7BC` | `#3B2D12` | active nav background, selected rows |
| `--new` / `--new-soft` | `#B4430F` / `#FDE4D6` | `#FF9466` / `#3D2116` | New orders, requests waiting |
| `--prep` / `--prep-soft` | `#7E5300` / `#FCE7BC` | `#F2C14E` / `#3B2D12` | Preparing |
| `--ready` / `--ready-soft` | `#11683F` / `#D4F3E4` | `#5ED6A4` / `#133528` | Ready, Open |
| `--ready-btn` / `--ready-btn-ink` | `#11683F` / `#FFFFFF` | `#4FD1A1` / `#10261C` | the "Ready" button |
| `--late` / `--late-soft` | `#A3231C` / `#FADCD8` | `#FF8A7A` / `#401A16` | Late, errors, Reject |

Status is always a dot plus a word ("● Preparing"), never colour alone. On the board every ticket also
carries a thick stripe in its state's colour, so the kitchen can tell New, Preparing and Ready apart at a glance.

## Type

Manrope (the website's face, self-hosted from `/site/fonts/`) for everything, the wordmark included
(800). `font-variant-numeric: tabular-nums` on every price, time, count and order number.

| Token | Size / line | Weight | Use |
|---|---|---|---|
| `--t-ticket` | 28 / 32 | 700 | order number and pickup time on a card |
| `--t-title` | 20 / 28 | 700 | screen title, sheet title |
| `--t-head` | 16 / 24 | 600 | section heads, shop name |
| `--t-body` | 15 / 22 | 400 | body (16 in inputs, so iOS doesn't zoom) |
| `--t-small` | 13 / 18 | 500 | meta, counters, labels |
| `--t-figure` | 32 / 36 | 700 | report figures |

Sentence case everywhere. No all-caps labels, no letter-spaced eyebrows.

## Spacing, radius, elevation

- 4px base grid: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48. Phone gutter 16, desktop 24.
- Radius: `--r` 12px for controls, `--r-lg` 16px for cards, tickets and panels, `999px` only for dots and toggles.
- Flat by default: 1px `--line` borders. One shadow token, `--shadow-pop`, only on sheets, popovers and toasts.
- Tap targets ≥ 44px. Primary button height 48px on phone (52px on a ticket), 44px on desktop.
- Motion: 160ms `cubic-bezier(.2,.7,.3,1)`; sheet 200ms. Only for a card changing column, a sheet opening,
  a toast entering. `prefers-reduced-motion: reduce` sets all durations to 0.

## Layout

```
Phone (360–767)                     Desktop (≥1024)
┌──────────────────────┐            ┌────────┬────────────────────────────────────┐
│ Shop · ● Open   ⋯    │ top bar    │ Shop   │ controls row: Open · Auto · Busy · Limit│
│ [Open][Auto][+5][−4+]│ controls   │        ├────────────────────────────────────┤
├──────────────────────┤            │ Orders │ Requests strip                      │
│ Request #141  1:42   │            │ Menu   ├───────────┬───────────┬────────────┤
│ [Reject]   [Accept]  │            │ Settngs│ New (3)   │ Preparing │ Ready      │
├──────────────────────┤            │ Reports│ ticket    │ ticket    │ ticket     │
│ New 3 | Prep 2 | Rdy │ segmented  │        │ ticket    │           │            │
│ ticket               │            │        ├───────────┴───────────┴────────────┤
│ ticket               │            │ Shift  │ Today's slots timeline              │
├──────────────────────┤            └────────┴────────────────────────────────────┘
│ [ Scan pickup ]      │ sticky action bar
│ Orders Menu Set Rep  │ bottom tabs
└──────────────────────┘
```

Tablet (768–1023) keeps the bottom tabs and shows two Kanban columns. Everything is left aligned;
numbers in tables are right aligned.

## Components

- Top bar with shop name and connection state; control chips (one tap each, optimistic, roll back on error).
- Request card: countdown bar + seconds, items, total, Reject (secondary) and Accept (primary).
- Ticket card: order number, pickup time, status, items × qty, total, one primary action.
- Segmented control with counts (phone Kanban, filters).
- Slot timeline: one row per slot, booked/limit bar, tap → prep list sheet.
- Bottom sheet (phone) / right-side sheet (desktop) with title, body, sticky footer.
- Toast with optional Undo (actions are delayed 5s so Undo never needs a server rollback).
- Banner (reconnecting, closed until hours are set).
- Skeleton blocks for loading; empty state = one plain sentence plus the action that fills it.
- Form rows: label above, input 16px, counter right-aligned ("12/24").
- Toggle switch, checkbox, stepper (− value +).
- Icons: inline SVG sprite, 24px grid, 1.5px stroke, round caps (Lucide geometry), `currentColor`.

## Copy

Plain and specific: "3 new orders", "Back at 3:00 PM", "Reconnecting…", "Couldn't save. Try again."
Buttons say what happens: Accept, Reject, Start, Ready, Picked up, Save changes.
