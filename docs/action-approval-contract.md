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
