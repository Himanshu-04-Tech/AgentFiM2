"""
Deterministic Mock Bank Feed Generator (Day 11).

Pure functions seeded from (business_id, account_key, date) so re-syncing
the same window produces identical transactions and extending the window
appends only new days. No network calls.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import random
from typing import List, Tuple
import uuid

from backend.core.config import settings

MOCK_ACCOUNTS_SPEC = (
    ("operating", "Mock Bank - Operating (...4012)", "4012", Decimal("150000.00")),
    ("savings", "Mock Bank - Savings (...8891)", "8891", Decimal("320000.00")),
)

_INFLOW_POOLS: List[Tuple[str, str, int, int]] = [
    ("NEFT CR-ACME TRADERS-INV SETTLEMENT", "Acme Traders", 8500, 45000),
    ("UPI CR-GREENLEAF ORGANICS-RECEIPT", "Greenleaf Organics", 3200, 22000),
    ("IMPS CR-APEX RETAIL-ORDER PAYMENT", "Apex Retail", 4500, 28000),
    ("NEFT CR-METRO LOGISTICS-FREIGHT BILL", "Metro Logistics", 12000, 55000),
    ("INTEREST CREDIT-MOCK BANK", "Mock Bank", 250, 1200),
]

_OUTFLOW_POOLS: List[Tuple[str, str, int, int]] = [
    ("ACH DR-AMAZON WEB SERVICES-CLOUD", "Amazon Web Services", 2500, 12000),
    ("IMPS-ORANGE REALTY LLP-OFFICE RENT", "Orange Realty LLP", 18000, 45000),
    ("UPI-AIRTEL BROADBAND-UTILITY", "Airtel Broadband", 999, 2500),
    ("NEFT DR-CITY POWER SUPPLY-ELECTRICITY", "City Power Supply", 1800, 6500),
    ("POS-STAPLES OFFICE SUPPLIES", "Staples Supplies", 650, 4200),
    ("SALARY BULK UPLOAD-PAYROLL", "Payroll Batch", 25000, 65000),
]


@dataclass(frozen=True)
class BankFeedRow:
    bank_txn_id: str
    booking_date: date
    signed_amount: Decimal
    narrative: str
    counterparty: str
    running_balance: Decimal
    is_faulty: bool = False


@dataclass(frozen=True)
class AccountFeed:
    account_key: str
    account_name: str
    last4: str
    opening_balance: Decimal
    closing_balance: Decimal
    rows: List[BankFeedRow]


def _day_rng(business_id: uuid.UUID, account_key: str, day: date) -> random.Random:
    seed_raw = f"{business_id}:{account_key}:{day.isoformat()}".encode("utf-8")
    seed_int = int.from_bytes(hashlib.sha256(seed_raw).digest()[:8], "big")
    return random.Random(seed_int)


def generate_account_feed(
    *,
    business_id: uuid.UUID,
    account_key: str,
    account_name: str,
    last4: str,
    opening_balance: Decimal,
    date_from: date,
    date_to: date,
    inject_faults: bool = False,
) -> AccountFeed:
    """
    Generate deterministic bank-style transactions for [date_from, date_to].
    closing_balance = opening_balance + sum(signed_amount of non-faulty rows).
    """
    rows: List[BankFeedRow] = []
    running = opening_balance
    cur = date_from

    while cur <= date_to:
        rng = _day_rng(business_id, account_key, cur)
        txn_count = rng.randint(0, 4)
        for idx in range(1, txn_count + 1):
            is_inflow = rng.random() < 0.42
            if is_inflow:
                narrative, counterparty, lo, hi = rng.choice(_INFLOW_POOLS)
                amt_paise = rng.randint(lo * 100, hi * 100)
                signed_amt = Decimal(amt_paise) / Decimal("100")
            else:
                narrative, counterparty, lo, hi = rng.choice(_OUTFLOW_POOLS)
                amt_paise = rng.randint(lo * 100, hi * 100)
                signed_amt = -(Decimal(amt_paise) / Decimal("100"))

            running = (running + signed_amt).quantize(Decimal("0.01"))
            txn_id = f"MB-{account_key[:3].upper()}-{cur.strftime('%Y%m%d')}-{idx:02d}"
            rows.append(
                BankFeedRow(
                    bank_txn_id=txn_id,
                    booking_date=cur,
                    signed_amount=signed_amt.quantize(Decimal("0.01")),
                    narrative=narrative,
                    counterparty=counterparty,
                    running_balance=running,
                )
            )
        cur += timedelta(days=1)

    if inject_faults and (settings.ENVIRONMENT or "").strip().lower() == "local":
        rows.append(
            BankFeedRow(
                bank_txn_id=f"MB-{account_key[:3].upper()}-FAULT-01",
                booking_date=date_to,
                signed_amount=Decimal("0.00"),
                narrative="FAULTY ZERO AMOUNT ROW",
                counterparty="Fault Test",
                running_balance=running,
                is_faulty=True,
            )
        )

    return AccountFeed(
        account_key=account_key,
        account_name=account_name,
        last4=last4,
        opening_balance=opening_balance,
        closing_balance=running,
        rows=rows,
    )
