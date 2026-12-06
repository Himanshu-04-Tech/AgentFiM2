"""
Bank transaction synchronization vs. canonical schema rules (Day 12, no DB required).

The mock bank feed -> canonical CSV adapter is the entry point for synced bank lines. Every
row it emits must satisfy the canonical rules in docs/validation_rules.md once it becomes a
finance_engine Transaction:

  F-03 money has at most 2 decimals          F-04 amount > 0, direction carries the sign
  F-05 ISO currency                           F-06 text stripped
  F-07 date >= 2000-01-01                     R-T01 category only on outflows (and a known category)
  X-01 unique transaction ids                 X-03 (business, source, source_ref) unique
  X-04 account reference resolves             X-07 transaction currency = account currency
  W-02 every outflow categorised              W-03 no probable duplicates
  W-12 running balance = previous +/- amount  D-01 re-sync yields identical bank refs

Rows are converted STRICTLY (category copied as-is, no normalisation), so a mapping that
breaks a rule fails here instead of being silently repaired downstream.
"""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Tuple
import uuid

import pytest

from backend.core.config import settings
from backend.integrations.mock_bank.adapter import (
    INTERIM_KEYWORD_CATEGORY_MAP,
    infer_category,
    map_feeds_to_canonical_csv,
)
from backend.integrations.mock_bank.generator import (
    _INFLOW_POOLS,
    _OUTFLOW_POOLS,
    MOCK_ACCOUNTS_SPEC,
    AccountFeed,
    generate_account_feed,
)
from finance_engine.schema.canonical import Account, Business, ExpenseCategory
from finance_engine.schema.validators import validate_dataset, validate_rows

# Deterministic sample of tenants and windows (covers ~1,500+ generated bank lines)
TENANTS = [uuid.UUID(int=(0x5EED << 64) + i) for i in range(12)]
WINDOW = (date(2026, 9, 1), date(2026, 11, 29))  # 90 days = MOCK_BANK_MAX_WINDOW_DAYS


def _feeds(biz: uuid.UUID, d_from: date, d_to: date, *, openings: Dict[str, Decimal] = None,
           inject_faults: bool = False) -> List[AccountFeed]:
    openings = openings or {}
    return [
        generate_account_feed(
            business_id=biz, account_key=key, account_name=name, last4=last4,
            opening_balance=openings.get(key, opening), date_from=d_from, date_to=d_to,
            inject_faults=inject_faults,
        )
        for key, name, last4, opening in MOCK_ACCOUNTS_SPEC
    ]


def _account_ids(biz: uuid.UUID) -> Dict[str, uuid.UUID]:
    return {name: uuid.uuid5(biz, name) for _k, name, _l, _o in MOCK_ACCOUNTS_SPEC}


def _csv_rows(feeds: List[AccountFeed], acc_ids: Dict[str, uuid.UUID], currency: str = "INR") -> List[dict]:
    raw, _counts = map_feeds_to_canonical_csv(feeds=feeds, account_id_by_name=acc_ids, currency=currency)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def _to_canonical(biz: uuid.UUID, rows: List[dict], acc_ids: Dict[str, uuid.UUID]) -> List[dict]:
    """Strict CSV row -> canonical Transaction dict (what an ETL mapper would produce)."""
    out = []
    for r in rows:
        out.append({
            "transaction_id": r["source_record_id"],
            "business_id": str(biz),
            "account_id": str(acc_ids[r["account_name"]]),
            "transaction_date": r["transaction_date"],
            "amount": Decimal(r["amount"]),
            "currency": r["currency"],
            "direction": r["transaction_type"],
            "description": r["description"],
            "category": r["category"] or None,
            "source": "mock_bank",
            "source_ref": r["source_record_id"],
        })
    return out


def _dataset(biz: uuid.UUID, acc_ids: Dict[str, uuid.UUID], txns, currency: str = "INR") -> dict:
    accounts = [Account(account_id=str(i), business_id=str(biz), name=n, currency=currency,
                        opening_balance=next(o for _k, nm, _l, o in MOCK_ACCOUNTS_SPEC if nm == n))
                for n, i in acc_ids.items()]
    return {"businesses": [Business(business_id=str(biz), name="Sync Co", base_currency=currency)],
            "accounts": accounts, "transactions": txns}


