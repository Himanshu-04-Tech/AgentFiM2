"""
Unit tests for Day 12 data gaps / edge-case queries requested by agent tools (no DB required).

Covers:
* read_api input validation (limit=0, inverted windows, bad enum filters, malformed ids)
* engine_data_bridge mapping of DB rows -> finance_engine FinanceData
* finance_engine.data fallback loader hook (real UUID tenants reach the agent tools)
* ToolContext timezone fallback
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import uuid

import pytest

from backend.services import read_api
from backend.services.engine_data_bridge import (
    DEFAULT_ACCOUNT_ID,
    UNKNOWN_CUSTOMER_ID,
    BridgeInputs,
    build_finance_data,
    normalise_category,
)
from finance_engine import data as engine_data
from finance_engine.errors import BusinessNotFoundError
from finance_engine.schema.canonical import ExpenseCategory, InvoiceStatus, TransactionDirection

BIZ = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
ACC = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
CUST = uuid.UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
VEND = uuid.UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")


# ----------------------------------------------------------------------------- #
# read_api validation (raises before touching the DB, so db=None is fine)
# ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("limit", [0, -5, True, 1.5])
def test_read_api_rejects_non_positive_or_non_integer_limit(limit):
    with pytest.raises(ValueError):
        read_api.fetch_transactions(None, BIZ, limit=limit)


def test_read_api_rejects_limit_above_cap():
    with pytest.raises(ValueError):
        read_api.fetch_invoices(None, BIZ, limit=read_api.MAX_INTERNAL_ROWS + 1)


def test_read_api_rejects_inverted_window():
    with pytest.raises(ValueError, match="cannot be after"):
        read_api.fetch_expenses(None, BIZ, start_date=date(2026, 11, 30), end_date=date(2026, 11, 1))


def test_read_api_rejects_unknown_transaction_type_and_status():
    with pytest.raises(ValueError, match="transaction_type"):
        read_api.fetch_transactions(None, BIZ, transaction_type="credit")
    with pytest.raises(ValueError, match="status"):
        read_api.fetch_invoices(None, BIZ, status="unpaid")


def test_read_api_rejects_negative_min_amount_and_bad_open_invoice_args():
    with pytest.raises(ValueError):
        read_api.fetch_expenses(None, BIZ, min_amount=Decimal("-1"))
    with pytest.raises(ValueError):
        read_api.fetch_open_invoices(None, BIZ, min_days_overdue=0)
    with pytest.raises(ValueError):
        read_api.fetch_open_invoices(None, BIZ, sort_by="customer")


def test_read_api_rejects_malformed_business_id():
    with pytest.raises(ValueError, match="valid UUID"):
        read_api.fetch_transactions(None, "../biz_001")


def test_read_api_normalises_filters():
    assert read_api._check_choice("  Inflow ", "t", ("inflow", "outflow")) == "inflow"
    assert read_api._check_choice("   ", "t", ("inflow",)) is None
    assert read_api._clean_categories([" Software", "software", "", None, "RENT"]) == ["software", "rent"]
    assert read_api._clean_categories("Payroll") == ["payroll"]


# ----------------------------------------------------------------------------- #
# engine_data_bridge mapping
# ----------------------------------------------------------------------------- #

def _ts():
    return datetime(2026, 11, 1, tzinfo=timezone.utc)


def _inputs(**overrides) -> BridgeInputs:
    business = SimpleNamespace(id=BIZ, name="Bridge Test Co", currency="INR", industry=None,
                               fiscal_year_start_month=4)
    account = SimpleNamespace(id=ACC, name="HDFC Current", account_type="bank", currency="INR",
                              opening_balance=Decimal("10000.00"), current_balance=Decimal("0"))
    customer = SimpleNamespace(id=CUST, name="Greenleaf", email="not-an-email", payment_terms_days=30)
    vendor = SimpleNamespace(id=VEND, name="AWS", email="billing@aws.example.com")
    txn_in = SimpleNamespace(id=uuid.uuid4(), account_id=ACC, transaction_date=date(2026, 11, 2),
                             transaction_type="inflow", amount=Decimal("5000"), currency="INR",
                             description="NEFT Greenleaf", category="Software", counterparty=None,
                             source_dataset="csv_upload", source_record_id="r1")
    txn_out = SimpleNamespace(id=uuid.uuid4(), account_id=None, transaction_date=date(2026, 11, 3),
                              transaction_type="outflow", amount=Decimal("1200"), currency="inr",
                              description="", category="Office Supplies", counterparty="Staples",
                              source_dataset=None, source_record_id=None)
    inv_overdue = SimpleNamespace(id=uuid.uuid4(), customer_id=CUST, invoice_number="INV-1",
                                  invoice_date=date(2026, 9, 1), due_date=date(2026, 10, 1),
                                  amount_total=Decimal("3000"), amount_paid=Decimal("0"), currency="INR",
                                  status="overdue", source_dataset=None, source_record_id=None)
    inv_no_customer = SimpleNamespace(id=uuid.uuid4(), customer_id=None, invoice_number="INV-2",
                                      invoice_date=date(2026, 10, 5), due_date=date(2026, 11, 5),
                                      amount_total=Decimal("2000"), amount_paid=Decimal("500"), currency="INR",
                                      status="sent", source_dataset=None, source_record_id=None)
    inv_overpaid = SimpleNamespace(id=uuid.uuid4(), customer_id=CUST, invoice_number="INV-3",
                                   invoice_date=date(2026, 10, 5), due_date=date(2026, 11, 5),
                                   amount_total=Decimal("1000"), amount_paid=Decimal("1000"), currency="INR",
                                   status="sent", source_dataset=None, source_record_id=None)
    expense = SimpleNamespace(id=uuid.uuid4(), vendor_id=VEND, transaction_id=uuid.uuid4(),
                              expense_date=date(2026, 11, 3), category="Subscriptions", amount=Decimal("800"),
                              currency="INR", description="AWS bill", source_dataset=None, source_record_id=None)
    base = dict(business=business, accounts=[account], customers=[customer], vendors=[vendor],
                transactions=[txn_in, txn_out], invoices=[inv_overdue, inv_no_customer, inv_overpaid],
                expenses=[expense])
    base.update(overrides)
    return BridgeInputs(**base)


def test_bridge_maps_db_rows_with_edge_cases():
    result = build_finance_data(str(BIZ), _inputs())
    fd = result.data
    assert result.skipped == []
    assert fd.business_id == str(BIZ)
    assert fd.accounts[0].opening_balance == Decimal("10000.00")

    by_dir = {t.direction: t for t in fd.transactions}
    # category only allowed on outflows, free text normalised
    assert by_dir[TransactionDirection.inflow].category is None
    assert by_dir[TransactionDirection.outflow].category == ExpenseCategory.supplies
    # missing account -> first account; lowercase currency normalised; empty description -> counterparty
    assert by_dir[TransactionDirection.outflow].account_id == str(ACC)
    assert by_dir[TransactionDirection.outflow].currency == "INR"
    assert by_dir[TransactionDirection.outflow].description == "Staples"

    invs = {i.invoice_number: i for i in fd.invoices}
    assert invs["INV-1"].status == InvoiceStatus.overdue
    assert invs["INV-2"].status == InvoiceStatus.partially_paid
    assert invs["INV-2"].customer_id == UNKNOWN_CUSTOMER_ID
    assert invs["INV-3"].status == InvoiceStatus.paid
    assert UNKNOWN_CUSTOMER_ID in {c.counterparty_id for c in fd.counterparties}

    # invalid customer email dropped, valid vendor email kept
    cps = {c.counterparty_id: c for c in fd.counterparties}
    assert cps[str(CUST)].email is None
    assert cps[str(VEND)].email == "billing@aws.example.com"

    exp = fd.expenses[0]
    assert exp.category == ExpenseCategory.software
    assert exp.transaction_id is None  # linked transaction was not loaded
    assert exp.vendor_id == str(VEND)


def test_bridge_is_deterministic():
    inputs = _inputs()
    a = build_finance_data(str(BIZ), inputs).data
    b = build_finance_data(str(BIZ), inputs).data
    assert [i.customer_id for i in a.invoices] == [i.customer_id for i in b.invoices]
    assert [t.transaction_id for t in a.transactions] == [t.transaction_id for t in b.transactions]


def test_bridge_handles_tenant_without_accounts_or_records():
    fd = build_finance_data(str(BIZ), _inputs(accounts=[], customers=[], vendors=[], transactions=[],
                                              invoices=[], expenses=[])).data
    assert [a.account_id for a in fd.accounts] == [DEFAULT_ACCOUNT_ID]
    assert fd.transactions == () and fd.invoices == () and fd.expenses == ()


def test_bridge_skips_records_engine_rejects():
    bad_txn = SimpleNamespace(id=uuid.uuid4(), account_id=ACC, transaction_date=date(1999, 1, 1),
                              transaction_type="inflow", amount=Decimal("10"), currency="INR",
                              description="", category=None, counterparty=None,
                              source_dataset=None, source_record_id=None)
    result = build_finance_data(str(BIZ), _inputs(transactions=[bad_txn]))
    assert result.data.transactions == ()
    assert result.skipped == [f"transaction:{bad_txn.id}"]


def test_bridge_wallet_account_maps_to_other():
    wallet = SimpleNamespace(id=ACC, name="Paytm", account_type="wallet", currency="INR",
                             opening_balance=Decimal("0"))
    fd = build_finance_data(str(BIZ), _inputs(accounts=[wallet])).data
    assert fd.accounts[0].account_type.value == "other"


@pytest.mark.parametrize("raw,expected", [
    ("Software", "software"), ("Professional Services", "professional_services"),
    ("salaries", "payroll"), ("GST", "taxes"), ("Loan EMI", "loan_repayment"),
    ("something odd", None), ("", None), (None, None),
])
def test_normalise_category(raw, expected):
    assert normalise_category(raw) == expected


def test_bridge_output_feeds_agent_tools():
    """The mapped data runs through the same engine tools the agents call."""
    from finance_engine.tools import get_expense_anomalies, get_financial_summary, get_overdue_invoices

    fd = build_finance_data(str(BIZ), _inputs()).data
    overdue = get_overdue_invoices(str(BIZ), today="2026-11-30", data=fd)
    assert overdue.count == 2  # INV-1 (overdue) and INV-2 (partially paid, past due)
    assert overdue.total_amount == Decimal("4500.00")
    summary = get_financial_summary(str(BIZ), period="current_month", today="2026-11-30", data=fd)
    assert summary.inflows == Decimal("5000.00")
    assert summary.outflows == Decimal("1200.00")
    get_expense_anomalies(str(BIZ), today="2026-11-30", data=fd)  # must not raise


# ----------------------------------------------------------------------------- #
# finance_engine fallback loader hook
# ----------------------------------------------------------------------------- #

def test_load_business_uses_registered_fallback_loader():
    biz_id = str(uuid.uuid4())
    fd = build_finance_data(biz_id, _inputs()).data
    calls = []

    def loader(business_id):
        calls.append(business_id)
        return fd if business_id == biz_id else None

    engine_data.register_fallback_loader("test_loader", loader)
    try:
        assert engine_data.load_business(biz_id) is fd
        with pytest.raises(BusinessNotFoundError):
            engine_data.load_business(str(uuid.uuid4()))
    finally:
        engine_data.unregister_fallback_loader("test_loader")
    assert calls[0] == biz_id


def test_fallback_loader_cannot_return_another_tenant():
    biz_id = str(uuid.uuid4())
    other = build_finance_data(str(uuid.uuid4()), _inputs()).data
    engine_data.register_fallback_loader("evil_loader", lambda _bid: other)
    try:
        with pytest.raises(ValueError):
            engine_data.load_business(biz_id)
    finally:
        engine_data.unregister_fallback_loader("evil_loader")


def test_sample_business_still_loads_from_files_first():
    engine_data.register_fallback_loader("boom", lambda _bid: (_ for _ in ()).throw(AssertionError("called")))
    try:
        assert engine_data.load_business("biz_001").business_id == "biz_001"
    finally:
        engine_data.unregister_fallback_loader("boom")


def test_db_loader_ignores_non_uuid_ids():
    from backend.services.engine_data_bridge import load_finance_data_from_db

    assert load_finance_data_from_db("biz_001", db=object()) is None


# ----------------------------------------------------------------------------- #
# ToolContext
# ----------------------------------------------------------------------------- #

def test_tool_context_falls_back_to_utc_for_bad_timezone():
    from backend.services.tool_context import build_tool_context

    class _Q:
        def filter(self, *_a):
            return self

        def first(self):
            return SimpleNamespace(currency="USD", timezone="Not/AZone")

    class _DB:
        def query(self, *_a):
            return _Q()

    token = SimpleNamespace(business_id=BIZ, sub=uuid.uuid4(), role="owner")
    ctx = build_tool_context(_DB(), token)
    assert ctx.timezone == "Not/AZone"
    assert ctx.currency == "USD"
    assert ctx.as_of == datetime.now(timezone.utc).date()
