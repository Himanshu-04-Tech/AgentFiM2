"""
Processed File Store Helper (Day 11).

Keeps data/processed/<business_id>/ (transactions.csv + manifest.json) in sync
with PostgreSQL so Member 3's finance_engine and consistency checks see identical data.
"""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Optional
import uuid

from sqlalchemy.orm import Session

from backend.models.accounts import Account
from backend.models.businesses import Business
from backend.models.transactions import Transaction
from backend.services.query_filters import scoped


def sync_processed_transactions(
    db: Session,
    *,
    business_id: uuid.UUID,
    biz: Optional[Business] = None,
) -> Path:
    """
    Export canonical PostgreSQL transactions & manifest.json to data/processed/<business_id>/.
    """
    out_dir = Path("data") / "processed" / str(business_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    if biz is None:
        biz = db.query(Business).filter(Business.id == business_id).first()

    txns = list(
        db.scalars(
            scoped(Transaction, business_id).order_by(Transaction.transaction_date.asc(), Transaction.id.asc())
        ).all()
    )
    accounts = list(db.scalars(scoped(Account, business_id)).all())

    csv_path = out_dir / "transactions.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow([
            "transaction_id",
            "business_id",
            "account_id",
            "transaction_date",
            "transaction_type",
            "amount",
            "currency",
            "description",
            "category",
            "counterparty",
            "reference",
            "source_dataset",
            "source_record_id",
        ])
        for t in txns:
            writer.writerow([
                str(t.id),
                str(t.business_id),
                str(t.account_id),
                t.transaction_date.isoformat(),
                t.transaction_type,
                f"{t.amount:.2f}",
                t.currency,
                t.description or "",
                t.category or "",
                t.counterparty or "",
                t.reference or "",
                t.source_dataset or "",
                t.source_record_id or "",
            ])

    manifest = {
        "business": {
            "business_id": str(business_id),
            "name": getattr(biz, "name", "Business") if biz else "Business",
            "base_currency": getattr(biz, "currency", "INR") if biz else "INR",
            "fiscal_year_start_month": int(getattr(biz, "fiscal_year_start_month", 4) or 4) if biz else 4,
        },
        "accounts": [
            {
                "account_id": str(a.id),
                "name": a.name,
                "account_type": a.account_type,
                "currency": a.currency,
                "current_balance": f"{a.current_balance:.2f}",
            }
            for a in accounts
        ],
        "transaction_count": len(txns),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out_dir
