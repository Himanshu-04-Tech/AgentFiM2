# Action Approval & Proposal Contract (Day 10 — Human-in-the-Loop)

> **Status**: Implemented (Migration `0005_action_proposals`, additive API v1.3.0). Execution defaults to `ACTION_EXECUTION_MODE=dry_run` (no external emails or side effects).

---

## For Member 1 (Next.js Frontend — Approval Queue)
- **Queue List (`GET /api/action-proposals`)**: Render cards from `items` (`id`, `title`, `action_type`, `risk_level`, `status`, `rationale`, `created_by_agent`, `related_entity_type`, `related_entity_id`, `created_at`, `expires_at`, `decided_at`, `requested_by`). Full `payload` is returned only on `GET /api/action-proposals/{proposal_id}`.
- **Badge Count (`GET /api/action-proposals/summary`)**: Use `by_status.pending` and `pending_by_risk` (`high`, `medium`, `low`) for the Approval Queue badge.
- **Button Visibility by Role & Status**:
  - `viewer`: read-only (`Approve`, `Reject`, `Execute` hidden; may show `Cancel` ONLY if `requested_by == current_user.id` and `status == 'pending'`).
  - `owner` / `admin`: show `Approve` / `Reject` / `Cancel` when `status == 'pending'`; show `Execute` **only** when `status == 'approved'`.
- **Verification & Unverified Evidence**: Display `verification.status` (`verified` vs `unverified`) and `verification.checks` in the detail drawer so reviewers know which numbers were deterministically cross-checked against PostgreSQL / Member 3's engine.
- **Dry-Run Results**: Label `execution_result.mode == "dry_run"` clearly in the UI (*"Dry-Run Preview — no email sent"*).
- **After Chat Turns**: Check the `X-Proposal-Ids` response header from `POST /api/chat` (exposed via CORS) and/or refetch `GET /api/action-proposals/summary` + `GET /api/action-proposals` after each chat turn.
- **Error Handling**: Handle `409 INVALID_TRANSITION` / `PROPOSAL_EXPIRED` / `PAYLOAD_TAMPERED` by refreshing the proposal detail, and `404 PROPOSAL_NOT_FOUND` by removing stale items.

## For Member 3 (Finance Engine — Deterministic Verification)
- **Functions Called**: `proposal_verifier.py` calls `finance_engine.calculations.calculate_overdue_invoices` and `calculate_expenses` on DB-backed `FinanceData` (never inventing new backend finance formulas).
- **Verifiable Evidence Metrics**:
  - `invoice_outstanding`: cross-checked against `Invoice.amount_total - Invoice.amount_paid` (tolerance `0.01`).
  - `invoice_days_overdue`: cross-checked against `calculate_overdue_invoices(fd, as_of_date)` (tolerance `0.01`).
  - `expense_amount`: cross-checked against `Expense.amount` (tolerance `0.01`).
  - `category_total`: cross-checked against `calculate_expenses(fd, Period(start, end)).by_category[category]` (tolerance `0.01`).
- **Mismatches**: Any mismatch on these 4 metrics rejects the draft with `EVIDENCE_MISMATCH` before DB storage. Unknown metrics are marked `"unverified"` in `verification.checks`.

## For Member 4 (LangGraph Pipeline & Agents)
- **How Drafts Reach Backend**: Agents NEVER call HTTP or write to PostgreSQL. Return drafts in `run_chat_query(...)` under `proposals: list[dict]` (optional `agent_name` string; defaults to `"action_planner"`). `chat_service` persists valid drafts and keeps the 7-field HTTP response unchanged.
- **Accepted Draft Shape**:
  ```json
  {
    "action_type": "invoice_reminder_email",
    "title": "Send payment reminder for INV-1024",
    "rationale": "Invoice is 18 days overdue with INR 15,000.00 outstanding.",
    "risk_level": "medium",
    "idempotency_key": "biz:inv_uuid:2026-11-30",
    "related_entity_type": "invoice",
    "related_entity_id": "uuid",
    "payload": {
      "invoice_id": "uuid",
      "to_email": "billing@customer.com",
      "subject": "Payment Reminder: INV-1024",
      "body": "Hello, please remit payment..."
    },
    "evidence": [
      { "tool": "get_overdue_invoices", "metric": "invoice_outstanding", "value": "15000.00", "as_of": "2026-11-30" }
    ]
  }
  ```
