"""
Deterministic Synthetic Fixture Loader & Cleanup Tool for AgentFi (Day 7).

Loads realistic SME financial data into two dedicated, isolated test businesses:
  - PERF - Load Test (PERF_BUSINESS_ID)
  - PERF - Other Tenant (PERF_BUSINESS_ID_2, smaller dataset for cross-tenant isolation)

Strictly idempotent via PostgreSQL ON CONFLICT DO NOTHING on the provenance unique index.
Never touches demo or real businesses. Cleanup requires --cleanup --yes.
"""

import argparse
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import os
from pathlib import Path
import random
import shutil
import sys
import time
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.auth.security import hash_password
from backend.database.session import SessionLocal
from backend.models import (
    Account,
    Business,
    Customer,
    Expense,
    Invoice,
    Transaction,
    User,
    Vendor,
)

# Dedicated fixed UUIDs for performance & integrity testing (never collides with real/demo)
PERF_BUSINESS_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
PERF_BUSINESS_ID_2 = uuid.UUID("22222222-2222-4222-8222-222222222222")
ALLOWED_PERF_IDS = frozenset({PERF_BUSINESS_ID, PERF_BUSINESS_ID_2})

PERF_OWNER_EMAIL = "perf.owner@example.com"
PERF_OWNER_2_EMAIL = "perf.other@example.com"
PERF_OWNER_PASSWORD = "PerfTestPassword123!"

SOURCE_DATASET = "perf_test"
CHUNK_SIZE = 5000

PROFILES = {
    "small": {"transactions": 2000, "invoices": 300, "expenses": 800},
    "medium": {"transactions": 50000, "invoices": 5000, "expenses": 20000},
    "large": {"transactions": 250000, "invoices": 20000, "expenses": 100000},
}

EXPENSE_CATEGORIES = [
    "rent",
    "salary",
    "utilities",
    "marketing",
    "software",
    "travel",
    "office_supplies",
    "professional_services",
]
INFLOW_CATEGORIES = ["sales", "consulting", "retainer", "refund", "interest"]
PAYMENT_METHODS = ["bank_transfer", "upi", "card", "cash", "cheque", "other"]


def _dec(val: float) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _ensure_business_and_user(
    db,
    biz_id: uuid.UUID,
    biz_name: str,
    email: str,
    full_name: str,
) -> None:
    biz = db.get(Business, biz_id)
    if not biz:
        biz = Business(
            id=biz_id,
            name=biz_name,
            country="IN",
            currency="INR",
            timezone="Asia/Kolkata",
            fiscal_year_start_month=4,
            is_active=True,
        )
        db.add(biz)
        db.flush()

    user_id = uuid.uuid5(biz_id, f"user-{email}")
    user = db.get(User, user_id)
    if not user:
        existing_email = db.execute(
            text("SELECT id FROM users WHERE lower(email) = lower(:e)"),
            {"e": email},
        ).scalar()
        if not existing_email:
            user = User(
                id=user_id,
                business_id=biz_id,
                email=email.lower(),
                password_hash=hash_password(PERF_OWNER_PASSWORD),
                full_name=full_name,
                role="owner",
                is_active=True,
            )
            db.add(user)
    db.commit()


def _seed_entities(db, biz_id: uuid.UUID, rng: random.Random):
    """Idempotently seed 5 accounts, 200 customers, 100 vendors for a PERF business."""
    account_ids = []
    acct_types = ["bank", "bank", "cash", "credit_card", "wallet"]
    acct_names = [
        "HDFC Operating Account",
        "ICICI Reserve Account",
        "Petty Cash Register",
        "Corporate Amex Card",
        "RazorpayX Wallet",
    ]
    acct_rows = []
    for i in range(5):
        aid = uuid.uuid5(biz_id, f"acct-{i}")
        account_ids.append(aid)
        acct_rows.append(
            {
                "id": aid,
                "business_id": biz_id,
                "name": acct_names[i],
                "account_type": acct_types[i],
                "institution_name": "Test Bank",
                "account_number_last4": f"{1000 + i}",
                "currency": "INR",
                "opening_balance": Decimal("500000.00") if i == 0 else Decimal("50000.00"),
                "current_balance": Decimal("500000.00") if i == 0 else Decimal("50000.00"),
                "is_active": True,
            }
        )
    db.execute(pg_insert(Account).values(acct_rows).on_conflict_do_nothing(index_elements=["id"]))

    customer_ids = []
    cust_rows = []
    unicode_names = [
        "Café Müller GmbH",
        "शर्मा एंटरप्राइजेज प्रा. लि.",
        "Société Générale Tech",
        "東京システムズ株式会社",
    ]
    for i in range(200):
        cid = uuid.uuid5(biz_id, f"cust-{i}")
        customer_ids.append(cid)
        cname = unicode_names[i] if i < len(unicode_names) else f"Customer Corp {i:03d}"
        cust_rows.append(
            {
                "id": cid,
                "business_id": biz_id,
                "name": cname,
                "email": f"billing{i}@customer{i}.test",
                "phone": f"+91-98000{i:05d}",
            }
        )
    db.execute(pg_insert(Customer).values(cust_rows).on_conflict_do_nothing(index_elements=["id"]))

    vendor_ids = []
    vend_rows = []
    for i in range(100):
        vid = uuid.uuid5(biz_id, f"vend-{i}")
        vendor_ids.append(vid)
        vname = f"Café Vendor {i:03d}" if i == 0 else f"Vendor Supplies {i:03d}"
        vend_rows.append(
            {
                "id": vid,
                "business_id": biz_id,
                "name": vname,
                "email": f"ap{i}@vendor{i}.test",
                "category": rng.choice(EXPENSE_CATEGORIES),
            }
        )
    db.execute(pg_insert(Vendor).values(vend_rows).on_conflict_do_nothing(index_elements=["id"]))
    db.commit()
    return account_ids, customer_ids, vendor_ids


