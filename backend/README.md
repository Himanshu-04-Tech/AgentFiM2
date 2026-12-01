# AgentFi Backend Service (Member 2)

Welcome to the backend core of **AgentFi**, an AI-powered multi-agent finance operations platform for SMEs. This service is built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, and connects to a managed **Supabase PostgreSQL** database.

---

## Architecture Principles

1. **Deterministic Financial Truth**: Financial operations, calculations, invoices, and accounting balances are managed deterministically by backend services and database constraints—never hallucinated by an LLM.
2. **Mandatory Tenant Isolation**: Multi-tenancy is strictly enforced. Every business domain record references `business_id`, and every query in the service layer filters by `business_id` extracted from the cryptographically verified JWT.
3. **Database Privacy**: Only this backend service accesses PostgreSQL directly. The Next.js frontend (Member 1), Finance Engine (Member 3), and LangGraph Agents (Member 4) interact exclusively through authenticated REST APIs or structured Pydantic DTOs.
4. **Supabase Client Key Isolation**: The backend uses standard PostgreSQL connection strings via `psycopg` (v3). No client `anon` or `service_role` keys are ever used or committed.

---

## Folder Map

```
backend/
├── main.py                  # FastAPI application entrypoint, CORS, and lifecycle
├── api/
│   ├── router.py            # Aggregates sub-routers under /api
│   ├── health.py            # Liveness (/health) and Supabase connectivity (/health/db)
│   ├── auth.py              # Auth endpoints (/auth/register, /auth/login, /auth/me)
│   └── deps.py              # Dependencies: get_db, get_current_user, get_current_business_id, require_role
├── auth/
│   ├── security.py          # Bcrypt hashing and JWT encode/decode routines
│   └── schemas.py           # Pydantic schemas (Token, TokenPayload, LoginRequest, RegisterRequest)
├── core/
│   ├── config.py            # Environment settings and production security guards
│   └── logging.py           # Structured logging configuration
├── database/
│   └── session.py           # SQLAlchemy 2.0 engine, SessionLocal, Base, get_db generator
├── models/                  # SQLAlchemy ORM models (empty skeleton, implemented on Day 2)
├── schemas/                 # Domain Pydantic schemas (Day 2)
├── services/                # Business logic and tenant isolation layer (Day 2)
├── integrations/            # External mock banking and email adapters (Day 3+)
├── alembic/                 # Migration environment wired to Base.metadata and settings.DATABASE_URL
├── alembic.ini              # Alembic migration configuration
├── requirements.txt         # Pinned backend dependencies
└── README.md                # This setup guide
```

---

## 1. Prerequisites

