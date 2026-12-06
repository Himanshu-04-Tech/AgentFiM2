"""
Final financial calculation accuracy against known test datasets (Day 12, no DB required).

Known datasets: the four reporting fixtures (finance_engine.fixtures) and the sample business
biz_001 (data/samples). Each one is converted to the rows the backend would hold in PostgreSQL
and run through the BACKEND path (engine_data_bridge -> engine, and the /financial-summary
providers). The results must match three independent sources of truth:

1. The bank's own printed statement totals for biz_001 (debits, credits, closing balance).
2. The golden snapshots in tests/snapshots/reporting (the exact numbers agents were approved on).
3. The engine run directly on the canonical datasets, for every tool and every field.

Known, documented gaps (DB schema has no column for them; asserted explicitly so a future fix
is noticed):
* invoice tax: the DB stores only amount_total, so billed revenue is gross (net + GST) and
  billed_tax is 0.
* expense paid flag / bill due date: not stored, so every expense is treated as paid
  (incurred_unpaid = 0).
"""

import csv
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Dict, List
import uuid

import pytest

from backend.services.engine_data_bridge import BridgeInputs, build_finance_data, find_linked_invoice
from backend.services.finance_engine_adapter import (
    InterimSummaryProvider,
    RealEngineSummaryProvider,
    SummaryInputs,
)
from finance_engine import tools as engine_tools
from finance_engine.calculations import calculate_expenses, calculate_receivables, financial_summary
from finance_engine.data import FinanceData, load_business
from finance_engine.fixtures import AS_OF, FIXTURE_IDS, build_scenario
from finance_engine.periods import Period, resolve_period

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = ROOT / "tests" / "snapshots" / "reporting"
BANK_CSV = ROOT / "data" / "samples" / "biz_001" / "bank_csv"
KNOWN_IDS = FIXTURE_IDS + ["biz_001"]
MONEY = Decimal("0.01")


# ----------------------------------------------------------------------------- #
# known datasets -> canonical data and DB-shaped rows
# ----------------------------------------------------------------------------- #

_CANONICAL: Dict[str, FinanceData] = {}


def canonical(bid: str) -> FinanceData:
    if bid not in _CANONICAL:
        _CANONICAL[bid] = (
            load_business("biz_001") if bid == "biz_001"
            else FinanceData.from_datasets(build_scenario(bid), bid)
        )
    return _CANONICAL[bid]


def db_rows(fd: FinanceData) -> BridgeInputs:
    """
    The rows the backend stores for this dataset (columns of backend/models/*): no
    transaction->invoice link, no invoice tax split, no expense paid flag or due date.
    """
    b = fd.business
    customers = {c.counterparty_id for c in fd.counterparties if c.counterparty_type.value == "customer"}
    return BridgeInputs(
        business=NS(name=b.name, currency=b.base_currency, industry=b.industry,
                    fiscal_year_start_month=b.fiscal_year_start_month),
        accounts=[NS(id=a.account_id, name=a.name, account_type=a.account_type.value, currency=a.currency,
                     opening_balance=a.opening_balance) for a in fd.accounts],
        customers=[NS(id=c.counterparty_id, name=c.name, email=c.email, payment_terms_days=c.payment_terms_days)
                   for c in fd.counterparties if c.counterparty_id in customers],
        vendors=[NS(id=c.counterparty_id, name=c.name, email=c.email)
                 for c in fd.counterparties if c.counterparty_id not in customers],
        transactions=[NS(id=t.transaction_id, account_id=t.account_id, transaction_date=t.transaction_date,
                         transaction_type=t.direction.value, amount=t.amount, currency=t.currency,
                         description=t.description, category=t.category.value if t.category else None,
                         counterparty=None, reference=None, source_dataset=t.source, source_record_id=t.source_ref)
                      for t in fd.transactions],
        invoices=[NS(id=i.invoice_id, customer_id=i.customer_id, invoice_number=i.invoice_number,
                     invoice_date=i.issue_date, due_date=i.due_date, amount_total=i.total,
                     amount_paid=i.amount_paid, currency=i.currency, status=i.status.value,
                     source_dataset=i.source, source_record_id=i.source_ref) for i in fd.invoices],
        expenses=[NS(id=e.expense_id, vendor_id=e.vendor_id, transaction_id=e.transaction_id,
                     expense_date=e.expense_date, category=e.category.value, amount=e.amount, currency=e.currency,
                     description=e.description, source_dataset=e.source, source_record_id=e.source_ref)
                  for e in fd.expenses],
    )


_DB_PATH: Dict[str, FinanceData] = {}


def via_db(bid: str) -> FinanceData:
    if bid not in _DB_PATH:
        result = build_finance_data(bid, db_rows(canonical(bid)))
        assert result.skipped == [], result.skipped
        _DB_PATH[bid] = result.data
    return _DB_PATH[bid]