def _chunked_provenance_insert(db, model, rows: list, biz_id: uuid.UUID, label: str) -> int:
    total = len(rows)
    if total == 0:
        return 0
    before_cnt = db.execute(
        text(f"SELECT COUNT(*) FROM public.{model.__tablename__} WHERE business_id = :bid"),
        {"bid": biz_id},
    ).scalar() or 0
    t0 = time.perf_counter()
    for start in range(0, total, CHUNK_SIZE):
        chunk = rows[start : start + CHUNK_SIZE]
        stmt = (
            pg_insert(model)
            .values(chunk)
            .on_conflict_do_nothing(
                index_elements=["business_id", "source_dataset", "source_record_id"],
                index_where=text("source_dataset IS NOT NULL AND source_record_id IS NOT NULL"),
            )
        )
        db.execute(stmt)
        db.commit()
    after_cnt = db.execute(
        text(f"SELECT COUNT(*) FROM public.{model.__tablename__} WHERE business_id = :bid"),
        {"bid": biz_id},
    ).scalar() or 0
    inserted_total = after_cnt - before_cnt
    elapsed = time.perf_counter() - t0
    rps = total / elapsed if elapsed > 0 else 0
    print(f"  [{label}] processed={total} inserted={inserted_total} skipped={total - inserted_total} total_for_biz={after_cnt} time={elapsed:.2f}s ({rps:.0f} rows/s)")
    return inserted_total


