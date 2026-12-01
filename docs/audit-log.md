# AgentFi Audit Event Log (`audit_events` & `GET /api/audit-events`)

> **Access**: `owner` and `admin` only (`viewer` receives `403 FORBIDDEN`). Strictly tenant-scoped by `business_id` from JWT.

---

## 1. Tracked Event Types

| Event Type | Actor Type | Trigger |
|---|---|---|
| `auth.login` | `user` | User login |
| `import.completed` | `user` | CSV import batch completion |
| `chat.query` | `user` | `POST /api/chat` execution (metadata only) |
| `conversation.created` | `user` | New persisted chat thread created |
| `proposal.created` | `agent` | Valid proposal persisted by `proposal_intake_service` |
| `proposal.rejected_invalid` | `user` / `system` | Invalid agent draft dropped during chat intake |
| `proposal.approved` | `user` | Proposal approved (`owner`/`admin`) |
| `proposal.rejected` | `user` | Proposal rejected (`owner`/`admin`) |
| `proposal.cancelled` | `user` | Pending proposal cancelled |
| `proposal.expired` | `system` | Lazy expiry or `expire_stale_proposals.py --yes` |
| `proposal.execution_blocked` | `system` | SHA-256 mismatch (`PAYLOAD_TAMPERED`) |
| `proposal.executed` | `user` | Executor succeeded (`dry_run` or `live`) |
| `proposal.failed` | `system` | Entity no longer actionable or executor exception |
| `integration.sync.completed` | `user` | Mock bank sync completed (counts & window metadata only) |
| `integration.sync.failed` | `user` | Mock bank sync failed (`error_code` only) |
| `email.queued` | `system` | Outbox row claimed (`status='sending'`) |
| `email.sent` | `system` | Outbox finalized (`email_recorded_not_sent` or `email_sent_smtp`) |
| `email.failed` | `system` | Provider returned definite rejection (`SMTP_REJECTED`/`SMTP_UNAVAILABLE`) |
| `email.unknown` | `system` | Timeout during send or stale reconciliation (`DELIVERY_UNKNOWN`) |
| `email.suppressed` | `system` | Recipient blocked by `EMAIL_ALLOWED_RECIPIENTS` |

---

## 2. Metadata-Only Privacy Rules

`audit_events.metadata_json` stores **operational metadata only**:
- Allowed: `action_type`, `risk_level`, `from_status`, `to_status`, `has_note` (boolean), `executor_mode`, `error_code`, `request_id`, `duration_ms`, `message_len`, `outcome`.
- **NEVER stored**: email bodies, email subjects, recipient email addresses, decision `note` text, chat message/answer text, evidence values, passwords, or JWTs.

---

## 3. Append-Only Guarantee & Limits

- A PostgreSQL `BEFORE UPDATE` trigger (`trg_audit_events_immutable` from migration `0003_audit_events`) raises an exception on any `UPDATE` to `audit_events`.
- Every proposal state transition writes its `audit_events` row in the **same database transaction** (`commit=False` + outer `db.commit()`), so partial state changes without audit records cannot occur.
- **Known Limit**: Anyone with direct PostgreSQL table-owner / superuser access can still `DELETE` rows (or cascade-delete a `businesses` row); application APIs expose no `UPDATE` or `DELETE` endpoints for `audit_events`.