- **Server-Controlled Fields (DO NOT SET)**: `id`, `business_id`, `status`, `requires_approval`, `requested_by`, `decided_by`, `decided_at`, `decision_note`, `executed_at`, `execution_result`, `error_message`, `expires_at`, `payload_sha256`, `verification`, `created_at`, `updated_at`. Setting any of these rejects the draft with `PAYLOAD_INVALID`.
- **Recipient Security Rule**: For `invoice_reminder_email`, `payload.to_email` MUST match `customers.email` on file (case-insensitive), otherwise rejected with `PAYLOAD_RECIPIENT_MISMATCH`.
- **Risk Floors & TTL**: `invoice_reminder_email` and `other` are floored to `medium`; `expense_review` and `cash_flow_alert` allow `low`. `requires_approval` is always forced to `true`. Default TTL is `ACTION_PROPOSAL_TTL_DAYS=7`.
- **Validation Error Codes**: `PAYLOAD_INVALID`, `PAYLOAD_RECIPIENT_MISMATCH`, `ENTITY_NOT_FOUND`, `ENTITY_NOT_ACTIONABLE`, `EVIDENCE_MISMATCH`, `AGENT_NOT_ALLOWED`, `PENDING_LIMIT_REACHED`, `DUPLICATE_PROPOSAL`.

---

## 1. State Machine

```mermaid
stateDiagram-v2
    [*] --> pending: proposal.created
    pending --> approved: proposal.approved (owner/admin)
    pending --> rejected: proposal.rejected (owner/admin)
    pending --> cancelled: proposal.cancelled (owner/admin/requester)
    pending --> expired: proposal.expired (lazy or script)
    approved --> executed: proposal.executed (owner/admin)
    approved --> failed: proposal.failed (entity/executor error)
```

| From | Allowed Next States | Notes |
|---|---|---|
| `pending` | `approved`, `rejected`, `expired`, `cancelled` | Payloads are immutable after creation |
| `approved` | `executed`, `failed` | Re-verifies SHA-256 & entity actionability before execution |
| `rejected`, `executed`, `failed`, `expired`, `cancelled` | *(none)* | Terminal states (repeated `execute` on `executed` returns stored result `200`) |

---

## 2. Role Matrix

| Action / Endpoint | `viewer` | `admin` | `owner` |
|---|---|---|---|
| `GET /api/action-proposals` & `/summary` & `/{id}` | Allow | Allow | Allow |
| `POST /api/action-proposals/{id}/approve` | `403` | Allow | Allow |
| `POST /api/action-proposals/{id}/reject` | `403` | Allow | Allow |
| `POST /api/action-proposals/{id}/cancel` | Own pending only (`403` otherwise) | Allow | Allow |
| `POST /api/action-proposals/{id}/execute` | `403` | Allow | Allow |
| `GET /api/audit-events` | `403` | Allow | Allow |

*Self-approval by `owner`/`admin` is permitted for SME workflows and recorded in `decided_by` + `audit_events`.*

---

## 3. Endpoints & Error Codes

- `GET /api/action-proposals` — paginated (`Page[ActionProposalListItem]`), filters `status`, `action_type`, `risk_level`, `related_entity_type`, `related_entity_id`, `created_from`, `created_to`, `requested_by_me`, `sort_by=created_at|risk_level|expires_at`.
- `GET /api/action-proposals/summary` — `{ total, by_status, pending_by_risk }`.
- `GET /api/action-proposals/{proposal_id}` — full `ActionProposalDetail` including `verification` and `timeline` (up to 50 audit events).
- `POST /api/action-proposals/{proposal_id}/approve` / `/reject` / `/cancel` — body `{ "note": "optional <=500 chars" }` (`extra="forbid"`).
- `POST /api/action-proposals/{proposal_id}/execute` — empty body; runs `DryRunExecutor` (`mode="dry_run"`, `executed=false`) for non-email actions, or `EmailReminderExecutor` (`mode="email_recorded_not_sent"` by default; `"email_sent_smtp"` only when two-key switch is enabled) for `invoice_reminder_email`.
- Error codes: `401 UNAUTHORIZED`, `403 FORBIDDEN`, `404 PROPOSAL_NOT_FOUND`, `409 INVALID_TRANSITION`, `409 PROPOSAL_EXPIRED`, `409 PAYLOAD_TAMPERED`, `409 EXECUTION_IN_PROGRESS`, `422 VALIDATION_ERROR`, `501 EXECUTOR_NOT_CONFIGURED`. Email failure codes stored on `proposal.error_message` / `email_outbox.error_code`: `EMAIL_LIMIT_REACHED`, `EMAIL_COOLDOWN`, `RECIPIENT_NOT_ALLOWED`, `RECIPIENT_MISMATCH`, `ENTITY_NO_LONGER_ACTIONABLE`, `DELIVERY_UNKNOWN`, `SMTP_REJECTED`, `SMTP_UNAVAILABLE`.

