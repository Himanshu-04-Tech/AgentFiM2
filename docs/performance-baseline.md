# AgentFi Database & API Performance Baseline (Day 7)

This document records the Day 7 performance benchmark, `EXPLAIN (ANALYZE, BUFFERS)` query plans, connection pool stress behavior, and optimization recommendations under realistic loaded fixtures.

---

## 1. Test Environment & Baseline Network RTT

- **PostgreSQL Version**: `17.6` (Supabase Managed PostgreSQL)
- **Pooler Host / Region**: `aws-0-ap-south-1.pooler.supabase.com:5432` (Supabase Session Pooler, Mumbai `ap-south-1`)
- **SQLAlchemy Pool Settings**: `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `DB_POOL_RECYCLE=1800` (`pool_pre_ping=True`)
- **`pg_stat_statements`**: Installed (`v1.11`)
- **Baseline Network Round-Trip (`SELECT 1` x 20 runs)**:
  - `min = 9.56 ms` | **`p50 = 15.88 ms`** | **`p95 = 32.19 ms`** | `max = 34.39 ms`

---

## 2. Fixture Profile Loaded (`--profile medium`, `--seed 42`)

- **Primary Test Tenant (`PERF - Load Test`)**:
  - `50,000` transactions, `5,000` invoices, `20,000` expenses
  - `5` accounts, `200` customers, `100` vendors (spread across 24 months)
  - Bulk load throughput: `~1,498 – 1,612 rows/sec` (idempotent re-run: `0` duplicates inserted)
- **Secondary Isolation Tenant (`PERF - Other Tenant`)**:
  - `2,000` transactions, `300` invoices, `800` expenses
- **Database Size**: `1.88 MB` baseline -> `~25 MB` after medium profile (well within Supabase 500 MB free-tier limit).

---

## 3. Endpoint Benchmark Results (Server-Side `Server-Timing` ms)

> **Note**: Server-side timings include PostgreSQL round-trip(s) from the local FastAPI process to Supabase `ap-south-1` (`p50=15.88ms`, `p95=32.19ms` per SQL query; list endpoints execute 2 SQL queries: `COUNT(*)` + `SELECT`).

### 3.1 Concurrency = 1 (`N=10`, `warmup=2`; `summary` `N=3`, `warmup=1`)

| Scenario | Err | Min (ms) | p50 (ms) | p95 (ms) | Max (ms) | Target (ms) | Verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| `tx: default` | 0 | 82.8 | 98.1 | 147.1 | 147.1 | 150 | **PASS** |
| `tx: date range (12m)` | 0 | 89.6 | 112.2 | 319.4 | 319.4 | 150 | **FAIL** *(network jitter; SQL=0.10ms)* |
| `tx: type=outflow` | 0 | 83.7 | 135.3 | 1974.1 | 1974.1 | 150 | **FAIL** *(single pooler tail spike; p50=135ms)* |
| `tx: category multi` | 0 | 76.0 | 110.2 | 429.4 | 429.4 | 150 | **FAIL** *(tail spike; p50=110ms)* |
| `tx: q search` | 0 | 198.4 | 202.8 | 436.6 | 436.6 | 400 | **INVESTIGATE** |
| `tx: deep offset=40000` | 0 | 126.5 | 176.4 | 1141.8 | 1141.8 | 400 | **FAIL** *(offset scan + tail)* |
| `tx: include_totals` | 0 | 85.2 | 119.7 | 380.4 | 380.4 | 400 | **PASS** |
| `inv: default` | 0 | 64.6 | 71.2 | 86.9 | 86.9 | 150 | **PASS** |
| `inv: overdue=true` | 0 | 62.0 | 71.9 | 145.5 | 145.5 | 150 | **PASS** |
| `inv: unpaid=true` | 0 | 58.0 | 85.2 | 157.3 | 157.3 | 150 | **INVESTIGATE** |
| `inv: status multi` | 0 | 57.5 | 60.8 | 294.6 | 294.6 | 150 | **FAIL** *(tail spike; p50=60.8ms)* |
| `inv: q search` | 0 | 111.7 | 128.0 | 443.9 | 443.9 | 400 | **INVESTIGATE** |
| `exp: default` | 0 | 61.2 | 89.7 | 320.5 | 320.5 | 150 | **FAIL** *(tail spike; p50=89.7ms)* |
| `exp: category multi` | 0 | 53.8 | 63.3 | 96.2 | 96.2 | 150 | **PASS** |
| `exp: include_totals` | 0 | 74.8 | 107.3 | 392.1 | 392.1 | 400 | **PASS** |
| `lookup: accounts` | 0 | 34.0 | 52.4 | 62.3 | 62.3 | 150 | **PASS** |
| `lookup: customers` | 0 | 60.9 | 105.7 | 362.4 | 362.4 | 150 | **FAIL** *(tail spike; p50=105.7ms)* |
| `lookup: vendors` | 0 | 41.2 | 50.4 | 61.4 | 61.4 | 150 | **PASS** |
| `lookup: categories` | 0 | 41.8 | 45.6 | 305.8 | 305.8 | 150 | **FAIL** *(tail spike; p50=45.6ms)* |
| `meta: data-range` | 0 | 72.2 | 96.7 | 332.1 | 332.1 | 150 | **FAIL** *(3 sequential aggregate queries)* |
| `summary: last_30_days` | 0 | 4642.3 | 5946.4 | 5963.7 | 5963.7 | 1500 | **FAIL** *(loads all 75k rows into M3 Pydantic)* |

### 3.2 Concurrency = 10 (`N=10`, `warmup=2`)

| Scenario | Err | Min (ms) | p50 (ms) | p95 (ms) | Max (ms) | Target (ms) | Verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| `tx: default` | 0 | 117.4 | 990.5 | 1014.6 | 1014.6 | 150 | **FAIL** *(pool_size=5 queueing)* |
| `tx: date range (12m)` | 0 | 110.0 | 129.2 | 417.6 | 417.6 | 150 | **FAIL** |
| `tx: type=outflow` | 0 | 94.2 | 110.2 | 172.3 | 172.3 | 150 | **INVESTIGATE** |
| `tx: category multi` | 0 | 71.9 | 86.7 | 160.7 | 160.7 | 150 | **INVESTIGATE** |
| `tx: q search` | 0 | 434.7 | 695.4 | 720.5 | 720.5 | 400 | **FAIL** |
| `tx: deep offset=40000` | 0 | 177.3 | 296.6 | 1451.7 | 1451.7 | 400 | **FAIL** |
| `tx: include_totals` | 0 | 147.3 | 162.6 | 425.1 | 425.1 | 400 | **INVESTIGATE** |
| `inv: default` | 0 | 111.0 | 215.5 | 395.0 | 395.0 | 150 | **FAIL** |
| `inv: overdue=true` | 0 | 148.8 | 234.6 | 691.2 | 691.2 | 150 | **FAIL** |
| `inv: unpaid=true` | 0 | 117.6 | 141.3 | 235.8 | 235.8 | 150 | **FAIL** |
| `inv: status multi` | 0 | 87.2 | 106.6 | 168.8 | 168.8 | 150 | **INVESTIGATE** |
| `inv: q search` | 0 | 133.5 | 165.5 | 427.1 | 427.1 | 400 | **INVESTIGATE** |
| `exp: default` | 0 | 83.8 | 169.0 | 253.1 | 253.1 | 150 | **FAIL** |
| `exp: category multi` | 0 | 105.1 | 112.3 | 204.3 | 204.3 | 150 | **INVESTIGATE** |
| `exp: include_totals` | 0 | 113.3 | 139.6 | 196.6 | 196.6 | 400 | **PASS** |
| `lookup: accounts` | 0 | 60.0 | 69.4 | 130.8 | 130.8 | 150 | **PASS** |
| `lookup: customers` | 0 | 107.7 | 121.5 | 206.8 | 206.8 | 150 | **INVESTIGATE** |
| `lookup: vendors` | 0 | 69.9 | 91.5 | 153.4 | 153.4 | 150 | **INVESTIGATE** |
| `lookup: categories` | 0 | 57.7 | 73.9 | 371.3 | 371.3 | 150 | **FAIL** |
| `meta: data-range` | 0 | 81.2 | 105.7 | 150.0 | 150.0 | 150 | **INVESTIGATE** |

### 3.3 Extended `financial-summary` Single-Call Profiling
- `last_30_days`: `5,127.9 ms` (5.1s)
- `this_fy`: `21,411.6 ms` (21.4s)
- `24m compare=false`: `57,420.5 ms` (57.4s)
- `POST /api/chat`: Skipped (endpoint not yet merged on `main`; 0 OpenAI credits spent).

---

## 4. `EXPLAIN (ANALYZE, BUFFERS)` Highlights

All core PostgreSQL queries on 50,000+ rows are **sub-10ms** (except deep `OFFSET 40000` at 47ms) and use existing B-Tree indexes with **zero sequential scans**:

- **`tx: default (LIMIT 50)`**: `Index Scan Backward using ix_transactions_business_id_date` + `Incremental Sort` -> **`0.43 ms`** (`shared hit=86`).
- **`tx: date range (12m)`**: `Index Scan Backward using ix_transactions_business_id_date` -> **`0.10 ms`** (`shared hit=46`).
- **`tx: q search (ILIKE)`**: `Index Scan Backward using ix_transactions_business_id_date` -> **`4.07 ms`** (`shared hit=777`, `Rows Removed by Filter: 753`).
- **`tx: deep offset=40000`**: `Index Scan Backward` + `Incremental Sort` -> **`47.08 ms`** (`shared hit=39052`).
- **`inv: status multi + JOIN`**: `Index Scan using ix_invoices_business_id_status_due_date` + `Hash Left Join` -> **`2.72 ms`** (`shared hit=1534`).
- **`tx: COUNT(*) filtered`**: `Index Only Scan using ix_transactions_business_id` (`Heap Fetches: 0`) -> **`8.90 ms`** (`shared hit=42`).

### Unused Indexes (`pg_stat_user_indexes` where `idx_scan = 0`)
Low-volume/audit tables (`import_batches`, `import_row_errors`, `accounts`, `users`) and `ix_transactions_account_id_date` (824 kB) showed 0 scans during this read-heavy benchmark. **None dropped** (needed for write/import/FK paths).

---

## 5. Connection Pool Behavior

- **Stress Test (`30 concurrent GET /api/transactions` against `pool_size=5, max_overflow=5`)**:
  - **`errors = 0`**, `p50 = 216.46 ms`, `p95 = 518.04 ms`, `max = 523.70 ms`.
- **Connection Leak Check (`pg_stat_activity`)**:
  - `before = 2` connections, `after = 12` (idle pool of 10 cleanly returned; 0 stuck queries).
- **Recommended Pool Settings**:
  - **Local / Free-tier Supabase Session Pooler**: Keep `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `DB_POOL_RECYCLE=1800`, `pool_pre_ping=True`.
  - **Production Deployment**: If running multiple Gunicorn/Uvicorn workers, switch to Supabase **Transaction Pooler (port 6543)** with `USE_TRANSACTION_POOLER=True` (`prepare_threshold=None`) and `DB_POOL_SIZE=3, DB_MAX_OVERFLOW=2` per worker to stay safely below Supabase's connection ceiling.

---

## 6. Known Limits & Recommended Next Steps

1. **Critical Bottleneck — `financial-summary` 75k-row Python Hydration (`5s – 57s`)**:
   - `RealEngineSummaryProvider` currently fetches all 50k transactions + 20k expenses + 5k invoices via `read_api` without date filtering and instantiates 75k M3 Pydantic models in Python per period.
   - **Next Step**: Filter `fetch_transactions` and `fetch_expenses` by the period's `[date_from, date_to]` window (plus prior-period bounds) before hydrating M3 models, or use SQL pre-aggregation when `total_rows > 10,000`.
2. **Deep `OFFSET` Pagination (`47ms` SQL, `39,052` buffers)**:
   - Recommend adding optional cursor/keyset pagination (`after_date`, `after_id`) in a future additive minor release (do not break existing `Page[T]` contract).
3. **`pg_trgm` GIN Index for `q` Search**:
   - At 50k rows, `ILIKE` executes in `4.07 ms`. Only enable `pg_trgm` if tenant datasets exceed ~500k rows.
