# Vendor dashboard UI

## Idea

A kitchen ticket rail, not a SaaS dashboard. Each order is a ticket: the order number and the pickup
time are set big, in tabular figures, so a cook can read them from arm's length; everything else is quiet.
Warm grey paper, hairline rules, one ink-blue accent that only ever means "this needs you" or "this is selected".

## Colour tokens

Light is the default; dark comes from `prefers-color-scheme` (or Settings → Theme, which sets `data-theme`).

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#F5F4F2` | `#151413` | page |
| `--surface` | `#FFFFFF` | `#1D1C1A` | cards, bars, sheets |
| `--sunken` | `#EDEBE8` | `#252321` | inputs, segmented track, skeletons |
| `--line` | `#E2DFDA` | `#33302C` | 1px hairlines |
| `--line-strong` | `#CFCBC4` | `#45413B` | input borders, dividers that must show |
| `--text` | `#1E1C19` | `#EDEAE5` | body, numbers |
| `--text-2` | `#5F5A53` | `#ABA59C` | secondary |
| `--text-3` | `#857F76` | `#827C73` | hints, counters (≥4.5:1 on `--bg` for 14px+ only where used) |
| `--accent` | `#2A47C7` | `#7C93F2` | primary buttons, active tab, focus ring, "New" |
| `--accent-ink` | `#FFFFFF` | `#0F1530` | text on accent |
| `--accent-soft` | `#E7EBFA` | `#232B4D` | active nav background, selected rows |
| `--prep` / `--prep-soft` | `#8A5A00` / `#F7EDD9` | `#E3B25C` / `#3A2D14` | Preparing |
| `--ready` / `--ready-soft` | `#1D6B45` / `#E1F1E8` | `#6FCB98` / `#17331F` | Ready, Open |
| `--late` / `--late-soft` | `#AE2A1C` / `#F8E4E1` | `#F08A7D` / `#3D1C18` | Late, errors, Reject |

Status is always a dot plus a word ("● Preparing"), never colour alone. New uses the accent because a new
order is the thing that needs the shopkeeper.

## Type

System stack only (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`): zero bytes to download on a
cheap Android phone, and Roboto/Segoe/SF all have tabular figures. `font-variant-numeric: tabular-nums`
on every price, time, count and order number.

| Token | Size / line | Weight | Use |
|---|---|---|---|
| `--t-ticket` | 28 / 32 | 700 | order number and pickup time on a card |
| `--t-title` | 20 / 28 | 650 | screen title, sheet title |
| `--t-head` | 16 / 24 | 600 | section heads, shop name |
| `--t-body` | 15 / 22 | 400 | body (16 in inputs, so iOS doesn't zoom) |
| `--t-small` | 13 / 18 | 500 | meta, counters, labels |
| `--t-figure` | 32 / 36 | 650 | report figures |

Sentence case everywhere. No all-caps labels, no letter-spaced eyebrows.

## Spacing, radius, elevation

- 4px base grid: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48. Phone gutter 16, desktop 24.
- Radius: `--r` 10px for every control and card, `--r-lg` 12px for sheets only, `999px` only for dots and toggles.
- Flat by default: 1px `--line` borders. One shadow token, `--shadow-pop`, only on sheets, popovers and toasts.
- Tap targets ≥ 44px. Primary button height 48px on phone, 40px on desktop.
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