---

## 4. Contracts to Confirm (Before Day 11)
1. **M4 (`graph/workflow/chat.py`)**: Confirm `run_chat_query` attaches `proposals` (using `invoice_reminder_email` + structured `evidence` objects) when `plan_actions` runs.
2. **M1 (Frontend)**: Confirm `X-Proposal-Ids` header vs `/api/action-proposals/summary` polling behavior after chat turns.
3. **M2/M4 (Day 11)**: Register the live SMTP/email adapter via `action_executors.register_executor("invoice_reminder_email", ...)` and keep `ACTION_EXECUTION_MODE=dry_run` in demo until verified.

---

## 5. Day 12: Payload & Evidence Verification Hardening

### 5.1 Fixed: engine-backed evidence checks crashed
- `invoice_days_overdue` built engine invoices with non-existent fields (`total_amount`, `paid_amount`), so **every** check raised a ValidationError.
- `category_total` used the wrong `Period` fields and a non-existent `by_category`.

Both now build engine inputs with `engine_data_bridge` (the same DB → engine mapping the agent tools use), so the backend checks numbers against exactly what the agent saw. Category names are normalised (`"office supplies"` → `supplies`).

### 5.2 Verifiable metrics (tolerance 0.01)

| metric | needs | recomputed from |
|---|---|---|
| `invoice_outstanding` | `payload.invoice_id` | `amount_total - amount_paid` |
| `invoice_days_overdue` | `payload.invoice_id` + `as_of` | `calculate_overdue_invoices` |
| `expense_amount` | `payload.expense_id` | `Expense.amount` |
| `category_total` | `payload.category`, `date_from`, `date_to` | `calculate_expenses` (incurred, by category) |
| **`overdue_total`** (new) | `as_of` | `calculate_overdue_invoices(...).total_amount` |
| **`overdue_count`** (new) | `as_of` | `calculate_overdue_invoices(...).count` |
| **`projected_balance`** (new) | `payload.projected_date` + `as_of` (horizon 1–365 days) | `forecast_cash_flow` |

Outcomes for each evidence item:
- **Recomputed and equal:** the check passes.
- **Recomputed and different:** `EVIDENCE_MISMATCH`, and the draft is rejected.
- **Verifiable metric whose value is not a finite number, or whose `as_of` is not `YYYY-MM-DD`:** `PAYLOAD_INVALID`, and the draft is rejected.
- **Unknown metric, missing context, foreign-currency invoice, or engine/DB error:** the check is marked `unverified` with a reason. The draft is kept, and intake never crashes.

### 5.3 Stricter payload validation (`PAYLOAD_INVALID`)
- Payloads must be JSON-safe: no NaN/Infinity, sets, bytes or arbitrary objects. Such values used to crash intake at insert time.
- Evidence `value` must be a number or a string of at most 100 characters. Objects, lists, booleans and NaN are refused.
- `cash_flow_alert.threshold` must be finite with at most 2 decimals. `projected_date` must fall within 2000–2100.
- The `expense_review` category window may be at most 366 days.

### 5.4 `cc` recipient binding (anti-exfiltration)
`payload.cc` was passed straight to the email provider without any check. Every `cc` address must now be either the customer's email on file or an **active user of the same business**. Otherwise the draft is rejected with `PAYLOAD_RECIPIENT_MISMATCH`, and the check runs again at execution. A `cc` that repeats an address or duplicates `to_email` is `PAYLOAD_INVALID`.

### 5.5 Action planner proposals are now verifiable
`agents/actions/planner.py` emits its own shape (`send_payment_reminder`, float `amount`, `evidence: ["tool", "date"]`, no recipient). Intake now adapts that shape first (`backend/services/proposal_draft_adapter.py`):
- **Action type:** becomes `invoice_reminder_email`.
- **Recipient:** `to_email` is filled **server-side from the customer on file**.
- **Message:** subject and body are rendered from DB values.
- **Evidence:** `amount` and `days_overdue` become structured `invoice_outstanding` / `invoice_days_overdue` evidence with `as_of`, which the verifier recomputes.
- **Idempotency:** `proposal_id` becomes the `idempotency_key`.
- **Tenant check:** a `business_id` for another tenant is rejected.

**Still open (M4):** `graph/workflow/chat.py::run_chat_query` does not yet return `proposals`, and the graph never calls `plan_actions`, so no agent draft reaches intake today. When this is wired, return the planner's proposals as dicts (or models) under `proposals`. No reshaping is needed.
