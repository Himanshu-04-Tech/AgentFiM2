# AgentFi Email Reminder Adapter & Outbox Contract (Day 11)

> **Status**: Implemented (Migration `0006_integrations_and_outbox`). Default mode is **`EMAIL_PROVIDER=outbox`** (`EMAIL_LIVE_ENABLED=false`, `ACTION_EXECUTION_MODE=dry_run`) — zero real emails are sent by default.

---

## For Member 1 (Next.js Frontend — Status Tags & Outbox)
- **Proposal Status Tags**: Render distinct tags for `pending`, `approved`, `rejected`, `executed`, `failed`, `expired`, `cancelled`.
- **Execution Mode Label**: Check `proposal.execution_result.mode`:
  - `"email_recorded_not_sent"`: Show **"Recorded in Outbox (Not Sent)"** — NEVER display as "Email Sent".
  - `"email_sent_smtp"`: Show **"Sent via SMTP"**.
- **Outbox View (`GET /api/email-outbox` & `/{outbox_id}`)**: Available to `owner`/`admin` only (`viewer` gets `403`). List view returns masked recipients (`j***@example.com`); detail view shows full `to_email`, `subject`, `body`, and `error_code`.

## For Member 4 (LangGraph Pipeline & Agents)
- **Draft Format Unchanged**: Continue emitting `action_type: "invoice_reminder_email"` with `{invoice_id, to_email, subject, body}`.
- **Recipient Binding**: `to_email` is re-verified against `customers.email` both at intake and again at execution time (`RECIPIENT_MISMATCH` if customer email changed).
- **URL & Sanitization**: Control characters are stripped and URLs in `body` are replaced with `[link removed]` unless their host is in `EMAIL_ALLOWED_LINK_DOMAINS`.

---

## 1. Two-Key Switch & Allowlist

Real SMTP delivery occurs **ONLY** when all three are true:
1. `ACTION_EXECUTION_MODE=live`
2. `EMAIL_LIVE_ENABLED=true`
3. `EMAIL_PROVIDER=smtp`

Otherwise `EmailReminderExecutor` uses `OutboxProvider` (`mode="email_recorded_not_sent"`).
When `EMAIL_ALLOWED_RECIPIENTS` is set (or when `ENVIRONMENT != production` in live mode), any non-matching recipient is recorded as `status="suppressed"` (`RECIPIENT_NOT_ALLOWED`).

---

## 2. At-Most-Once Outbox-Claim Sequence

```mermaid
sequenceDiagram
    participant API as POST /execute
    participant DB as PostgreSQL
    participant Prov as EmailProvider (Outbox/SMTP)

    API->>DB: TX1: SELECT FOR UPDATE proposal, verify hash/entity/limits
    API->>DB: TX1: INSERT email_outbox (status='sending', UNIQUE proposal_id) + COMMIT
    Note over DB: Row lock released before network I/O
    API->>Prov: send(PreparedEmail)
    Prov-->>API: SendResult (sent | failed | unknown)
    API->>DB: TX2: Lock proposal & outbox -> finalize status + audit_events + COMMIT
```

- **Crash Recovery**: If the process crashes between TX1 and TX2, `email_outbox` remains `'sending'` and a second `execute` returns `409 EXECUTION_IN_PROGRESS` (never auto-resends). Run `python backend/scripts/reconcile_email_outbox.py --yes` to mark stale rows (>10 min) as `'unknown'`.
- **No Automatic Retries**: `'failed'` or `'unknown'` (`DELIVERY_UNKNOWN`) proposals are terminal; create a new proposal if a retry is desired.

---

## 3. Limits, Privacy & Retention
- **Limits**: `EMAIL_MAX_PER_BUSINESS_PER_DAY=20`, `EMAIL_INVOICE_COOLDOWN_DAYS=3`, `EMAIL_MAX_PER_CUSTOMER_PER_DAY=3` (`EMAIL_LIMIT_REACHED` / `EMAIL_COOLDOWN`).
- **Privacy**: `audit_events` and logs NEVER store `to_email`, `subject`, `body`, or SMTP credentials.
- **Retention**: `python backend/scripts/purge_email_outbox.py --yes` (`EMAIL_OUTBOX_RETENTION_DAYS=90`).

---

## 4. Before Going Live Checklist
- [ ] Configure `SPF`, `DKIM`, and `DMARC` DNS records for `EMAIL_FROM` domain.
- [ ] Test end-to-end with a sandbox inbox (e.g., Mailtrap) and `EMAIL_ALLOWED_RECIPIENTS`.
- [ ] Implement customer unsubscribe / opt-out preference check (known gap before production).
- [ ] Confirm legal/consent notice for automated payment reminders.
