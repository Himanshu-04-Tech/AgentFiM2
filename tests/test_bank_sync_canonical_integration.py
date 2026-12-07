"""
Live integration (Supabase PostgreSQL): synced bank transactions in the DATABASE obey the
canonical schema rules, and account balances stay consistent across incremental syncs.
"""

from datetime import date
from decimal import Decimal

import pytest

from backend.database.session import SessionLocal
from backend.integrations.mock_bank.generator import MOCK_ACCOUNTS_SPEC
from backend.models import Account, Transaction
from backend.services.engine_data_bridge import BridgeInputs, build_finance_data
from backend.services import read_api
from finance_engine.schema.canonical import ExpenseCategory
from finance_engine.schema.validators import validate_dataset
from tests.test_backend_day11_integration import _cleanup_tenant, _setup_tenant, client
from tests.db_guard import requires_database

pytestmark = [pytest.mark.integration, requires_database]


def _sync(t, body):
    res = client.post("/api/integrations/mock-bank/sync", headers=t["users"]["owner"]["headers"], json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_synced_db_rows_follow_canonical_rules_and_balances_chain():
    t = _setup_tenant("CANON")
    biz = t["biz_id"]
    try:
        r1 = _sync(t, {"date_from": "2026-11-01", "date_to": "2026-11-10"})
        r2 = _sync(t, {"date_from": "2026-11-11", "date_to": "2026-11-20"})
        r3 = _sync(t, {"date_from": "2026-11-05", "date_to": "2026-11-20"})  # fully overlapping

        # exact per-account counts add up to the totals
        for r in (r1, r2, r3):
            assert sum(a["inserted"] for a in r["accounts"]) == r["totals"]["inserted"]
            assert sum(a["fetched"] for a in r["accounts"]) == r["totals"]["fetched"]
            assert not [w for w in r["warnings"] if w.startswith("balance_mismatch")], r["warnings"]
        assert r3["totals"]["inserted"] == 0

        allowed = set(ExpenseCategory._value2member_map_)
        with SessionLocal() as db:
            txns = db.query(Transaction).filter(Transaction.business_id == biz).all()
            assert txns
            refs = [x.source_record_id for x in txns]
            assert len(refs) == len(set(refs))                         # X-03 in the DB
            for x in txns:
                assert x.amount > 0 and x.amount == x.amount.quantize(Decimal("0.01"))  # F-03/F-04
                assert x.source_dataset == "mock_bank"
                if x.transaction_type == "inflow":
                    assert not x.category                               # R-T01
                else:
                    assert x.category in allowed                        # canonical category, W-02

            for key, name, _last4, opening in MOCK_ACCOUNTS_SPEC:
                acc = db.query(Account).filter(Account.business_id == biz, Account.name == name).one()
                assert acc.opening_balance == opening
                net = sum((x.amount if x.transaction_type == "inflow" else -x.amount)
                          for x in txns if x.account_id == acc.id)
                assert acc.current_balance == opening + net             # balance continues across syncs

            # The engine sees the same data and finds no rule violations
            inputs = BridgeInputs(
                business=read_api.fetch_business(db, biz),
                accounts=read_api.fetch_accounts_detail(db, biz),
                transactions=read_api.fetch_transactions(db, biz),
            )
            result = build_finance_data(str(biz), inputs)
            assert result.skipped == []
            report = validate_dataset(
                {"businesses": [result.data.business], "accounts": list(result.data.accounts),
                 "transactions": list(result.data.transactions)},
                today=date(2026, 11, 30),
            )
            assert report.ok, report.summary()
            assert "W-02" not in report.rules_hit()
            # inflow categories never reach the engine; outflows keep theirs
            assert all(tx.category is None for tx in result.data.transactions if tx.direction.value == "inflow")
    finally:
        _cleanup_tenant(biz)
