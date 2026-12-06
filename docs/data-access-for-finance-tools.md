# Programmatic Data Access for Finance Engine & Agents

This document explains how **Member 3 (Finance Engine)** and **Member 4 (LangGraph Agents)** read financial records directly in Python without going through HTTP requests.

---

## 1. Overview & Location

The internal read layer is located in:
`backend.services.read_api`

It provides typed, performant, tenant-scoped query functions that execute directly against PostgreSQL via SQLAlchemy 2.0 sessions and return validated Pydantic schemas.

### Key Characteristics:
- **Tenant Isolation**: Every function requires a `business_id: uuid.UUID` parameter. Queries are strictly scoped to the tenant.
- **Safety Upper Bound**: Enforces `MAX_INTERNAL_ROWS = 100000` to prevent unbounded memory consumption or OOM. If more rows match without pagination, a `ValueError` is raised asking the caller to narrow the date window.
- **Read-Only**: Queries are purely reads and do not mutate database state.
- **Pydantic DTOs**: Results are parsed into standard canonical schemas (`TransactionRead`, `InvoiceRead`, `ExpenseRead`). All monetary fields are Python `Decimal`.

---

## 2. API Reference & Signatures

### 2.1 `fetch_transactions`

```python
from datetime import date
from typing import List, Optional
import uuid
from sqlalchemy.orm import Session
from backend.schemas.canonical import TransactionRead

def fetch_transactions(
    db: Session,
    business_id: uuid.UUID,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    account_id: Optional[uuid.UUID] = None,
    categories: Optional[List[str]] = None,
    transaction_type: Optional[str] = None,  # 'inflow' or 'outflow'
    limit: Optional[int] = None,
) -> List[TransactionRead]:
    ...
```

**Ordering**: Default ordering is `transaction_date ASC, id ASC`.

---

### 2.2 `fetch_invoices`

```python
from datetime import date
from typing import List, Optional
import uuid
from sqlalchemy.orm import Session
from backend.schemas.canonical import InvoiceRead

def fetch_invoices(
    db: Session,
    business_id: uuid.UUID,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    customer_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,  # 'draft', 'sent', 'paid', 'overdue', 'void'
    limit: Optional[int] = None,
) -> List[InvoiceRead]:
    ...
```

**Ordering**: Default ordering is `due_date ASC, id ASC`.

---

### 2.3 `fetch_expenses`

```python
from datetime import date
from typing import List, Optional
import uuid
from sqlalchemy.orm import Session
from backend.schemas.canonical import ExpenseRead

def fetch_expenses(
    db: Session,
    business_id: uuid.UUID,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    category: Optional[str] = None,
    vendor_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = None,
) -> List[ExpenseRead]:
    ...
```

**Ordering**: Default ordering is `expense_date ASC, id ASC`.

---

## 3. Usage Examples

### Example 1: Cash Flow Calculation (Member 3)

```python
from datetime import date
from decimal import Decimal
import uuid
from backend.database.session import get_db
from backend.services.read_api import fetch_transactions

def compute_monthly_net_cash_flow(business_id: uuid.UUID, year: int, month: int) -> Decimal:
    start = date(year, month, 1)
    # End of month helper
    end = date(year, month, 28) # e.g. calculated end of month

    with next(get_db()) as session:
        txns = fetch_transactions(
            db=session,
            business_id=business_id,
            start_date=start,
            end_date=end,
        )
        
        inflow = sum((t.amount for t in txns if t.transaction_type == "inflow"), Decimal("0.00"))
        outflow = sum((t.amount for t in txns if t.transaction_type == "outflow"), Decimal("0.00"))
        return inflow - outflow
```

### Example 2: Agent Tool for Outstanding Receivables (Member 4)