# ----------------------------------------------------------------------------- #
# 1. Bank-printed statement totals (independent of the engine)
# ----------------------------------------------------------------------------- #

def _inr(text: str) -> Decimal:
    return Decimal(text.replace(",", "").strip())


def _statement_summary(path: Path) -> dict:
    rows = list(csv.reader(path.open(encoding="utf-8")))
    period = next(r for r in rows if r and r[0].startswith("Statement From"))
    head = next(i for i, r in enumerate(rows) if r and r[0] == "Opening Balance")
    vals = rows[head + 1]
    d = lambda s: date(int(s[6:10]), int(s[3:5]), int(s[0:2]))  # noqa: E731  dd/mm/yyyy
    return {"start": d(period[1]), "end": d(period[3]), "opening": _inr(vals[0]),
            "debits": _inr(vals[3]), "credits": _inr(vals[4]), "closing": _inr(vals[5])}


STATEMENTS = sorted(p for p in BANK_CSV.glob("*.csv") if "STATEMENT SUMMARY" in p.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", STATEMENTS, ids=lambda p: p.stem)
def test_db_path_reproduces_bank_printed_statement_totals(path):
    st = _statement_summary(path)
    data = via_db("biz_001")
    period = Period(label="statement", start=st["start"], end=st["end"])
    report = engine_tools.get_financial_summary("biz_001", period=period, data=data)
    assert report.inflows == st["credits"]
    assert report.outflows == st["debits"]
    assert report.cash_balance == st["closing"]
    assert report.net_cash_flow == st["credits"] - st["debits"]
    assert st["opening"] + st["credits"] - st["debits"] == st["closing"]  # the statement itself adds up


def test_statement_files_with_summaries_are_found():
    assert len(STATEMENTS) >= 2


# ----------------------------------------------------------------------------- #
# 2. Golden snapshots: the agent tool wrappers, fed through the DB path
# ----------------------------------------------------------------------------- #

def _snapshot(bid: str) -> dict:
    return json.loads((SNAPSHOTS / f"{bid}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("cadence", ["daily", "monthly"])
@pytest.mark.parametrize("bid", KNOWN_IDS)
def test_agent_tools_on_db_path_match_golden_snapshots(bid, cadence, monkeypatch):
    from agents.cashflow import finance_tools as cashflow_tools
    from agents.expense import finance_tools as expense_tools
    from agents.invoice import finance_tools as invoice_tools

    snap = _snapshot(bid)
    assert snap["as_of"] == AS_OF.isoformat()
    data = via_db(bid)

    def load_from_db_path(business_id, processed_dir=None):
        assert business_id == bid
        return data

    monkeypatch.setattr(engine_tools, "load_business", load_from_db_path)

    c = snap[cadence]["inputs"]
    today = AS_OF.isoformat()
    got = {
        "financial_summary": cashflow_tools.get_financial_summary(bid, period=c["period"], today=today),
        "forecast": cashflow_tools.forecast_cash_flow(bid, 30, today=today),
        "overdue_invoices": invoice_tools.get_overdue_invoices(bid, as_of_date=today, today=today),
        "expense_anomalies": expense_tools.get_expense_anomalies(bid, start_date=c["start_date"],
                                                                 end_date=c["end_date"], today=today),
    }
    for name, result in got.items():
        assert result.model_dump(mode="json") == snap[cadence]["tools"][name], f"{bid}/{cadence}/{name}"


# ----------------------------------------------------------------------------- #
# 3. Every engine tool: DB path == engine on canonical data
# ----------------------------------------------------------------------------- #

_IGNORED = ("notes", "warnings", "evidence_refs", "collection_refs")


def _flat(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in _IGNORED:
                out.update(_flat(v, f"{prefix}.{k}" if prefix else k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_flat(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = obj
    return out


TOOL_CALLS = {
    "summary_current_month": lambda b, d: engine_tools.get_financial_summary(b, "current_month", today=AS_OF, data=d),
    "summary_last_month": lambda b, d: engine_tools.get_financial_summary(b, "last_month", today=AS_OF, data=d),
    "summary_this_fy": lambda b, d: engine_tools.get_financial_summary(b, "this_fy", today=AS_OF, data=d),
    "net_cash_flow_weekly": lambda b, d: engine_tools.get_net_cash_flow(b, "last_month", "week", today=AS_OF, data=d),
    "expenses_last_month": lambda b, d: engine_tools.get_expenses(b, "last_month", today=AS_OF, data=d),
    "revenue_last_month": lambda b, d: engine_tools.get_revenue(b, "last_month", today=AS_OF, data=d),
    "forecast_30": lambda b, d: engine_tools.get_cash_flow_forecast(b, 30, today=AS_OF, data=d),
    "forecast_90": lambda b, d: engine_tools.get_cash_flow_forecast(b, 90, today=AS_OF, data=d),
    "overdue": lambda b, d: engine_tools.get_overdue_invoices(b, today=AS_OF, data=d),
    "receivables": lambda b, d: engine_tools.get_receivables(b, today=AS_OF, data=d),
    "aging": lambda b, d: engine_tools.get_aging_report(b, today=AS_OF, data=d),
    "anomalies_october": lambda b, d: engine_tools.get_expense_anomalies(b, "2026-10-01", "2026-10-31",
                                                                        today=AS_OF, data=d),
}

# Fields that differ ONLY because the DB has no column for them (see module docstring).
KNOWN_GAP_FIELDS = ("revenue_billed", "billed_net", "billed_tax", "billed_by_customer", "incurred_unpaid")  # billed_gross is exact


def _is_known_gap(key: str) -> bool:
    return any(key == f or key.startswith(f + "[") or key.startswith(f + ".") for f in KNOWN_GAP_FIELDS)


@pytest.mark.parametrize("tool", list(TOOL_CALLS))
@pytest.mark.parametrize("bid", KNOWN_IDS)
def test_db_path_matches_engine_for_every_tool(bid, tool):
    fn = TOOL_CALLS[tool]
    expected = _flat(fn(bid, canonical(bid)).model_dump(mode="json"))
    actual = _flat(fn(bid, via_db(bid)).model_dump(mode="json"))
    diffs = {k: (expected.get(k), actual.get(k)) for k in set(expected) | set(actual)
             if expected.get(k) != actual.get(k) and not _is_known_gap(k)}
    assert diffs == {}, f"{bid}/{tool}: {diffs}"


@pytest.mark.parametrize("bid", KNOWN_IDS)
def test_known_gaps_are_exactly_the_documented_ones(bid):
    """Billed revenue is gross (no tax column); unpaid expenses read as paid (no paid flag)."""
    period = resolve_period("last_month", AS_OF, canonical(bid).business.fiscal_year_start_month)
    exp_rev = engine_tools.get_revenue(bid, period, data=canonical(bid))
    got_rev = engine_tools.get_revenue(bid, period, data=via_db(bid))
    assert got_rev.billed_tax == Decimal("0.00")
    assert got_rev.billed_net == exp_rev.billed_net + exp_rev.billed_tax  # gross = net + GST
    assert got_rev.billed_gross == exp_rev.billed_gross
    assert got_rev.collected_from_invoices == exp_rev.collected_from_invoices                          # cash side is exact

    got_exp = engine_tools.get_expenses(bid, period, data=via_db(bid))
    exp_exp = engine_tools.get_expenses(bid, period, data=canonical(bid))
    assert got_exp.incurred_unpaid == Decimal("0.00")
    assert got_exp.incurred_total == exp_exp.incurred_total


# ----------------------------------------------------------------------------- #
# 4. /financial-summary providers vs engine
# ----------------------------------------------------------------------------- #

def _summary_inputs(bid: str, period: Period) -> SummaryInputs:
    """What financial_summary_service passes: windowed txns/expenses, all invoices, live balances."""
    rows = db_rows(canonical(bid))
    uid = lambda x: uuid.uuid5(uuid.NAMESPACE_URL, f"{bid}:{x}")  # noqa: E731  (API needs UUID ids)
    accounts = []
    for a in rows.accounts:
        net = sum(((t.amount if t.transaction_type == "inflow" else -t.amount)
                   for t in rows.transactions if t.account_id == a.id and t.transaction_date <= AS_OF), Decimal("0"))
        accounts.append(NS(id=uid(a.id), name=a.name, account_type=a.account_type, currency=a.currency,
                           current_balance=a.opening_balance + net))
    txns = []
    for t in rows.transactions:
        if period.start <= t.transaction_date <= period.end:
            t2 = NS(**vars(t))
            t2.account_id = uid(t.account_id)
            txns.append(t2)
    return SummaryInputs(
        business=rows.business, accounts=accounts, transactions=txns, invoices=list(rows.invoices),
        expenses=[e for e in rows.expenses if period.start <= e.expense_date <= period.end],
        customers=list(rows.customers), vendors=list(rows.vendors),
    )


@pytest.mark.parametrize("provider_cls", [RealEngineSummaryProvider, InterimSummaryProvider])
@pytest.mark.parametrize("label", ["current_month", "last_month"])
@pytest.mark.parametrize("bid", KNOWN_IDS)
def test_summary_providers_match_engine(bid, label, provider_cls):
    fd = canonical(bid)
    period = resolve_period(label, AS_OF, fd.business.fiscal_year_start_month)
    s = financial_summary(fd, period)
    e = calculate_expenses(fd, period)
    r = calculate_receivables(fd, as_of=AS_OF, period=period)
    current_cash = financial_summary(fd, resolve_period("current_month", AS_OF, 4)).cash_balance

    out = provider_cls().get_summary(business_id=uuid.uuid4(), date_from=period.start, date_to=period.end,
                                     as_of=AS_OF, currency=fd.base_currency, data=_summary_inputs(bid, period))
    assert out.kpis.total_inflow == s.inflows
    assert out.kpis.total_outflow == s.outflows
    assert out.kpis.net_cash_flow == s.net_cash_flow
    assert out.kpis.total_expenses == (e.incurred_total or s.expenses_paid)
    # contract: cash.total_cash_balance = sum(accounts.current_balance), i.e. the balance today
    assert out.cash.total_cash_balance == current_cash
    assert out.receivables.total_outstanding == r.total_outstanding
    assert out.receivables.overdue_amount == r.overdue_amount
    assert [(c.category, c.amount) for c in out.expenses.top_categories] == \
        [(b.label, b.amount) for b in e.incurred_by_category[:5]]


# ----------------------------------------------------------------------------- #
# 5. Regression guards for the bugs this validation found
# ----------------------------------------------------------------------------- #

def test_cash_crunch_stays_high_risk_on_db_path():
    """Without invoice links the DB path double-counted receipts and reported risk 'low'."""
    fc = engine_tools.get_cash_flow_forecast("biz_fx_crunch", 30, today=AS_OF, data=via_db("biz_fx_crunch"))
    assert fc.risk_level == "high"
    assert fc.projected_balance == Decimal("47735.33")
    assert fc.runway_days == 2


def test_revenue_collected_is_not_zero_on_db_path():
    for bid in KNOWN_IDS:
        if any(t.invoice_id for t in canonical(bid).transactions):
            rev = engine_tools.get_revenue(bid, "last_month", today=AS_OF, data=via_db(bid))
            ref = engine_tools.get_revenue(bid, "last_month", today=AS_OF, data=canonical(bid))
            assert rev.collected_from_invoices == ref.collected_from_invoices
            assert rev.other_inflows == ref.other_inflows


def test_invoice_links_rebuilt_exactly_like_the_etl():
    for bid in KNOWN_IDS:
        expected = {t.transaction_id: t.invoice_id for t in canonical(bid).transactions}
        actual = {t.transaction_id: t.invoice_id for t in via_db(bid).transactions}
        assert actual == expected, bid


@pytest.mark.parametrize("text,expected", [
    ("NEFT CR-ICIC0000123-BRIGHTPATH LEARNING-INV-1001", "id-1001"),
    ("neft cr greenleaf inv/1001 part", "id-1001"),
    ("IMPS INV 1001", "id-1001"),
    ("NEFT CR ALPHA RETAIL INV-2026-001", "id-2026-001"),
    ("UPI receipt INV-9999", None),               # unknown invoice: never guessed
    ("SALARY OCT26 BULK UPLOAD", None),
    ("", None),
])
def test_find_linked_invoice(text, expected):
    keys = {"INV-1001": "id-1001", "INV-2026-001": "id-2026-001"}
    assert find_linked_invoice(text, keys) == expected


def test_outflows_are_never_linked_to_invoices():
    rows = db_rows(canonical("biz_001"))
    out = rows.transactions[0]
    refund = NS(**vars(out))
    refund.id, refund.transaction_type, refund.description = "refund-1", "outflow", "REFUND INV-1001"
    rows.transactions = [refund]
    data = build_finance_data("biz_001", rows).data
    assert data.transactions[0].invoice_id is None


def test_interim_provider_excludes_draft_and_foreign_currency_invoices():
    inv = lambda status, ccy, total: NS(status=status, currency=ccy, amount_total=Decimal(total),  # noqa: E731
                                        amount_paid=Decimal("0"), due_date=date(2026, 10, 1))
    data = SummaryInputs(business=NS(), accounts=[], transactions=[], expenses=[],
                         invoices=[inv("sent", "INR", "100"), inv("draft", "INR", "50"), inv("sent", "USD", "25")])
    out = InterimSummaryProvider().get_summary(business_id=uuid.uuid4(), date_from=AS_OF, date_to=AS_OF,
                                               as_of=AS_OF, currency="INR", data=data)
    assert out.receivables.total_outstanding == Decimal("100")
    assert out.receivables.open_invoice_count == 1


def test_partially_paid_overdue_keeps_overdue_status():
    row = db_rows(canonical("biz_001"))
    target = next(i for i in row.invoices if i.status == "overdue")
    data = build_finance_data("biz_001", row).data
    assert next(i for i in data.invoices if i.invoice_id == target.id).status.value == "overdue"