def _validated(biz: uuid.UUID, d_from: date = WINDOW[0], d_to: date = WINDOW[1]):
    acc_ids = _account_ids(biz)
    rows = _csv_rows(_feeds(biz, d_from, d_to), acc_ids)
    txns, row_report = validate_rows("transactions", _to_canonical(biz, rows, acc_ids))
    return rows, txns, row_report, acc_ids


# ----------------------------------------------------------------------------- #
# Field & single-record rules (F, R)
# ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("biz", TENANTS)
def test_every_synced_row_builds_a_canonical_transaction(biz):
    rows, txns, report, _ = _validated(biz)
    assert rows, "window should produce bank lines"
    assert report.ok, report.summary()  # F-00: no row rejected by F-03..F-07 / R-T01
    assert len(txns) == len(rows)


@pytest.mark.parametrize("biz", TENANTS[:4])
def test_amounts_positive_two_decimals_and_direction_matches_sign(biz):
    acc_ids = _account_ids(biz)
    feeds = _feeds(biz, *WINDOW)
    rows = _csv_rows(feeds, acc_ids)
    signed = [r.signed_amount for f in feeds for r in f.rows]
    assert len(rows) == len(signed)
    for row, amt in zip(rows, signed):
        value = Decimal(row["amount"])
        assert value > 0                                    # F-04
        assert value == value.quantize(Decimal("0.01"))     # F-03
        assert len(row["amount"].split(".")[1]) == 2
        assert value == abs(amt)
        assert row["transaction_type"] == ("inflow" if amt > 0 else "outflow")


def test_text_fields_are_stripped_and_currency_is_iso():
    rows, _txns, _rep, _ = _validated(TENANTS[0])
    for r in rows:
        for col in ("description", "counterparty", "reference", "account_name", "category"):
            assert r[col] == r[col].strip()                 # F-06
        assert len(r["currency"]) == 3 and r["currency"].isupper()  # F-05
        assert date.fromisoformat(r["transaction_date"]) >= date(2000, 1, 1)  # F-07


@pytest.mark.parametrize("biz", TENANTS)
def test_category_only_on_outflows_and_from_canonical_enum(biz):
    rows, _txns, _rep, _ = _validated(biz)
    allowed = set(ExpenseCategory._value2member_map_)
    for r in rows:
        if r["transaction_type"] == "inflow":
            assert r["category"] == "", f"R-T01: inflow carries category {r['category']!r}"
        elif r["category"]:
            assert r["category"] in allowed, f"unknown canonical category {r['category']!r}"


def test_keyword_map_only_produces_canonical_outflow_categories():
    allowed = set(ExpenseCategory._value2member_map_)
    for kw, cat in INTERIM_KEYWORD_CATEGORY_MAP:
        assert cat in allowed, f"{kw} -> {cat!r} is not a canonical ExpenseCategory"


def test_every_outflow_pool_is_categorised_and_no_inflow_pool_is():
    # W-02: an uncategorised outflow can't be analysed by the expense agent
    for narrative, *_ in _OUTFLOW_POOLS:
        assert infer_category(narrative, direction="outflow"), narrative
    for narrative, *_ in _INFLOW_POOLS:
        assert infer_category(narrative, direction="inflow") == "", narrative


# ----------------------------------------------------------------------------- #
# Cross-record rules (X) and data-quality rules (W)
# ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("biz", TENANTS)
def test_synced_dataset_passes_cross_record_rules(biz):
    _rows, txns, _rep, acc_ids = _validated(biz)
    report = validate_dataset(_dataset(biz, acc_ids, txns), today=WINDOW[1])
    assert report.ok, report.summary()                       # X-01 X-02 X-03 X-04 X-07
    hits = report.rules_hit()
    assert "W-02" not in hits, report.summary()              # every outflow categorised
    assert "W-03" not in hits, report.summary()              # no probable duplicates
    assert "W-01" not in hits                                # nothing in the future


def test_currency_mismatch_with_account_is_caught():
    biz = TENANTS[0]
    acc_ids = _account_ids(biz)
    rows = _csv_rows(_feeds(biz, date(2026, 11, 1), date(2026, 11, 10)), acc_ids, currency="USD")
    txns, _ = validate_rows("transactions", _to_canonical(biz, rows, acc_ids))
    report = validate_dataset(_dataset(biz, acc_ids, txns, currency="INR"), today=WINDOW[1])
    assert "X-07" in report.rules_hit()


