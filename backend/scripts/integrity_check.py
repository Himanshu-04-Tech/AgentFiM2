"""
Standalone Read-Only PostgreSQL Data Integrity & Security Invariant Checker (Day 7).

Runs 13 SQL invariant checks across the entire database (or a targeted business_id),
prints PASS / WARN / FAIL per check with up to 5 sample violating IDs, and exits
with code 1 if any FAIL check is triggered.

Safe to run against any DATABASE_URL (read-only SELECTs only).
"""

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import List, Optional, Tuple
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from backend.database.session import SessionLocal


@dataclass
class CheckResult:
    name: str
    status: str  # "PASS", "WARN", "FAIL"
    count: int
    samples: List[str]
    note: str = ""


def _run_scalar_and_samples(db, count_sql: str, sample_sql: str, params: dict) -> Tuple[int, List[str]]:
    cnt = db.execute(text(count_sql), params).scalar() or 0
    samples: List[str] = []
    if cnt > 0:
        rows = db.execute(text(sample_sql), params).fetchall()
        samples = [str(r[0]) for r in rows[:5]]
    return int(cnt), samples


def run_all_checks(db, business_id: Optional[uuid.UUID] = None) -> List[CheckResult]:
    results: List[CheckResult] = []
    params = {"bid": business_id} if business_id else {}
    biz_filter = "AND business_id = :bid" if business_id else ""
    t_biz_filter = "AND t.business_id = :bid" if business_id else ""

    # 1. Referential / Orphan business_id
    orphan_tables = ["transactions", "invoices", "expenses", "accounts", "customers", "vendors"]
    total_orphans = 0
    orphan_samples: List[str] = []
    for tbl in orphan_tables:
        c, s = _run_scalar_and_samples(
            db,
            f"SELECT COUNT(*) FROM public.{tbl} t WHERE NOT EXISTS (SELECT 1 FROM public.businesses b WHERE b.id = t.business_id) {t_biz_filter}",
            f"SELECT t.id FROM public.{tbl} t WHERE NOT EXISTS (SELECT 1 FROM public.businesses b WHERE b.id = t.business_id) {t_biz_filter} LIMIT 5",
            params,
        )
        total_orphans += c
        orphan_samples.extend([f"{tbl}:{x}" for x in s])
    results.append(CheckResult("1. Orphan business_id references", "FAIL" if total_orphans > 0 else "PASS", total_orphans, orphan_samples[:5]))

    # 2. Cross-tenant FK references
    cross_checks = [
        ("invoices.customer_id", "SELECT COUNT(*) FROM public.invoices i JOIN public.customers c ON c.id = i.customer_id WHERE i.business_id <> c.business_id" + (" AND i.business_id = :bid" if business_id else ""),
         "SELECT i.id FROM public.invoices i JOIN public.customers c ON c.id = i.customer_id WHERE i.business_id <> c.business_id" + (" AND i.business_id = :bid" if business_id else "") + " LIMIT 5"),
        ("transactions.account_id", "SELECT COUNT(*) FROM public.transactions t JOIN public.accounts a ON a.id = t.account_id WHERE t.business_id <> a.business_id" + (" AND t.business_id = :bid" if business_id else ""),
         "SELECT t.id FROM public.transactions t JOIN public.accounts a ON a.id = t.account_id WHERE t.business_id <> a.business_id" + (" AND t.business_id = :bid" if business_id else "") + " LIMIT 5"),
        ("expenses.vendor_id", "SELECT COUNT(*) FROM public.expenses e JOIN public.vendors v ON v.id = e.vendor_id WHERE e.business_id <> v.business_id" + (" AND e.business_id = :bid" if business_id else ""),
         "SELECT e.id FROM public.expenses e JOIN public.vendors v ON v.id = e.vendor_id WHERE e.business_id <> v.business_id" + (" AND e.business_id = :bid" if business_id else "") + " LIMIT 5"),
        ("expenses.account_id", "SELECT COUNT(*) FROM public.expenses e JOIN public.accounts a ON a.id = e.account_id WHERE e.business_id <> a.business_id" + (" AND e.business_id = :bid" if business_id else ""),
         "SELECT e.id FROM public.expenses e JOIN public.accounts a ON a.id = e.account_id WHERE e.business_id <> a.business_id" + (" AND e.business_id = :bid" if business_id else "") + " LIMIT 5"),
        ("expenses.transaction_id", "SELECT COUNT(*) FROM public.expenses e JOIN public.transactions t ON t.id = e.transaction_id WHERE e.business_id <> t.business_id" + (" AND e.business_id = :bid" if business_id else ""),
         "SELECT e.id FROM public.expenses e JOIN public.transactions t ON t.id = e.transaction_id WHERE e.business_id <> t.business_id" + (" AND e.business_id = :bid" if business_id else "") + " LIMIT 5"),
    ]
    cross_total = 0
    cross_samples: List[str] = []
    for label, c_sql, s_sql in cross_checks:
        c, s = _run_scalar_and_samples(db, c_sql, s_sql, params)
        cross_total += c
        cross_samples.extend([f"{label}:{x}" for x in s])
    results.append(CheckResult("2. Cross-tenant FK references", "FAIL" if cross_total > 0 else "PASS", cross_total, cross_samples[:5]))

    # 3. Value rules: amounts > 0, invoice totals valid
    c_tx, s_tx = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.transactions WHERE amount <= 0 {biz_filter}", f"SELECT id FROM public.transactions WHERE amount <= 0 {biz_filter} LIMIT 5", params)
    c_ex, s_ex = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.expenses WHERE amount <= 0 {biz_filter}", f"SELECT id FROM public.expenses WHERE amount <= 0 {biz_filter} LIMIT 5", params)
    c_in, s_in = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM public.invoices WHERE (amount_total < 0 OR amount_paid < 0 OR amount_paid > amount_total) {biz_filter}",
        f"SELECT id FROM public.invoices WHERE (amount_total < 0 OR amount_paid < 0 OR amount_paid > amount_total) {biz_filter} LIMIT 5",
        params,
    )
    val_total = c_tx + c_ex + c_in
    val_samples = [f"tx:{x}" for x in s_tx] + [f"exp:{x}" for x in s_ex] + [f"inv:{x}" for x in s_in]
    results.append(CheckResult("3. Amount & invoice bounds", "FAIL" if val_total > 0 else "PASS", val_total, val_samples[:5]))

    # 4. Invoice date & status consistency (due_date < invoice_date = FAIL; status vs paid mismatch = WARN)
    c_dt, s_dt = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.invoices WHERE due_date < invoice_date {biz_filter}", f"SELECT id FROM public.invoices WHERE due_date < invoice_date {biz_filter} LIMIT 5", params)
    c_st, s_st = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM public.invoices WHERE ((status = 'paid' AND amount_paid < amount_total) OR (status IN ('draft','sent') AND amount_paid = amount_total AND amount_total > 0)) {biz_filter}",
        f"SELECT id FROM public.invoices WHERE ((status = 'paid' AND amount_paid < amount_total) OR (status IN ('draft','sent') AND amount_paid = amount_total AND amount_total > 0)) {biz_filter} LIMIT 5",
        params,
    )
    if c_dt > 0:
        results.append(CheckResult("4. Invoice date/status rules", "FAIL", c_dt + c_st, (s_dt + s_st)[:5], "due_date < invoice_date"))
    elif c_st > 0:
        results.append(CheckResult("4. Invoice date/status rules", "WARN", c_st, s_st[:5], "Status vs amount_paid mismatch"))
    else:
        results.append(CheckResult("4. Invoice date/status rules", "PASS", 0, []))

    # 5. Enum values & 3-letter uppercase currency
    c_e1, s_e1 = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.transactions WHERE (transaction_type NOT IN ('inflow','outflow') OR currency !~ '^[A-Z]{{3}}$') {biz_filter}", f"SELECT id FROM public.transactions WHERE (transaction_type NOT IN ('inflow','outflow') OR currency !~ '^[A-Z]{{3}}$') {biz_filter} LIMIT 5", params)
    c_e2, s_e2 = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.invoices WHERE (status NOT IN ('draft','sent','partially_paid','paid','overdue','void') OR currency !~ '^[A-Z]{{3}}$') {biz_filter}", f"SELECT id FROM public.invoices WHERE (status NOT IN ('draft','sent','partially_paid','paid','overdue','void') OR currency !~ '^[A-Z]{{3}}$') {biz_filter} LIMIT 5", params)
    c_e3, s_e3 = _run_scalar_and_samples(db, f"SELECT COUNT(*) FROM public.expenses WHERE currency !~ '^[A-Z]{{3}}$' {biz_filter}", f"SELECT id FROM public.expenses WHERE currency !~ '^[A-Z]{{3}}$' {biz_filter} LIMIT 5", params)
    enum_total = c_e1 + c_e2 + c_e3
    results.append(CheckResult("5. Enums & ISO-4217 currency", "FAIL" if enum_total > 0 else "PASS", enum_total, (s_e1 + s_e2 + s_e3)[:5]))

    # 6. Far future or pre-2000 dates (WARNING)
    c_fd, s_fd = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM public.transactions WHERE (transaction_date < '2000-01-01' OR transaction_date > CURRENT_DATE + INTERVAL '365 days') {biz_filter}",
        f"SELECT id FROM public.transactions WHERE (transaction_date < '2000-01-01' OR transaction_date > CURRENT_DATE + INTERVAL '365 days') {biz_filter} LIMIT 5",
        params,
    )
    results.append(CheckResult("6. Outlier dates (<2000 or >+1yr)", "WARN" if c_fd > 0 else "PASS", c_fd, s_fd))

    # 7. Duplicate provenance (business_id, source_dataset, source_record_id)
    prov_total = 0
    prov_samples: List[str] = []
    for tbl in ("transactions", "invoices", "expenses"):
        c, s = _run_scalar_and_samples(
            db,
            f"SELECT COUNT(*) FROM (SELECT business_id, source_dataset, source_record_id FROM public.{tbl} WHERE source_dataset IS NOT NULL AND source_record_id IS NOT NULL {biz_filter} GROUP BY 1,2,3 HAVING COUNT(*) > 1) d",
            f"SELECT source_record_id FROM public.{tbl} WHERE source_dataset IS NOT NULL AND source_record_id IS NOT NULL {biz_filter} GROUP BY business_id, source_dataset, source_record_id HAVING COUNT(*) > 1 LIMIT 5",
            params,
        )
        prov_total += c
        prov_samples.extend([f"{tbl}:{x}" for x in s])
    results.append(CheckResult("7. Duplicate provenance keys", "FAIL" if prov_total > 0 else "PASS", prov_total, prov_samples[:5]))

    # 8. Duplicate invoice_number per business & lower(email) in users
    c_invdup, s_invdup = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM (SELECT business_id, invoice_number FROM public.invoices WHERE 1=1 {biz_filter} GROUP BY 1,2 HAVING COUNT(*) > 1) d",
        f"SELECT invoice_number FROM public.invoices WHERE 1=1 {biz_filter} GROUP BY business_id, invoice_number HAVING COUNT(*) > 1 LIMIT 5",
        params,
    )
    c_emdup, s_emdup = _run_scalar_and_samples(
        db,
        "SELECT COUNT(*) FROM (SELECT lower(email) FROM public.users GROUP BY 1 HAVING COUNT(*) > 1) d",
        "SELECT lower(email) FROM public.users GROUP BY 1 HAVING COUNT(*) > 1 LIMIT 5",
        {},
    )
    dup_total = c_invdup + c_emdup
    results.append(CheckResult("8. Duplicate invoice_number / email", "FAIL" if dup_total > 0 else "PASS", dup_total, (s_invdup + s_emdup)[:5]))

    # 9. Suspicious transaction duplicates (> 5 identical rows) (WARNING)
    c_susp, s_susp = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM (SELECT business_id, transaction_date, amount, description, transaction_type FROM public.transactions WHERE 1=1 {biz_filter} GROUP BY 1,2,3,4,5 HAVING COUNT(*) > 5) d",
        f"SELECT description FROM public.transactions WHERE 1=1 {biz_filter} GROUP BY business_id, transaction_date, amount, description, transaction_type HAVING COUNT(*) > 5 LIMIT 5",
        params,
    )
    results.append(CheckResult("9. Suspicious repeated tx (>5x)", "WARN" if c_susp > 0 else "PASS", c_susp, s_susp))

    # 10. Account balance vs ledger sum (WARNING: app does not auto-sync current_balance on CSV import)
    c_bal, s_bal = _run_scalar_and_samples(
        db,
        f"""
        SELECT COUNT(*) FROM public.accounts a
        LEFT JOIN (
            SELECT account_id,
                   COALESCE(SUM(CASE WHEN transaction_type = 'inflow' THEN amount ELSE -amount END), 0) AS net
            FROM public.transactions
            WHERE account_id IS NOT NULL {biz_filter}
            GROUP BY account_id
        ) tx ON tx.account_id = a.id
        WHERE a.current_balance <> (a.opening_balance + COALESCE(tx.net, 0))
        {"AND a.business_id = :bid" if business_id else ""}
        """,
        f"""
        SELECT a.id FROM public.accounts a
        LEFT JOIN (
            SELECT account_id,
                   COALESCE(SUM(CASE WHEN transaction_type = 'inflow' THEN amount ELSE -amount END), 0) AS net
            FROM public.transactions
            WHERE account_id IS NOT NULL {biz_filter}
            GROUP BY account_id
        ) tx ON tx.account_id = a.id
        WHERE a.current_balance <> (a.opening_balance + COALESCE(tx.net, 0))
        {"AND a.business_id = :bid" if business_id else ""}
        LIMIT 5
        """,
        params,
    )
    results.append(CheckResult("10. Account balance vs tx sum", "WARN" if c_bal > 0 else "PASS", c_bal, s_bal, "App does not auto-recompute current_balance on bulk CSV import"))

    # 11. Import batches count reconciliation
    c_imp, s_imp = _run_scalar_and_samples(
        db,
        f"SELECT COUNT(*) FROM public.import_batches WHERE status IN ('completed', 'completed_with_errors') AND (inserted_rows + duplicate_rows + error_rows) <> total_rows {biz_filter}",
        f"SELECT id FROM public.import_batches WHERE status IN ('completed', 'completed_with_errors') AND (inserted_rows + duplicate_rows + error_rows) <> total_rows {biz_filter} LIMIT 5",
        params,
    )
    results.append(CheckResult("11. Import batch row math", "FAIL" if c_imp > 0 else "PASS", c_imp, s_imp))

    # 12. Security/structure: RLS enabled, business_id NOT NULL + indexed, PK exists
    c_rls, s_rls = _run_scalar_and_samples(
        db,
        "SELECT COUNT(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version' AND NOT c.relrowsecurity",
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version' AND NOT c.relrowsecurity LIMIT 5",
        {},
    )
    c_pk, s_pk = _run_scalar_and_samples(
        db,
        "SELECT COUNT(*) FROM pg_tables t WHERE t.schemaname = 'public' AND NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = t.tablename AND i.indisprimary)",
        "SELECT t.tablename FROM pg_tables t WHERE t.schemaname = 'public' AND NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = t.tablename AND i.indisprimary) LIMIT 5",
        {},
    )
    struct_total = c_rls + c_pk
    results.append(CheckResult("12. RLS & Primary Key structure", "FAIL" if struct_total > 0 else "PASS", struct_total, (s_rls + s_pk)[:5]))

    # 13. Users password_hash and business_id integrity
    c_usr, s_usr = _run_scalar_and_samples(
        db,
        "SELECT COUNT(*) FROM public.users u WHERE (u.password_hash IS NULL OR length(trim(u.password_hash)) = 0 OR NOT EXISTS (SELECT 1 FROM public.businesses b WHERE b.id = u.business_id))",
        "SELECT u.id FROM public.users u WHERE (u.password_hash IS NULL OR length(trim(u.password_hash)) = 0 OR NOT EXISTS (SELECT 1 FROM public.businesses b WHERE b.id = u.business_id)) LIMIT 5",
        {},
    )
    results.append(CheckResult("13. Users auth & tenant integrity", "FAIL" if c_usr > 0 else "PASS", c_usr, s_usr))

    return results


def main():
    parser = argparse.ArgumentParser(description="Run PostgreSQL data integrity & security invariants")
    parser.add_argument("--business-id", type=str, default=None, help="Optional UUID to scope data checks")
    args = parser.parse_args()

    bid = uuid.UUID(args.business_id) if args.business_id else None
    db = SessionLocal()
    try:
        results = run_all_checks(db, business_id=bid)
        scope_label = f"business_id={bid}" if bid else "WHOLE DATABASE"
        print("=" * 72)
        print(f"DATA INTEGRITY CHECK REPORT ({scope_label})")
        print("=" * 72)

        has_fail = False
        for r in results:
            if r.status == "FAIL":
                has_fail = True
            sample_str = f" | samples={r.samples}" if r.samples else ""
            note_str = f" ({r.note})" if r.note else ""
            print(f"  [{r.status:<4}] {r.name:<36} violations={r.count}{note_str}{sample_str}")

        print("=" * 72)
        if has_fail:
            print("RESULT: FAIL (one or more critical invariants violated)")
            sys.exit(1)
        print("RESULT: PASS (all critical invariants satisfied)")
        sys.exit(0)
    finally:
        db.close()


if __name__ == "__main__":
    main()