def load_business_dataset(
    db,
    biz_id: uuid.UUID,
    counts: dict,
    seed: int,
    label: str,
) -> None:
    rng = random.Random(seed)
    today = date.today()
    start_anchor = today - timedelta(days=730)  # 24 months

    account_ids, customer_ids, vendor_ids = _seed_entities(db, biz_id, rng)

    # 1. Transactions
    n_tx = counts["transactions"]
    tx_rows = []
    for i in range(n_tx):
        # Edge cases on first 10 rows
        if i < 5:
            tx_date = today  # same-day cluster, zero-day gap
        else:
            tx_date = start_anchor + timedelta(days=rng.randint(0, 730))

        if i == 0:
            amt = Decimal("99999999.99")
            tx_type = "inflow"
            cat = "sales"
            desc = "X" * 255  # max-length description edge case
        elif i == 1:
            amt = Decimal("0.01")
            tx_type = "outflow"
            cat = "software"
            desc = "Micro transaction edge case (Café Müller)"
        else:
            is_outflow = rng.random() < 0.60
            tx_type = "outflow" if is_outflow else "inflow"
            cat = rng.choice(EXPENSE_CATEGORIES) if is_outflow else rng.choice(INFLOW_CATEGORIES)
            amt = _dec(rng.uniform(250.0, 85000.0))
            desc = f"{cat.replace('_', ' ').title()} payment #{i}"

        tx_rows.append(
            {
                "id": uuid.uuid5(biz_id, f"tx-{i}"),
                "business_id": biz_id,
                "account_id": rng.choice(account_ids),
                "transaction_date": tx_date,
                "amount": amt,
                "currency": "INR",
                "transaction_type": tx_type,
                "category": cat,
                "description": desc,
                "counterparty": f"Party {i % 150}",
                "source_dataset": SOURCE_DATASET,
                "source_record_id": f"tx-{i}",
            }
        )
    _chunked_provenance_insert(db, Transaction, tx_rows, biz_id, f"{label}:transactions")

    # 2. Invoices
    n_inv = counts["invoices"]
    inv_rows = []
    statuses = ["paid", "partially_paid", "overdue", "sent", "void", "draft"]
    weights = [0.45, 0.15, 0.15, 0.15, 0.05, 0.05]
    for i in range(n_inv):
        if i == 0:
            # Due exactly today, unpaid
            inv_date = today - timedelta(days=30)
            due_date = today
            st = "sent"
            amt_total = Decimal("50000.00")
            amt_paid = Decimal("0.00")
        elif i == 1:
            # Paid exactly on due date
            inv_date = today - timedelta(days=45)
            due_date = today - timedelta(days=15)
            st = "paid"
            amt_total = Decimal("25000.00")
            amt_paid = Decimal("25000.00")
        else:
            inv_date = start_anchor + timedelta(days=rng.randint(0, 700))
            due_date = inv_date + timedelta(days=rng.choice([15, 30, 45]))
            st = rng.choices(statuses, weights=weights, k=1)[0]
            amt_total = _dec(rng.uniform(1000.0, 250000.0))
            if st == "paid":
                amt_paid = amt_total
            elif st == "partially_paid":
                amt_paid = (amt_total * Decimal("0.5")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            else:
                amt_paid = Decimal("0.00")

        inv_rows.append(
            {
                "id": uuid.uuid5(biz_id, f"inv-{i}"),
                "business_id": biz_id,
                "customer_id": rng.choice(customer_ids),
                "invoice_number": f"PERF-{i:06d}",
                "invoice_date": inv_date,
                "due_date": due_date,
                "amount_total": amt_total,
                "amount_paid": amt_paid,
                "currency": "INR",
                "status": st,
                "notes": f"Automated load test invoice #{i}",
                "source_dataset": SOURCE_DATASET,
                "source_record_id": f"inv-{i}",
            }
        )
    _chunked_provenance_insert(db, Invoice, inv_rows, biz_id, f"{label}:invoices")

    # 3. Expenses
    n_exp = counts["expenses"]
    exp_rows = []
    for i in range(n_exp):
        exp_date = today if i < 5 else start_anchor + timedelta(days=rng.randint(0, 730))
        cat = rng.choice(EXPENSE_CATEGORIES)
        amt = Decimal("0.01") if i == 0 else _dec(rng.uniform(100.0, 45000.0))
        exp_rows.append(
            {
                "id": uuid.uuid5(biz_id, f"exp-{i}"),
                "business_id": biz_id,
                "vendor_id": rng.choice(vendor_ids),
                "account_id": rng.choice(account_ids),
                "expense_date": exp_date,
                "category": cat,
                "amount": amt,
                "currency": "INR",
                "description": f"{cat.title()} expense #{i}",
                "payment_method": rng.choice(PAYMENT_METHODS),
                "is_recurring": cat in ("rent", "salary", "software"),
                "source_dataset": SOURCE_DATASET,
                "source_record_id": f"exp-{i}",
            }
        )
    _chunked_provenance_insert(db, Expense, exp_rows, biz_id, f"{label}:expenses")


def cleanup_perf_data(db, yes: bool) -> None:
    if not yes:
        print("ERROR: Cleanup refuses to run without --yes confirmation flag.")
        sys.exit(1)

    for target_id in ALLOWED_PERF_IDS:
        # Safety guard: ensure we ONLY ever touch the hardcoded PERF UUIDs
        assert target_id in ALLOWED_PERF_IDS
        res = db.execute(
            text("DELETE FROM businesses WHERE id = :bid"),
            {"bid": target_id},
        )
        print(f"Deleted PERF business {target_id} (rows affected: {res.rowcount})")

        # Clean up any processed folder if present
        proc_dir = PROJECT_ROOT / "data" / "processed" / str(target_id)
        if proc_dir.exists():
            shutil.rmtree(proc_dir)
            print(f"Removed processed directory: {proc_dir}")
    db.commit()


def main():
    parser = argparse.ArgumentParser(description="Load or clean up synthetic PERF fixtures")
    parser.add_argument("--profile", choices=["small", "medium", "large"], default="medium")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cleanup", action="store_true", help="Delete ONLY PERF businesses and processed folders")
    parser.add_argument("--yes", action="store_true", help="Required confirmation for --cleanup")
    parser.add_argument("--write-processed", action="store_true", help="Write processed files if processed_store exists")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.cleanup:
            cleanup_perf_data(db, yes=args.yes)
            return

        if args.profile == "large":
            db_bytes = db.execute(text("SELECT pg_database_size(current_database())")).scalar() or 0
            db_mb = db_bytes / (1024 * 1024)
            print(f"WARNING: Large profile selected (370k+ rows). Current DB size: {db_mb:.1f} MB (Free tier limit: 500 MB).")

        if args.write_processed:
            print("NOTE: --write-processed requested, but processed_store service is not present on this branch (Days 1-6). Skipping file write.")

        t_start = time.perf_counter()
        print(f"Loading PERF fixtures (profile={args.profile}, seed={args.seed})...")

        _ensure_business_and_user(db, PERF_BUSINESS_ID, "PERF - Load Test", PERF_OWNER_EMAIL, "Perf Owner")
        _ensure_business_and_user(db, PERF_BUSINESS_ID_2, "PERF - Other Tenant", PERF_OWNER_2_EMAIL, "Perf Other")

        load_business_dataset(db, PERF_BUSINESS_ID, PROFILES[args.profile], args.seed, "PERF-1")
        # Load smaller dataset into PERF_BUSINESS_ID_2 for cross-tenant isolation
        load_business_dataset(db, PERF_BUSINESS_ID_2, PROFILES["small"], args.seed + 1, "PERF-2")

        print("Running ANALYZE on canonical tables...")
        for tbl in ("accounts", "customers", "vendors", "transactions", "invoices", "expenses"):
            db.execute(text(f"ANALYZE public.{tbl}"))
        db.commit()

        total_elapsed = time.perf_counter() - t_start
        print(f"Done in {total_elapsed:.2f}s.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
