# AgentFi API Changelog & Contract Policy

This document tracks all versioned changes to the AgentFi external HTTP API and defines the team policy governing backward compatibility, deprecations, and schema evolution.

---

## Contract Governance Policy (Post-Day 6 Freeze)

As of **Day 6 (Contract Freeze v1.0.0)**, all routes marked `STABLE` in `docs/api-contract-inventory.md` are frozen against accidental breaking changes:

1. **Additive Changes Allowed (Non-Breaking)**:
   - Introducing new endpoints under `/api`.
   - Adding new optional query parameters.
   - Adding new optional fields to existing response DTOs.
   - Adding new enum values to response payloads.
   - Documenting new HTTP status codes (e.g. 400/403/404).

2. **Breaking Changes Prohibited Without Major Bump**:
   - Removing any existing endpoint or HTTP method.
   - Removing or renaming any existing response property.
   - Changing the type of an existing property (e.g. string to int, Decimal string to number).
   - Changing a response field from non-nullable to nullable.
   - Making an existing optional request field newly required.
   - Removing enum values from response properties.
   - Modifying success status codes (e.g. changing 200 to 201 or vice-versa).
   - Tightening authorization or RBAC role permissions without team consensus.

3. **Breaking Change Protocol**:
   If a breaking change is strictly necessary:
   1. Coordinate with Member 1 (Frontend) and Members 3 & 4 (Engine & Agents) in team chat.
   2. Bump `CONTRACT_VERSION` in `backend/core/version.py` (e.g. `1.0.0` -> `2.0.0`).
   3. Document the change, rationale, and teammate approvals in this changelog.
   4. Update the frozen contract baseline by running:
      ```bash
      python backend/scripts/check_contract.py --update
      ```
   5. Commit the updated `docs/openapi.frozen.json` and `docs/openapi.json`.

---

## Release History

### [1.4.0] - 2026-12-01 (Day 11 Additive Mock Bank Sync & Email Outbox)

#### Added (Non-Breaking)
- **Mock Bank Integration (`/api/integrations*`)**:
  - `POST /api/integrations/mock-bank/sync` (and hidden alias `POST /integrations/mock-bank/sync`): `owner`/`admin` deterministic bank feed synced through `ImportService` into Postgres + `data/processed/<business_id>/`.
  - `GET /api/integrations/status`: Connection status and account counts.
- **Email Outbox & Approval-Gated Adapter (`/api/email-outbox*`)**:
  - `GET /api/email-outbox` (`Page[EmailOutboxListItem]`, masked recipients) and `GET /api/email-outbox/{outbox_id}` (`owner`/`admin` only).
  - Registered `EmailReminderExecutor` for `invoice_reminder_email` with two-key switch (`ACTION_EXECUTION_MODE=live` + `EMAIL_LIVE_ENABLED=true` + `EMAIL_PROVIDER=smtp`) and outbox-claim pattern.
  - Added optional `outbox_id`, `status`, `provider_message_id`, `sent_at` fields to `ExecutionResultRead`.
- **Migration `0006_integrations_and_outbox`**: Added `integration_connections` and `email_outbox` tables with RLS enabled.

### [1.3.0] - 2026-11-30 (Day 10 Additive Action Proposals & Audit Log)

#### Added (Non-Breaking)
- **Action Proposals Queue & State Machine (`/api/action-proposals*`)**:
  - `GET /api/action-proposals` (`Page[ActionProposalListItem]` with filters & sorting)
  - `GET /api/action-proposals/summary` (`total`, `by_status`, `pending_by_risk`)
  - `GET /api/action-proposals/{proposal_id}` (`ActionProposalDetail` with `verification` and `timeline`)
  - `POST /api/action-proposals/{proposal_id}/approve`, `/reject`, `/cancel`, `/execute` (atomic `SELECT ... FOR UPDATE` + audit log, `DryRunExecutor` default)
- **Audit Log Read Endpoint**: `GET /api/audit-events` (`owner`/`admin` only, `Page[AuditEventRead]`).
- **Chat Intake Hook**: `POST /api/chat` persists valid agent-produced `proposals` via `proposal_intake_service` and exposes `X-Proposal-Ids` header without altering the 7-field JSON body.
- **Migration `0005_action_proposals`**: Added `action_proposals` table with RLS and additive `entity_type`, `entity_id`, `proposal_id`, `request_id` columns on `audit_events`.

### [1.2.0] - 2026-11-28 (Day 9 Additive Persisted Conversations)