- Python 3.12 (Recommended standard for AgentFi)
- A [Supabase](https://supabase.com) account (Free Tier is fully supported)
- Git

---

## 2. Virtual Environment & Dependencies Setup

From the repository root:

```bash
# Create a virtual environment with Python 3.12 inside backend/ (git-ignored)
py -3.12 -m venv backend/.venv
# (or: python -m venv backend/.venv if 3.12 is default)

# Activate the virtual environment
# Windows (PowerShell):
backend\.venv\Scripts\Activate.ps1
# Windows (CMD):
backend\.venv\Scripts\activate.bat
# macOS / Linux:
source backend/.venv/bin/activate

# Upgrade pip and install pinned backend dependencies
pip install --upgrade pip
pip install -r backend/requirements.txt
```

---

## 3. Supabase Database Setup

### Step A: Obtain Session Pooler Connection String
1. Log in to your [Supabase Dashboard](https://supabase.com/dashboard) and open your AgentFi project.
2. Click the **Connect** button in the top navigation bar (or navigate to **Project Settings** -> **Database**).
3. Select the **Connection string** tab, then choose **URI**.
4. Choose the **Session pooler** mode (Port `5432`).
   - *Why?* The session pooler is IPv4-compatible (direct connections on `db.<ref>.supabase.co:5432` are IPv6-only and may fail on standard ISP networks) and fully supports prepared statements and Alembic migrations.

### Step B: URL-Encode Your Database Password
If your Supabase database password contains special characters (e.g. `@`, `#`, `$`, `%`, `+`, `/`), you **MUST** URL-encode it before placing it in the connection string:
- In Python:
  ```bash
  python -c "import urllib.parse; print(urllib.parse.quote_plus('YourP@ssw0rd!'))"
  ```
- Example: `P@ss#123` becomes `P%40ss%23123`.

### Step C: Configure `.env`
Copy the template if you haven't already:
```bash
cp .env.example .env
```
Update `DATABASE_URL` in `.env`:
```env
DATABASE_URL=postgresql+psycopg://postgres.<your-project-ref>:<URL_ENCODED_PASSWORD>@<region>.pooler.supabase.com:5432/postgres
USE_TRANSACTION_POOLER=false
JWT_SECRET_KEY=generate_a_random_64_character_hex_or_alphanumeric_secret_here
ENVIRONMENT=local
DEBUG=true
```

To generate a secure JWT secret:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

---

## 4. Running the Development Server

From the project root:

```bash
uvicorn backend.main:app --reload --port 8000
```

- **Interactive API Documentation (Swagger UI)**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **Alternative ReDoc UI**: [http://localhost:8000/redoc](http://localhost:8000/redoc)
- **Root Health Check**: [http://localhost:8000/api/health](http://localhost:8000/api/health)
- **Supabase DB Health Check**: [http://localhost:8000/api/health/db](http://localhost:8000/api/health/db)

---

## 5. Database Migrations (Alembic)

Alembic manages all schema changes as code. Never make manual table modifications in the Supabase Table Editor.

```bash
# Apply migrations to your Supabase PostgreSQL database
alembic -c backend/alembic.ini upgrade head

# Rollback migrations (e.g. to base or specific revision)
alembic -c backend/alembic.ini downgrade base

# Check current revision status against database
alembic -c backend/alembic.ini current

# Inspect latest available heads
alembic -c backend/alembic.ini heads

# Generate a new autogenerated migration after updating backend/models/
alembic -c backend/alembic.ini revision --autogenerate -m "describe_changes"
```

---

## 6. Demo Seed Script (Smoke-Testing Only)

To populate an idempotent demo dataset (1 business, 1 owner user, 2 accounts, 3 customers, 3 vendors, 10 transactions, 5 invoices, 8 expenses):

```bash
# Optional: Set custom password for demo user (default: DemoSecurePassword123!)
export DEMO_USER_PASSWORD="YourSecurePassword123!"

# Run seed script
python backend/scripts/seed_demo.py
```

*Note: Real SME financial datasets are ingested via Member 3's ETL pipeline.*

---

## 7. Running Tests

Run the test suite from the repository root:

```bash
# Run all unit tests (does not require a live Supabase database)
python -m pytest tests/test_backend_health.py tests/test_backend_security.py tests/test_backend_auth.py tests/test_backend_schema.py tests/test_backend_import_unit.py tests/test_backend_query_unit.py

# Run live database integration tests against Supabase (requires valid DATABASE_URL in .env)
python -m pytest tests/test_backend_auth.py tests/test_backend_schema.py tests/test_backend_import_integration.py tests/test_backend_read_integration.py -m integration
```

---

## 8. CSV Ingestion & Import API (Day 3)

The backend provides authenticated CSV ingestion with automatic header alias resolution, strict type validation, row-level error audit logs, and deduplication against the canonical schema.

### Step A: Authenticate & Obtain JWT
```bash
# Login as an owner or admin
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "demo.owner@sampletraders.com", "password": "DemoSecurePassword123!"}' \
  | jq -r .access_token)
```

### Step B: Download CSV Template
```bash
# Download template CSV with standard headers
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/api/imports/templates/transactions?format=csv \
  -o transactions_template.csv
```

### Step C: Upload & Ingest CSV File
```bash
# Upload a bank transactions export
curl -X POST http://localhost:8000/api/imports \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@transactions_template.csv" \
  -F "import_type=transactions" \
  -F "source_dataset=bank_hdfc" \
  -F "on_error=skip"
```

### Step D: Inspect Status & Row Errors
```bash
# Inspect batch summary
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/api/imports/<batch_id> | jq .

# Inspect paginated row-level errors
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/api/imports/<batch_id>/errors | jq .
```

---

## 9. Core Financial Read APIs & Lookups (Day 4)

Exposes paginated, filterable, sortable, tenant-scoped read endpoints for transactions, invoices, expenses, UI dropdowns, and an internal programmatic data access layer for Members 3 & 4.

### REST Endpoints
- `GET /api/transactions`: Filter by date range, type (`inflow`/`outflow`), category, amount, counterparty, search `q`, dataset. Includes optional aggregate totals (`include_totals=true`).
- `GET /api/transactions/{id}`: Tenant-scoped detail lookup (404 on cross-tenant access).
- `GET /api/invoices`: Enriched with `customer_name` and `outstanding_amount`. Filter by status, customer, date range, overdue, unpaid, search `q`.
- `GET /api/invoices/{id}`: Tenant-scoped detail lookup.
- `GET /api/expenses`: Enriched with `vendor_name`. Filter by date, category, vendor, payment method, recurring flag, amount, search `q`. Optional totals.
- `GET /api/expenses/{id}`: Tenant-scoped detail lookup.
- `GET /api/accounts`: Active account dropdown lookup.
- `GET /api/customers?q=`: Customer dropdown lookup with search.
- `GET /api/vendors?q=`: Vendor dropdown lookup with search.
- `GET /api/categories?kind=transaction|expense`: Distinct populated categories.
- `GET /api/meta/data-range`: Min/max dates and record counts for dashboard bounds.

### Internal Read Layer (for Finance Engine & Agents)
Members 3 & 4 can query the database directly in Python without HTTP calls using:
```python
from backend.services.read_api import fetch_transactions, fetch_invoices, fetch_expenses

# Scoped to business_id, type-safe, returns canonical Pydantic models (max 100k rows)
txns = fetch_transactions(db=session, business_id=biz_uuid, start_date=d1, end_date=d2)
```
See [docs/data-access-for-finance-tools.md](../docs/data-access-for-finance-tools.md) for full details.

### Export OpenAPI Schema
```bash
python backend/scripts/export_openapi.py
# Schema written to docs/openapi.json
```

---

## 10. Financial Summary API & Engine Adapter (Day 5)

Exposes the business financial summary endpoint backed by Member 3's deterministic Finance Engine via an extensible provider adapter.

### REST Endpoints
- `GET /api/businesses/{business_id}/financial-summary`: Primary endpoint. Enforces tenant matching against JWT (403 if mismatch). Returns headline KPIs (`total_inflow`, `total_outflow`, `net_cash_flow`, `total_expenses`), cash balances, receivables aging, top 5 expense categories, and preceding period comparisons.
- `GET /api/financial-summary`: Convenience alias using the token's `business_id`.

### Configuration Settings
- `FINANCE_ENGINE_MODE`: `auto` (default), `engine` (enforces Member 3's engine), or `interim` (fallback backend SQL aggregates).
- `FINANCE_ENGINE_TIMEOUT_SECONDS`: Request timeout guard (default `20.0`).

### Running Day 5 Tests
```bash
# Run unit tests (no DB required)
python -m pytest tests/test_backend_summary_unit.py

# Run live integration tests against Supabase
python -m pytest tests/test_backend_summary_integration.py -m integration
```

---

## 11. API Contract Freeze & Strict Tenant Isolation (Day 6)

Guarantees contract stability (`v1.0.0`) for Member 1 (Next.js Frontend) and Members 3 & 4 (Finance Engine & Agents) with automated breaking change guards and end-to-end multi-tenant isolation proofs.

### Contract Guard
Checks live OpenAPI schemas against `docs/openapi.frozen.json`:
```bash
# Verify no breaking changes (exit code 1 if broken)
python backend/scripts/check_contract.py

# Deliberately update frozen specification (requires team consensus + version bump)
python backend/scripts/check_contract.py --update
```

### Security & Tenant Isolation Tests
```bash
# 1. Verify Contract Guard in CI
python -m pytest tests/contract/test_api_contract.py

# 2. Verify all routes enforce authentication (401 on unauthenticated access)
python -m pytest tests/security/test_route_inventory.py

# 3. Static AST scan to ensure all queries use scoped() or business_id
python -m pytest tests/security/test_scoping_guard.py

# 4. Cross-tenant matrix, token tampering, and RBAC tests (against Supabase)
python -m pytest tests/security/test_tenant_isolation_matrix.py -m integration

# 5. Database catalog audit: RLS on all tables and indexed business_id
python -m pytest tests/security/test_database_rls_and_indexes.py -m integration
```

### Key Documentation
- [docs/api-contract-inventory.md](../docs/api-contract-inventory.md): Complete catalog of STABLE, ALIAS, and INTERNAL endpoints.
- [docs/tenant-isolation.md](../docs/tenant-isolation.md): Multi-tenant architecture, defense-in-depth layers, and isolation proofs.
- [docs/tool-contracts.md](../docs/tool-contracts.md): Tool parameters, server-injected `ToolContext`, and teammate mismatch action items.
- [docs/CHANGELOG-API.md](../docs/CHANGELOG-API.md): API contract version history and team governance policy.
- [docs/day6-api-freeze-announcement.md](../docs/day6-api-freeze-announcement.md): Team sync pack and confirmation checklist.

---

## 12. Performance & Data Integrity Verification (Day 7)

Provides deterministic synthetic fixture loading, read-only SQL invariant checking, async endpoint benchmarking, and N+1/timing regression guards.

### Fixture Loader (Isolated `PERF` Businesses Only)
```bash
# Load medium profile (50k transactions, 5k invoices, 20k expenses)
python backend/scripts/load_fixtures.py --profile medium --seed 42

# Safely remove ONLY the two dedicated PERF test businesses
python backend/scripts/load_fixtures.py --cleanup --yes
```

### Data Integrity Check (Read-Only)
```bash
# Run all 13 invariants across the whole database (exit 1 on FAIL)
python backend/scripts/integrity_check.py
```

### Endpoint Benchmark
```bash
# Start uvicorn locally, then benchmark concurrency=1, 10, and pool stress=30
python backend/scripts/bench_endpoints.py --n 15 --warmup 3
```

### Regression Tests
```bash
python -m pytest tests/test_backend_integrity_integration.py tests/test_backend_perf_regression_integration.py -m integration
```

---

## 13. Chat Orchestration & Cost Guards (Day 8)

Connects `POST /api/chat` to Member 4's LangGraph pipeline (`graph.workflow.run_chat_query`) with strict tenant isolation, bounded concurrency, rate/daily limits, and safe 7-field fallbacks.

### Configuration Settings (`.env`)
- `CHAT_TIMEOUT_SECONDS=60`: Max execution time before returning a safe HTTP 200 timeout fallback.
- `CHAT_MAX_CONCURRENCY=4` / `CHAT_QUEUE_WAIT_SECONDS=5`: Bounded thread pool and semaphore.
- `CHAT_RATE_LIMIT_PER_MINUTE=20`: In-memory per-user sliding window (`429 CHAT_RATE_LIMITED` + `Retry-After`).
- `CHAT_DAILY_LIMIT_PER_BUSINESS=200`: Per-business 24h cap via `audit_events` (`429 CHAT_DAILY_LIMIT`).
- `CHAT_HISTORY_MAX_TURNS=10` / `CHAT_HISTORY_MAX_CHARS=12000`: Server-side history trimming.

### Smoke Script & Live-LLM Tests (Cost Warning)
> **COST WARNING**: Default `pytest` runs NEVER call OpenAI. Passing `--live` or `RUN_LIVE_LLM=1` executes real LLM calls and spends OpenAI credits.

```bash
# Run offline/fake smoke check (0 OpenAI credits)
python backend/scripts/smoke_chat_e2e.py
python backend/scripts/smoke_chat_e2e.py --cleanup --yes

# Opt-in live LLM smoke check (max 5 calls)
python backend/scripts/smoke_chat_e2e.py --live --max-calls 5
python backend/scripts/smoke_chat_e2e.py --cleanup --yes

# Run chat unit & integration suites
python -m pytest tests/test_backend_chat_unit.py tests/test_backend_chat_integration.py
```

---

## 14. Persisted Conversations & Retention (Day 9)

Server-side multi-turn conversation persistence (`conversations` + `conversation_messages`, migration `0004_conversations`) with user-private scoping (`(business_id, user_id)`), `SELECT ... FOR UPDATE` turn locking, and `X-Conversation-Id` header propagation.

### Additional Configuration Settings (`.env`)
- `CHAT_MAX_MESSAGES_PER_CONVERSATION=200`: Maximum persisted messages per conversation (`409 CONVERSATION_FULL`).
- `CHAT_RETENTION_DAYS=30`: Retention window used by the purge job.

### Retention Purge & Conversation Smoke Scripts
```bash
# Dry-run retention purge (prints eligible count only)
python backend/scripts/purge_old_conversations.py --dry-run

# Execute retention purge
python backend/scripts/purge_old_conversations.py --yes

# Run offline/fake multi-turn conversation E2E smoke check (0 OpenAI credits)
python backend/scripts/smoke_conversation_e2e.py
python backend/scripts/smoke_conversation_e2e.py --cleanup --yes

# Run conversation unit & integration suites
python -m pytest tests/test_backend_conversation_unit.py tests/test_backend_conversation_integration.py
```

---

## 15. Action Proposals, Dry-Run Execution & Audit Log (Day 10)

Human-in-the-Loop approval workflow (`action_proposals` table, migration `0005_action_proposals`) with strict payload/evidence verification, `SELECT ... FOR UPDATE` concurrency safety, atomic `audit_events` logging, and `DryRunExecutor` by default.

### Configuration Settings (`.env`)
- `ACTION_EXECUTION_MODE=dry_run`: Default safe mode (`dry_run` | `live`). Live mode returns `501 EXECUTOR_NOT_CONFIGURED` unless an adapter is registered.
- `ACTION_PROPOSAL_TTL_DAYS=7`: Expiration window for pending proposals.
- `ACTION_MAX_PENDING_PER_BUSINESS=100`: Per-business pending proposal cap.
- `ACTION_MAX_DRAFTS_PER_CALL=5`: Max drafts accepted per chat turn.
- `ACTION_ALLOWED_AGENTS`: Allowlisted agent names permitted to create proposals.

### Demo Seed, Expiry & Tests
```bash
# Idempotently seed 5 demo proposals for DEMO - Sample Traders
python backend/scripts/seed_demo_proposals.py

# Dry-run stale proposal expiry (default) and apply (--yes)
python backend/scripts/expire_stale_proposals.py --dry-run
python backend/scripts/expire_stale_proposals.py --yes

# Run Day 10 unit & integration suites
python -m pytest tests/test_backend_proposal_unit.py tests/test_backend_proposal_integration.py
```

---

## 16. Mock Bank Integration & Email Outbox Adapter (Day 11)

Deterministic mock bank feed synchronization (`POST /api/integrations/mock-bank/sync`) through `ImportService` + `data/processed/<business_id>/`, and approval-gated `EmailReminderExecutor` with at-most-once `email_outbox` persistence.

### Configuration Settings (`.env`)
- `MOCK_BANK_ENABLED=true`, `MOCK_BANK_MAX_WINDOW_DAYS=90`, `MOCK_BANK_MAX_ROWS_PER_SYNC=5000`
- `EMAIL_PROVIDER=outbox` (`outbox` | `smtp`), `EMAIL_LIVE_ENABLED=false` (two-key switch requires `ACTION_EXECUTION_MODE=live` + `EMAIL_LIVE_ENABLED=true` + `EMAIL_PROVIDER=smtp`)
- `EMAIL_ALLOWED_RECIPIENTS` (comma-separated addresses or `@domains`), `EMAIL_MAX_PER_BUSINESS_PER_DAY=20`, `EMAIL_INVOICE_COOLDOWN_DAYS=3`, `EMAIL_MAX_PER_CUSTOMER_PER_DAY=3`

### Scripts & HITL E2E Verification
> **COST WARNING**: `smoke_hitl_e2e.py` runs in safe offline fake mode by default (`0` OpenAI credits). Passing `--live` calls the real LangGraph workflow and spends OpenAI credits.

```bash
# Reconcile stale 'sending' outbox rows (>10m) and purge old outbox rows
python backend/scripts/reconcile_email_outbox.py --dry-run
python backend/scripts/purge_email_outbox.py --dry-run

# Offline HITL E2E smoke test + cleanup
python backend/scripts/smoke_hitl_e2e.py
python backend/scripts/smoke_hitl_e2e.py --cleanup --yes

# Run Day 11 unit & integration suites
python -m pytest tests/test_backend_day11_unit.py tests/test_backend_day11_integration.py
```