```python
import uuid
from decimal import Decimal
from backend.database.session import get_db
from backend.services.read_api import fetch_invoices

def get_outstanding_receivables(business_id: str) -> dict:
    biz_uuid = uuid.UUID(business_id)
    with next(get_db()) as session:
        invoices = fetch_invoices(db=session, business_id=biz_uuid)
        unpaid = [
            inv for inv in invoices 
            if inv.status not in ("paid", "void") and inv.amount_paid < inv.amount_total
        ]
        total_outstanding = sum((inv.amount_total - inv.amount_paid for inv in unpaid), Decimal("0.00"))
        return {
            "unpaid_invoice_count": len(unpaid),
            "total_outstanding_amount": str(total_outstanding),
        }
```

---

## 4. Financial Summary Engine Adapter & Provider (Day 5)

Located in:
`backend.services.finance_engine_adapter` and `backend.services.financial_summary_service`

### 4.1 Architecture
To preserve clean separation of concerns and avoid financial formula duplication:
- **`read_api`** fetches tenant-isolated records from Supabase PostgreSQL.
- **`SummaryInputs`** bundles the business, accounts, transactions, invoices, expenses, customers, and vendors in memory.
- **`FinanceSummaryProvider` (Protocol)** defines the contract `get_summary(...) -> EngineSummary`.
  - **`RealEngineSummaryProvider` (Mode A)**: Converts inputs into `finance_engine.data.FinanceData` and runs Member 3's pure calculations (`financial_summary`, `calculate_expenses`, `calculate_receivables`).
  - **`InterimSummaryProvider` (Mode C)**: Fallback provider calculating basic aggregates directly, marked with `computed_by = "interim_backend_sql"`.
- Configuration: `FINANCE_ENGINE_MODE=auto|engine|interim` (default `auto`).

### 4.2 Programmatic Usage for Member 4 Agents
Agents in `agents/` can call `get_financial_summary_service` directly without making HTTP requests:
```python
from backend.database.session import get_db
from backend.services.financial_summary_service import get_financial_summary_service

with next(get_db()) as session:
    summary = get_financial_summary_service(
        db=session,
        business_id=biz_uuid,
        period="last_30_days",
    )
    print("Inflows:", summary.kpis.total_inflow)
    print("Net Cash Flow:", summary.kpis.net_cash_flow)
    print("Cash Balance:", summary.cash.total_cash_balance)
```


---

## 5. Day 12: Data Gaps & Edge-Case Queries for Agent Tools

### 5.1 Agent tools now work for real (database) tenants
`finance_engine.data.load_business()` used to read only processed CSVs and raw/sample folders.
Logged-in tenants live in PostgreSQL under a UUID, so every agent tool call for them raised
`BusinessNotFoundError`.

`backend/services/engine_data_bridge.py` builds the engine's `FinanceData` from the database
(through `read_api`, tenant-scoped). `create_app()` registers it as a **fallback loader**:

1. `data/processed/<id>/`, then 2. `data/raw/<id>` / `data/samples/<id>` (unchanged, so `biz_001` and the fixtures behave as before), then
3. **registered fallback loaders**: the DB bridge, for UUID ids only.

No agent code changes are needed: `agents/*/finance_tools.py` work as before.
Results are cached per tenant and refreshed automatically when any row changes. The cache key is the row count plus the latest `updated_at` per table.

Mapping rules for edge cases:

| DB situation | What the engine receives |
|---|---|
| Account `opening_balance` | passed through (the engine computes cash = opening + sum of transactions) |
| `wallet` account type | `other` |
| Transaction with no account or an unknown account | first account (or a synthetic "Primary Account") |
| Transaction category | outflows only, normalised ("Office Supplies" → `supplies`, "GST" → `taxes`) |
| Invoice without a customer | stable `unknown-customer` counterparty (never a random id) |
| Invoice status | re-derived from amounts: `paid` / `partially_paid`; `overdue` kept; zero total → `paid` |
| Invalid customer/vendor email | dropped (record kept) |
| A record the engine rejects (e.g. a date before 2000) | skipped and logged; the rest still load |

### 5.2 New `read_api` functions