#### Added (Non-Breaking)
- **`POST /api/chat` `conversation_id` & `X-Conversation-Id`**: Added optional `conversation_id: UUID | null` to `ChatRequest` and CORS-exposed `X-Conversation-Id` response header while keeping the exact 7-field `ChatResponse` body unchanged. Server builds history from persisted non-fallback turns and ignores client-supplied `conversation_history`.
- **User-Private Conversation Endpoints**:
  - `GET /api/conversations` (`Page[ConversationListItem]`, optional `include_archived`, `limit`, `offset`)
  - `GET /api/conversations/{conversation_id}` (`ConversationDetailResponse` with ordered `messages` including `structured`)
  - `PATCH /api/conversations/{conversation_id}` (rename `title` / toggle `is_archived`)
  - `DELETE /api/conversations/{conversation_id}` (`204 No Content`, cascades to messages)
- **Concurrency & Quota Guards**: `409 CONVERSATION_BUSY` (`SELECT ... FOR UPDATE` + stale lock recovery), `409 CONVERSATION_FULL` (`CHAT_MAX_MESSAGES_PER_CONVERSATION=200`), `404 CONVERSATION_NOT_FOUND`, and `503 USER_MESSAGE_PERSISTENCE_FAILED`.
- **Migration `0004_conversations`**: Added `conversations` and `conversation_messages` tables with RLS enabled and composite tenant/user indexes, plus `backend/scripts/purge_old_conversations.py` (`CHAT_RETENTION_DAYS=30`).

### [1.1.0] - 2026-11-28 (Day 8 Additive Chat Orchestration)

#### Added (Non-Breaking)
- **`POST /api/chat`**: Hardened multi-agent chat orchestration endpoint returning the 7-field `ChatResponse` (`summary`, `evidence`, `caveats`, `recommendations`, `missing_parts`, `report_type`, `currency`) with safe HTTP 200 fallbacks on internal timeout/busy/errors.
- **`GET /api/chat/status`**: Readiness & configured rate/quota limits check (never reveals secrets).
- **Rate Limits & Daily Cost Guard**: Per-user sliding window (`20/min`, `CHAT_RATE_LIMITED`) and per-business 24h cap (`200/day`, `CHAT_DAILY_LIMIT`) returning HTTP `429` with `Retry-After` header.
- **Migration `0003_audit_events`**: Added `audit_events` table with composite index `(business_id, event_type, created_at)`, RLS, and `BEFORE UPDATE` immutability trigger (`chat.query` metadata-only rows).

### [1.0.0] - 2026-11-15 (Day 6 Contract Freeze)

#### Added
- **API Contract Freeze & Guard**: Introduced `docs/openapi.frozen.json` and automated guard `backend/scripts/check_contract.py` with CI enforcement in `tests/contract/test_api_contract.py`.
- **Contract Version Exposure**: Added `CONTRACT_VERSION = "1.0.0"` in `backend/core/version.py`, exposed in `app.version`, OpenAPI `info.version`, and `GET /api/health` response.
- **Correlation & Tracing (`X-Request-ID`)**: Added request ID middleware echoing incoming `X-Request-ID` or generating a UUID4, attached to all responses and error payloads.
- **Security Headers Middleware**: Enforced `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin`.
- **Standardized Error Envelope**: Global exception handlers for `StarletteHTTPException`, `RequestValidationError`, and unexpected exceptions ensuring `{ detail, error: { code, message, request_id, details }, request_id }`. Stack traces are strictly hidden from clients.
- **Contract Inventory**: Comprehensive documentation of all routes, auth levels, RBAC roles, tenant isolation mechanisms, and schemas in `docs/api-contract-inventory.md`.

#### Changed
- Excluded convenience alias endpoints (`/api/businesses/{business_id}/...`) from the public OpenAPI documentation via `include_in_schema=False`.
- Hardened token authentication: `get_current_user` now enforces user account activity (`is_active=True`) and tenant existence.

#### Endpoints Frozen in v1.0.0
- `GET /api/health`
- `GET /api/health/db`
- `POST /api/auth/register`
- `POST /api/auth/login`
- `GET /api/auth/me`
- `POST /api/imports`
- `GET /api/imports`
- `GET /api/imports/templates/{import_type}`
- `GET /api/imports/{batch_id}`
- `GET /api/imports/{batch_id}/errors`
- `GET /api/transactions`
- `GET /api/transactions/{id}`
- `GET /api/invoices`
- `GET /api/invoices/{id}`
- `GET /api/expenses`
- `GET /api/expenses/{id}`
- `GET /api/accounts`
- `GET /api/customers`
- `GET /api/vendors`
- `GET /api/categories`
- `GET /api/meta/data-range`
- `GET /api/financial-summary`
