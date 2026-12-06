# Frontend wireframes (Day 2, Member 1)

Visual language: deep forest textured backdrop, a sage "glass" shell holding every page, a pill navigation bar with the active item in ink black, oversized tabular numbers with a superscript currency symbol, ink-black analysis cards and cream action cards. Lime marks "go / approved" states.

## Dashboard
```
[logo]   ( Dashboard | Records | Imports | AI Assistant | Approvals 2 )   [bell] [user]
Cash        (ring: spend %)   Cash balance     Net cash flow     Total outflow
Overview                       25,66,120 ₹      4,62,600 ₹        7,82,400 ₹
( Last 30 days )( This month )( Last month )( Quarter )( YTD )( This FY )   [upload][chat]
┌──────────── ink card: Cash flow ─────────────┐  ┌─ cream: pending proposal ─┐
│ area chart inflow / outflow                  │  │ risk · title · rationale  │
│ [Receivables] [Top categories] [Accounts]    │  │            ( ✕ | ✓ )      │
│ Inflow · Expenses · Transactions · Overdue   │  ├─ cream: Bank feed ────────┤
└──────────────────────────────────────────────┘  │ status · [Sync bank]      │
```

## Records
Title, tabs (Transactions | Invoices | Expenses), filtered totals as big numbers, cream table card with search, filter pills and pagination.

## Imports
Type pills, ink upload card (drag-and-drop, on-error mode, result stats, row errors), cream template card (required / optional columns, download), recent imports list.

## AI Assistant (chat)
Conversation sidebar (new, rename, delete) + ink thread. Assistant bubble: badges (report type, currency), summary, recommendations, "N actions sent to approval queue", collapsible supporting numbers, caveats / missing parts, fallback Retry banner.

## Approval Queue
Status counts as big numbers, status + risk pills, cream proposal cards with the ✕/✓ decision toggle, ink detail drawer (verification checks, payload, audit timeline, note, Approve / Reject / Cancel / Execute).