| Function | Use |
|---|---|
| `fetch_open_invoices(db, ctx, as_of=None, overdue_only=False, min_days_overdue=1, customer_id=None, sort_by="due_date", limit=None)` | Invoices with money still owed, whatever the stored status (`sent`, `partially_paid`, `overdue`). Returns `InvoiceListItemRead` with `customer_name` and `outstanding_amount`. `sort_by`: `due_date`, `days_overdue`, `amount_due`. Use this instead of `fetch_invoices(status="sent")`, which misses partially paid invoices. |
| `fetch_business(db, ctx)` | Business profile (currency, timezone, fiscal year start), or `None`. |
| `fetch_accounts_detail(db, ctx, is_active=None)` | Full accounts, including `opening_balance` and inactive accounts. |
| `fetch_customers_detail` / `fetch_vendors_detail` | Full rows (email, payment terms, category). |
| `fetch_data_coverage(db, ctx)` | First/last date and row count per dataset, to tell "no data yet" or "outside our data" apart from a genuine zero. |
| `fetch_expenses(..., min_amount=...)` | New filter for the `get_expense_anomalies` contract. |

### 5.3 Stricter inputs (each raises `ValueError` with a clear message)
- `limit` must be 1–100000. `limit=0` used to mean *unlimited*.
- `start_date` after `end_date` (it used to return an empty list silently).
- Unknown `transaction_type` / `status` values (a typo used to look like "no data").
- A `business_id` that is not a UUID.
- Category filters ignore case and surrounding spaces (`"software"` matches `"Software"`).

---

## 6. Calculation Accuracy Validation (Day 12)

`tests/test_backend_calculation_accuracy.py` runs the five known datasets (`biz_fx_steady`, `biz_fx_crunch`, `biz_fx_anomaly`, `biz_fx_thin`, `biz_001`) through the **backend path**. It converts each dataset into the rows PostgreSQL stores, sends them through `engine_data_bridge` → engine and through both `/financial-summary` providers, and compares the results against three independent references:

| Reference | Result |
|---|---|
| The bank's printed totals on the `biz_001` HDFC statements (Jul–Sep, Oct): debits, credits, closing balance | exact match |
| Golden snapshots (`tests/snapshots/reporting`), the agent tool wrappers for daily and monthly cadence | byte-for-byte match on all 5 × 2 |
| The engine run directly on the canonical data: 12 tools × 5 datasets, every field | exact, apart from the 2 documented gaps below |
| `RealEngineSummaryProvider` and `InterimSummaryProvider` KPIs vs the engine | exact |

### Bugs found and fixed
- **Forecast double-counted receipts on DB data (critical).** The DB has no transaction → invoice link column. As a result, invoice receipts counted both as expected collections and in the "other inflows" run rate, and `revenue_collected` was 0.
  - Effect: the cash-crunch business showed risk **low** instead of high, with a projected balance ₹2.49 lakh too high.
  - Fix: the bridge now rebuilds links from the narration and reference using the ETL's rule (`INV-1001` pattern, plus whole-token match on stored invoice numbers). It links inflows only and never guesses an unknown number.
- **Overdue label lost:** a partially paid invoice stored as `overdue` was relabelled `partially_paid`. The stored label is now kept.
- **Interim provider:** `total_outstanding` included draft and foreign-currency invoices, which the engine excludes. Category labels rendered as `Professional_Services`.

### Known gaps (the DB schema has no column, so they are asserted explicitly)
| Field | DB path gives | Why | Fix needs |
|---|---|---|---|
| `billed_net` / `billed_tax` (revenue tool) | gross amount, tax 0 | only `invoices.amount_total` is stored | an `invoices.tax_amount` column + import column (API change) |
| `incurred_unpaid` | 0 | no expense `is_paid` / `due_date` columns | `expenses.is_paid`, `expenses.due_date` (API change) |

No agent or backend endpoint reads these fields today. Agent summaries use inflows, outflows, net cash flow, cash balance and receivables, all of which are exact.
