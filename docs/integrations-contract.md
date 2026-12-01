# AgentFi Integrations Contract — Mock Bank Sync (Day 11)

> **Status**: Implemented (Migration `0006_integrations_and_outbox`, additive API v1.4.0).

---

## For Member 1 (Next.js Frontend)
- **Sync Bank Button (`POST /api/integrations/mock-bank/sync`)**: Visible to `owner` and `admin` only (`viewer` receives `403`). Show loading spinner while syncing, handle `409 SYNC_IN_PROGRESS` cleanly, and display `totals` (`fetched`, `inserted`, `duplicates`, `errors`) from `SyncResult`.
- **Status Badge (`GET /api/integrations/status`)**: Poll/fetch on page load for any role to show `status`, `last_synced_at`, `account_count`, and `last_error_code`.

## For Member 3 (Finance Engine & Canonical Validation)
- **Pipeline Reuse**: `bank_sync_service.sync_mock_bank` maps mock bank rows to canonical CSV and calls `ImportService.process_import(..., source_dataset="mock_bank", on_error_mode="skip")` followed by `sync_processed_transactions(...)`, so both PostgreSQL and `data/processed/<business_id>/` stay consistent.
- **Interim Category Map**: `backend/integrations/mock_bank/adapter.py` contains `INTERIM_KEYWORD_CATEGORY_MAP` in one place (unknown narratives map to `""`). Owned by M3's canonical rules.
- **Fault Injection Check**: Pass `{"inject_faults": true}` when `ENVIRONMENT=local` to verify malformed rows land in `import_row_errors` while valid rows still insert. Ignored in non-`local` environments.

---

## 1. Endpoints

### `POST /api/integrations/mock-bank/sync` *(also hidden alias `POST /integrations/mock-bank/sync`)*
- **Auth**: `owner` / `admin` only (`403` for `viewer`).
- **Request Body** (`extra="forbid"`, all fields optional):
  ```json
  { "days_back": 30, "inject_faults": false }
  ```
  *(Or `{ "date_from": "2026-11-01", "date_to": "2026-11-07" }`. Default when omitted: day after `cursor.last_synced_date` up to today in business timezone, or last 30 days on first sync. Max window: `MOCK_BANK_MAX_WINDOW_DAYS=90`, max rows: `MOCK_BANK_MAX_ROWS_PER_SYNC=5000`.)*
- **Response (`200 OK`)**:
  ```json
  {
    "batch_id": "uuid",
    "provider": "mock_bank",
    "window": { "date_from": "2026-11-01", "date_to": "2026-11-05" },
    "status": "completed",
    "accounts": [
      { "id": "uuid", "name": "Mock Bank - Operating (...4012)", "fetched": 10, "inserted": 10, "duplicates": 0, "errors": 0 }
    ],
    "totals": { "fetched": 20, "inserted": 20, "duplicates": 0, "errors": 0 },
    "processed_files_written": true,
    "warnings": []
  }
  ```

### `GET /api/integrations/status`
- **Auth**: Any authenticated role.
- **Response (`200 OK`)**: List of `IntegrationStatusRead` (`provider`, `status`, `last_synced_at`, `last_batch_id`, `account_count`, `last_error_code`).

---

## 2. Idempotency, Locking & Error Codes
- **Deterministic Feed & Dedup**: Seeded from `(business_id, account_key, date)`; `source_record_id = mockbank:<account_id>:<bank_txn_id>`. Re-syncing the same window returns `status: "no_new_transactions"`, `inserted: 0`.
- **Concurrency**: Protected by PostgreSQL per-business advisory lock (`409 SYNC_IN_PROGRESS`).
- **Error Codes**: `403 FORBIDDEN`, `409 SYNC_IN_PROGRESS`, `422 WINDOW_TOO_LARGE`, `422 ROW_LIMIT_EXCEEDED`, `503 MOCK_BANK_DISABLED`.
