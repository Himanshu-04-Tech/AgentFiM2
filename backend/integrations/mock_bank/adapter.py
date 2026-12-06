"""
Mock Bank Feed -> Canonical CSV Adapter (Day 11).

Maps bank-style feed rows into canonical CSV rows per docs/import-contract.md
so they pass through the exact same ImportService pipeline (cleaning, validation,
PostgreSQL insert, and data/processed/<business_id>/ output).
"""

import csv
import io
from typing import Dict, List, Tuple
import uuid

from backend.integrations.mock_bank.generator import AccountFeed

# Explicit interim keyword-to-category map (owned by M3's canonical rules).
# Values MUST be canonical ExpenseCategory values (finance_engine.schema.canonical), and they
# apply to OUTFLOWS ONLY (rule R-T01: category may only be set when direction = outflow).
# Inflows (customer receipts, interest) are never categorised; unknown narratives map to ""
# (blank category), never invented.
INTERIM_KEYWORD_CATEGORY_MAP: Tuple[Tuple[str, str], ...] = (
    ("SALARY", "payroll"),
    ("PAYROLL", "payroll"),
    ("RENT", "rent"),
    ("AMAZON WEB SERVICES", "software"),
    ("AWS", "software"),
    ("AIRTEL", "utilities"),
    ("POWER SUPPLY", "utilities"),
    ("ELECTRICITY", "utilities"),
    ("STAPLES", "supplies"),
)


def infer_category(narrative: str, direction: str = "outflow") -> str:
    """Canonical expense category for an OUTFLOW narrative; always "" for inflows (R-T01)."""
    if (direction or "").strip().lower() != "outflow":
        return ""
    upper = (narrative or "").upper()
    for kw, cat in INTERIM_KEYWORD_CATEGORY_MAP:
        if kw in upper:
            return cat
    return ""


def map_feeds_to_canonical_csv(
    *,
    feeds: List[AccountFeed],
    account_id_by_name: Dict[str, uuid.UUID],
    currency: str = "INR",
) -> Tuple[bytes, Dict[str, int]]:
    """
    Convert mock bank AccountFeeds to canonical transactions CSV bytes.
    Returns (csv_bytes, fetched_count_by_account_name).
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "transaction_date",
        "transaction_type",
        "amount",
        "description",
        "account_name",
        "category",
        "counterparty",
        "reference",
        "currency",
        "source_record_id",
    ])

    fetched_counts: Dict[str, int] = {}
    for feed in feeds:
        acc_id = account_id_by_name[feed.account_name]
        fetched_counts[feed.account_name] = len(feed.rows)
        for row in feed.rows:
            if row.is_faulty:
                # Intentional zero/invalid amount so canonical validator records a row error
                writer.writerow([
                    row.booking_date.isoformat(),
                    "outflow",
                    "0.00",
                    row.narrative,
                    feed.account_name,
                    "",
                    row.counterparty,
                    row.bank_txn_id,
                    currency,
                    f"mockbank:{acc_id}:{row.bank_txn_id}",
                ])
                continue

            txn_type = "inflow" if row.signed_amount >= 0 else "outflow"
            pos_amt_str = f"{abs(row.signed_amount):.2f}"
            writer.writerow([
                row.booking_date.isoformat(),
                txn_type,
                pos_amt_str,
                row.narrative,
                feed.account_name,
                infer_category(row.narrative, txn_type),
                row.counterparty,
                row.bank_txn_id,
                currency,
                f"mockbank:{acc_id}:{row.bank_txn_id}",
            ])

    return buf.getvalue().encode("utf-8"), fetched_counts
