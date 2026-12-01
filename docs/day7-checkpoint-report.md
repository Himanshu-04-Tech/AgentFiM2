# Day 7 Weekly Checkpoint Report (Backend & Database)

**To**: Team AgentFi (M1 Frontend, M2 Backend, M3 Finance Engine, M4 LangGraph Agents)  
**Date**: 2026-11-28  
**Branch**: `feat/backend-day7-perf-integrity`  

---

## 1. What Was Verified Today

1. **Synthetic Load & Idempotency (`backend/scripts/load_fixtures.py`)**:
   - Loaded `--profile medium` (`50,000` transactions, `5,000` invoices, `20,000` expenses, `5` accounts, `200` customers, `100` vendors) into isolated `PERF - Load Test` (`11111111-1111-4111-8111-111111111111`), plus `small` profile into `PERF - Other Tenant` (`22222222-2222-4222-8222-222222222222`).
   - Bulk throughput: `~1,500 – 1,612 rows/sec`. Re-running inserted **0 duplicate rows** (`ON CONFLICT DO NOTHING` on provenance unique indexes).
2. **Data Integrity Invariants (`backend/scripts/integrity_check.py` + `tests/test_backend_integrity_integration.py`)**:
   - All **13 SQL invariants** passed on both `PERF` and the whole database (`0` orphan `business_id`s, `0` cross-tenant FKs, `0` negative amounts, `0` provenance duplicates, `0` missing RLS/PKs).
   - Check #10 (`Account balance vs tx sum`) reported `WARN` (expected: bulk CSV imports do not auto-recompute `accounts.current_balance`; M3's engine computes balances from `opening_balance + sum(tx)`).
   - Negative rollback tests proved `integrity_check.py` actively catches cross-tenant FKs and outlier dates, while PostgreSQL `CHECK` constraints already block `due_date < invoice_date`.
3. **Concurrent Imports & DB vs Processed Files**:
   - **Concurrent Imports (`test_concurrent_csv_imports_same_and_different_businesses`)**: 6 simultaneous `POST /api/imports` requests (3 same business, 3 different businesses) all returned `201` with `0` lost rows and `0` duplicates.
   - **Processed-Files Consistency**: `processed_store`, `check_data_consistency.py`, `rebuild_processed_from_db.py`, `POST /api/chat`, and `audit_events` are **not yet merged to `main`**, so file-consistency and chat benchmark items were skipped on this branch.
4. **Query Performance & Pool Stress (`docs/performance-baseline.md`)**:
   - PostgreSQL queries are fast (`0.10 ms – 8.9 ms` for indexed reads/counts; `47.1 ms` for `OFFSET 40000`).
   - **0 errors** at `concurrency=1`, `concurrency=10`, and `30` concurrent pool stress requests (`pool_size=5, max_overflow=5`).
   - **Primary Bottleneck**: `GET /api/financial-summary` takes **5.1s** (`last_30_days`), **21.4s** (`this_fy`), and **57.4s** (`24m`) because `RealEngineSummaryProvider` loads all 75k rows into M3 Pydantic models without date filtering.

---

## 2. Open Risks

1. **Cross-Tenant FK Risk at DB Level**: PostgreSQL FKs (`invoices.customer_id`, `transactions.account_id`, `expenses.vendor_id`) reference `id` alone rather than composite `(business_id, id)`. Application service-layer scoping prevents this today, but raw SQL or bugs could insert cross-tenant FKs. *(Proposed fix for Day 8: composite FKs or service-layer validation — awaiting team decision).*
2. **`financial-summary` Latency on Large Tenants**: At 50k+ transactions, `RealEngineSummaryProvider` exceeds the 1.5s target (`5.1s – 57.4s`). Needs date-windowed DB filtering in `finance_engine_adapter.py`.
3. **IPv6-Only Direct Supabase Host**: `db.<ref>.supabase.co` is IPv6-only and fails on IPv4-only networks; always use the IPv4-compatible **Session Pooler** (`aws-0-ap-south-1.pooler.supabase.com:5432`) in `.env`.

---

## 3. What Each Teammate Should Know

- **Member 1 (Frontend)**:
  - Keep default page size at `limit=50` (avoid `limit=100` unnecessarily and avoid deep `offset` jumps without filters).
  - Debounce `q` search inputs (`300ms+`) so users don't fire `ILIKE` queries on every keystroke.
  - Expect `GET /api/financial-summary` to take several seconds on large tenants until date-windowed hydration is added; show a loading skeleton.
- **Member 3 (Finance Engine)**:
  - `accounts.current_balance` is **not** auto-updated on CSV import (`WARN` in check #10); continue deriving cash balance from `opening_balance + sum(transactions)`.
  - Zero negative/invalid amounts or inverted invoice dates exist in DB (`CHECK` constraints enforce them).
- **Member 4 (LangGraph Agents)**:
  - `POST /api/chat` and `processed_store` are not yet on `main`. When integrating, expect `GET /api/financial-summary` / `RealEngineSummaryProvider` to be slow on >50k-row tenants unless scoped to the requested period window.

---

## 4. Open "Contracts to Confirm" Before Day 8–9

- [ ] **M1 / M4**: Confirm `POST /api/chat` request/response schema (conversation `session_id` / context handling across turns, streaming vs full JSON response).
- [ ] **M1 / M4**: Confirm which structured output fields from agents (`FinancialSummary`, `OverdueInvoice`, `ActionProposal`) are rendered in the UI.
- [ ] **M2 / M3**: Confirm whether `RealEngineSummaryProvider` can filter transactions/expenses by `[date_from, date_to]` before hydrating M3 models (for `5s -> <500ms` speedup) without affecting `opening_balance` / cash balance math.
- [ ] **M2**: Confirm whether to add composite `(business_id, id)` foreign keys in a Day 8 migration to enforce cross-tenant FK prevention at the PostgreSQL level.