def test_source_refs_are_unique_across_accounts_and_tenants():
    seen = set()
    for biz in TENANTS[:4]:
        rows, *_ = _validated(biz)
        refs = [r["source_record_id"] for r in rows]
        assert len(refs) == len(set(refs))                   # X-03 within a tenant
        assert not seen & set(refs)                          # never collide across tenants
        seen.update(refs)
        for r in rows:
            assert r["source_record_id"].startswith("mockbank:")
            assert r["source_record_id"].endswith(r["reference"])


@pytest.mark.parametrize("biz", TENANTS[:6])
def test_running_balance_chain_is_continuous(biz):
    # W-12: each bank line's running balance = previous balance +/- amount
    for feed in _feeds(biz, *WINDOW):
        bal = feed.opening_balance
        for row in feed.rows:
            bal = (bal + row.signed_amount).quantize(Decimal("0.01"))
            assert row.running_balance == bal, row.bank_txn_id
        assert feed.closing_balance == bal


def test_rows_are_in_booking_date_order_with_unique_refs():
    for feed in _feeds(TENANTS[1], *WINDOW):
        dates = [r.booking_date for r in feed.rows]
        assert dates == sorted(dates)
        assert len({r.bank_txn_id for r in feed.rows}) == len(feed.rows)


# ----------------------------------------------------------------------------- #
# Idempotency / de-duplication (D-01, X-03 over repeated syncs)
# ----------------------------------------------------------------------------- #

def test_resync_same_window_yields_identical_refs():
    biz = TENANTS[2]
    a, *_ = _validated(biz, date(2026, 11, 1), date(2026, 11, 15))
    b, *_ = _validated(biz, date(2026, 11, 1), date(2026, 11, 15))
    assert a == b


def test_overlapping_windows_dedupe_to_the_single_window_dataset():
    biz = TENANTS[3]
    acc_ids = _account_ids(biz)
    w1 = _csv_rows(_feeds(biz, date(2026, 11, 1), date(2026, 11, 10)), acc_ids)
    w2 = _csv_rows(_feeds(biz, date(2026, 11, 6), date(2026, 11, 20)), acc_ids)
    full = _csv_rows(_feeds(biz, date(2026, 11, 1), date(2026, 11, 20)), acc_ids)

    def key(r):
        return {k: v for k, v in r.items()}

    merged: Dict[str, dict] = {}
    for r in w1 + w2:
        merged.setdefault(r["source_record_id"], key(r))     # D-01: first copy kept
    by_ref = {r["source_record_id"]: key(r) for r in full}
    assert merged == by_ref                                   # same lines, same values

    txns, rep = validate_rows("transactions", _to_canonical(biz, list(merged.values()), acc_ids))
    assert rep.ok
    assert validate_dataset(_dataset(biz, acc_ids, txns), today=WINDOW[1]).ok


def test_consecutive_windows_chain_balances_like_one_window():
    """Incremental sync must continue from the previous closing balance."""
    biz = TENANTS[4]
    first = _feeds(biz, date(2026, 11, 1), date(2026, 11, 10))
    openings = {f.account_key: f.closing_balance for f in first}
    second = _feeds(biz, date(2026, 11, 11), date(2026, 11, 20), openings=openings)
    whole = _feeds(biz, date(2026, 11, 1), date(2026, 11, 20))
    for s, w in zip(second, whole):
        assert s.closing_balance == w.closing_balance
        assert [r.running_balance for r in s.rows] == [r.running_balance for r in w.rows[-len(s.rows):]] \
            if s.rows else True


# ----------------------------------------------------------------------------- #
# Fault injection is caught by the canonical schema too
# ----------------------------------------------------------------------------- #

def test_injected_fault_row_is_rejected_by_canonical_rules(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "local")
    biz = TENANTS[5]
    acc_ids = _account_ids(biz)
    feeds = _feeds(biz, date(2026, 11, 1), date(2026, 11, 3), inject_faults=True)
    rows = _csv_rows(feeds, acc_ids)
    faulty = [r for r in rows if "FAULT" in r["reference"]]
    assert len(faulty) == len(MOCK_ACCOUNTS_SPEC)
    txns, report = validate_rows("transactions", _to_canonical(biz, rows, acc_ids))
    assert len(txns) == len(rows) - len(faulty)
    assert {i.record_id for i in report.errors} == {r["source_record_id"] for r in faulty}
    assert all(i.rule == "F-00" for i in report.errors)
    # fault rows don't move the balance
    for f in feeds:
        assert f.closing_balance == f.opening_balance + sum(
            (r.signed_amount for r in f.rows if not r.is_faulty), Decimal("0"))
