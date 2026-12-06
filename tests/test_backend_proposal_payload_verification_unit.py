"""
Unit tests for Day 12 action-proposal payload verification (no DB required).

* engine-backed evidence metrics no longer crash (invoice_days_overdue, category_total)
* new metrics: overdue_total, overdue_count, projected_balance
* malformed evidence (NaN, objects, bad as_of) -> PAYLOAD_INVALID, never a crash
* cc recipients bound to the customer / business users (anti-exfiltration)
* JSON-safety of payloads
* action-planner proposal shape adapted into the verifiable draft contract
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
import uuid

import pytest

from backend.services import proposal_verifier as pv
from backend.services.engine_data_bridge import BridgeInputs, build_finance_data
from backend.services.proposal_draft_adapter import adapt_agent_draft, is_legacy_agent_draft
from backend.services.proposal_validation import validate_draft_structure
from backend.services.proposal_verifier import verify_proposal_entity, verify_proposal_evidence

BIZ = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
INV = uuid.UUID("11111111-1111-4111-8111-111111111111")
CUST = uuid.UUID("22222222-2222-4222-8222-222222222222")
EXP = uuid.UUID("33333333-3333-4333-8333-333333333333")

BUSINESS = SimpleNamespace(id=BIZ, name="Verify Co", currency="INR", industry=None, fiscal_year_start_month=4)


def _invoice(**kw):
    base = dict(id=INV, customer_id=CUST, invoice_number="INV-9", invoice_date=date(2026, 10, 1),
                due_date=date(2026, 10, 31), amount_total=Decimal("1000.00"), amount_paid=Decimal("200.00"),
                currency="INR", status="sent", source_dataset=None, source_record_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _db(invoice=None, expense=None, business=BUSINESS):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = business

    def scalars(stmt):
        res = MagicMock()
        text = str(stmt)
        if "FROM invoices" in text:
            res.first.return_value = invoice
        elif "FROM expenses" in text:
            res.first.return_value = expense
        else:
            res.first.return_value = None
        return res

    db.scalars.side_effect = scalars
    return db


def _ev(metric, value, as_of="2026-11-30"):
    return {"tool": "t", "metric": metric, "value": value, "as_of": as_of}


# ----------------------------------------------------------------------------- #
# engine-backed metrics (previously crashed)
# ----------------------------------------------------------------------------- #

def test_invoice_days_overdue_is_verified_against_engine():
    db = _db(invoice=_invoice())
    ver, issues = verify_proposal_evidence(
        db, business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)},
        evidence=[_ev("invoice_days_overdue", 30), _ev("invoice_outstanding", "800.00")],
    )
    assert issues == []
    assert ver["status"] == "verified"
    assert all(c["passed"] for c in ver["checks"])


def test_invoice_days_overdue_mismatch_is_rejected():
    db = _db(invoice=_invoice())
    _ver, issues = verify_proposal_evidence(
        db, business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)}, evidence=[_ev("invoice_days_overdue", 45)],
    )
    assert issues[0].code == "EVIDENCE_MISMATCH"
    assert "engine has 30" in issues[0].message


def test_invoice_due_on_as_of_is_not_overdue():
    db = _db(invoice=_invoice(due_date=date(2026, 11, 30)))
    ver, issues = verify_proposal_evidence(
        db, business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)}, evidence=[_ev("invoice_days_overdue", 0)],
    )
    assert issues == [] and ver["status"] == "verified"


def test_foreign_currency_invoice_days_overdue_is_unverified_not_mismatch():
    db = _db(invoice=_invoice(currency="USD"))
    ver, issues = verify_proposal_evidence(
        db, business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)}, evidence=[_ev("invoice_days_overdue", 30)],
    )
    assert issues == []
    assert ver["status"] == "unverified"
    assert "foreign-currency" in ver["checks"][0]["detail"]


def test_category_total_uses_engine_and_normalised_category(monkeypatch):
    exps = [
        SimpleNamespace(id=uuid.uuid4(), vendor_id=None, transaction_id=None, expense_date=date(2026, 10, 5),
                        category="Office Supplies", amount=Decimal("1200.00"), currency="INR",
                        description="", source_dataset=None, source_record_id=None),
        SimpleNamespace(id=uuid.uuid4(), vendor_id=None, transaction_id=None, expense_date=date(2026, 10, 9),
                        category="supplies", amount=Decimal("300.00"), currency="INR",
                        description="", source_dataset=None, source_record_id=None),
        SimpleNamespace(id=uuid.uuid4(), vendor_id=None, transaction_id=None, expense_date=date(2026, 10, 9),
                        category="Rent", amount=Decimal("9000.00"), currency="INR",
                        description="", source_dataset=None, source_record_id=None),
    ]
    from backend.services import read_api

    monkeypatch.setattr(read_api, "fetch_expenses", lambda *a, **k: exps)
    payload = {"category": "office supplies", "date_from": "2026-10-01", "date_to": "2026-10-31", "note": "x"}
    ver, issues = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="expense_review", payload=payload,
        evidence=[_ev("category_total", "1500.00")],
    )
    assert issues == [], issues
    assert ver["status"] == "verified"

    _ver, bad = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="expense_review", payload=payload,
        evidence=[_ev("category_total", "1200.00")],
    )
    assert bad[0].code == "EVIDENCE_MISMATCH"


def _tenant_data():
    acc = SimpleNamespace(id=uuid.uuid4(), name="Bank", account_type="bank", currency="INR",
                          opening_balance=Decimal("50000"))
    cust = SimpleNamespace(id=CUST, name="Alpha", email="a@alpha.example.com", payment_terms_days=30)
    invs = [_invoice(), _invoice(id=uuid.uuid4(), invoice_number="INV-10", due_date=date(2026, 11, 20),
                                 amount_paid=Decimal("0"))]
    return build_finance_data(str(BIZ), BridgeInputs(business=BUSINESS, accounts=[acc], customers=[cust],
                                                      invoices=invs)).data


def test_overdue_total_count_and_projected_balance(monkeypatch):
    from backend.services import engine_data_bridge
    from finance_engine.forecasting import forecast_cash_flow

    fd = _tenant_data()
    monkeypatch.setattr(engine_data_bridge, "load_finance_data_from_db", lambda bid, db=None: fd)
    expected_proj = forecast_cash_flow(fd, date(2026, 11, 30), 31).projected_balance

    ver, issues = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="cash_flow_alert",
        payload={"alert_type": "low_cash", "threshold": "1000.00", "projected_date": "2026-12-31", "message": "m"},
        evidence=[_ev("overdue_total", "1800.00"), _ev("overdue_count", 2),
                  _ev("projected_balance", str(expected_proj))],
    )
    assert issues == [], issues
    assert ver["status"] == "verified"

    _ver, bad = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="cash_flow_alert",
        payload={"projected_date": "2026-12-31"}, evidence=[_ev("overdue_count", 5)],
    )
    assert bad[0].code == "EVIDENCE_MISMATCH"


def test_projected_balance_outside_horizon_is_unverified(monkeypatch):
    from backend.services import engine_data_bridge

    monkeypatch.setattr(engine_data_bridge, "load_finance_data_from_db", lambda bid, db=None: _tenant_data())
    ver, issues = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="cash_flow_alert",
        payload={"projected_date": "2026-11-01"}, evidence=[_ev("projected_balance", "1")],
    )
    assert issues == [] and ver["status"] == "unverified"


def test_engine_failure_is_unverified_not_a_crash(monkeypatch):
    from backend.services import engine_data_bridge

    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(engine_data_bridge, "load_finance_data_from_db", boom)
    ver, issues = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="other", payload={}, evidence=[_ev("overdue_total", "1")],
    )
    assert issues == []
    assert ver["checks"][0]["detail"] == "unverified: verification_error"


# ----------------------------------------------------------------------------- #
# malformed evidence
# ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("value", ["NaN", "Infinity", "abc", None, True])
def test_non_numeric_value_on_verifiable_metric_is_payload_invalid(value):
    _ver, issues = verify_proposal_evidence(
        _db(invoice=_invoice()), business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)}, evidence=[_ev("invoice_outstanding", value)],
    )
    assert issues[0].code == "PAYLOAD_INVALID"
    assert issues[0].field == "evidence[0].value"


def test_bad_as_of_is_payload_invalid():
    _ver, issues = verify_proposal_evidence(
        _db(invoice=_invoice()), business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV)}, evidence=[_ev("invoice_days_overdue", 30, as_of="30/11/2026")],
    )
    assert issues[0].code == "PAYLOAD_INVALID" and issues[0].field == "evidence[0].as_of"


def test_missing_context_is_unverified_with_reason():
    ver, issues = verify_proposal_evidence(
        _db(), business_id=BIZ, action_type="other", payload={}, evidence=[_ev("invoice_outstanding", "1")],
    )
    assert issues == []
    assert ver["status"] == "unverified"
    assert "invoice_id" in ver["checks"][0]["detail"]


# ----------------------------------------------------------------------------- #
# draft structure validation
# ----------------------------------------------------------------------------- #

def _reminder_draft(**payload_overrides):
    payload = {"invoice_id": str(INV), "to_email": "a@alpha.example.com", "subject": "S", "body": "B"}
    payload.update(payload_overrides)
    return {"action_type": "invoice_reminder_email", "title": "T", "rationale": "R", "payload": payload,
            "evidence": []}


@pytest.mark.parametrize("bad_value", [{"nested": 1}, [1, 2], float("nan"), float("inf"), False, "x" * 101])
def test_evidence_value_must_be_scalar_finite_and_short(bad_value):
    draft = _reminder_draft()
    draft["evidence"] = [{"tool": "t", "metric": "invoice_outstanding", "value": bad_value}]
    parsed, issues = validate_draft_structure(draft, agent_name="action_planner")
    assert parsed is None and issues[0].field == "evidence[0]"


@pytest.mark.parametrize("payload", [
    {"k": float("nan")}, {"k": {"inner": float("inf")}}, {"k": {1, 2}}, {"k": b"bytes"}, {"k": object()},
])
def test_other_payload_must_be_json_safe(payload):
    draft = {"action_type": "other", "title": "T", "rationale": "R", "payload": payload}
    parsed, issues = validate_draft_structure(draft, agent_name="action_planner")
    assert parsed is None
    assert issues[0].code == "PAYLOAD_INVALID" and issues[0].field.startswith("payload")


@pytest.mark.parametrize("threshold,projected", [("NaN", "2026-12-31"), ("Infinity", "2026-12-31"),
                                                 ("100.123", "2026-12-31"), ("100", "1999-01-01")])
def test_cash_flow_alert_threshold_and_date_bounds(threshold, projected):
    draft = {"action_type": "cash_flow_alert", "title": "T", "rationale": "R",
             "payload": {"alert_type": "low", "threshold": threshold, "projected_date": projected, "message": "m"}}
    parsed, issues = validate_draft_structure(draft, agent_name="action_planner")
    assert parsed is None and issues[0].code == "PAYLOAD_INVALID"


def test_expense_review_window_is_capped():
    draft = {"action_type": "expense_review", "title": "T", "rationale": "R",
             "payload": {"category": "Rent", "date_from": "2024-01-01", "date_to": "2026-01-01", "note": "n"}}
    parsed, issues = validate_draft_structure(draft, agent_name="action_planner")
    assert parsed is None and "366" in issues[0].message


# ----------------------------------------------------------------------------- #
# cc binding (anti-exfiltration)
# ----------------------------------------------------------------------------- #

def _entity_db(users=()):
    db = MagicMock()
    inv = _invoice()
    cust = SimpleNamespace(id=CUST, email="a@alpha.example.com", name="Alpha")

    def scalars(stmt):
        res = MagicMock()
        text = str(stmt)
        if "FROM invoices" in text:
            res.first.return_value = inv
        elif "FROM customers" in text:
            res.first.return_value = cust
        elif "FROM users" in text:
            res.all.return_value = [SimpleNamespace(email=u) for u in users]
        return res

    db.scalars.side_effect = scalars
    return db


def _entity(db, cc):
    return verify_proposal_entity(
        db, business_id=BIZ, action_type="invoice_reminder_email",
        payload={"invoice_id": str(INV), "to_email": "A@alpha.example.com", "cc": cc},
        related_entity_type="invoice", related_entity_id=INV,
    )


def test_cc_to_outside_address_is_rejected():
    issues = _entity(_entity_db(users=["owner@verify.example.com"]), ["attacker@evil.example.com"])
    assert issues[0].code == "PAYLOAD_RECIPIENT_MISMATCH" and issues[0].field == "payload.cc[0]"


def test_cc_to_business_user_is_allowed():
    assert _entity(_entity_db(users=["Owner@Verify.example.com"]), ["owner@verify.example.com"]) == []


def test_cc_duplicating_to_email_is_rejected():
    issues = _entity(_entity_db(), ["a@alpha.example.com"])
    assert issues[0].code == "PAYLOAD_INVALID"


def test_no_cc_still_passes():
    assert _entity(_entity_db(), None) == []


# ----------------------------------------------------------------------------- #
# action planner proposal adapter
# ----------------------------------------------------------------------------- #

def _planner_proposal(**kw):
    base = {
        "proposal_id": f"{BIZ}:{INV}:2026-11-30",
        "action_type": "send_payment_reminder",
        "target": str(INV),
        "payload": {"invoice_id": str(INV), "customer_id": str(CUST), "due_date": "2026-10-31",
                    "amount": 800.0, "days_overdue": 30, "currency": "INR", "message_preview": "..."},
        "rationale": "Invoice is 30 days overdue with an outstanding balance of INR 800.0.",
        "requires_approval": True,
        "status": "pending",
        "business_id": str(BIZ),
        "evidence": ["get_overdue_invoices", "2026-11-30"],
    }
    base.update(kw)
    return base


def test_planner_proposal_is_adapted_and_passes_validation_and_verification():
    db = _entity_db()
    draft, issues = adapt_agent_draft(db, business_id=BIZ, raw_draft=_planner_proposal())
    assert issues == []
    assert draft["action_type"] == "invoice_reminder_email"
    assert draft["payload"]["to_email"] == "a@alpha.example.com"  # from the customer on file
    assert draft["idempotency_key"] == f"{BIZ}:{INV}:2026-11-30"
    assert {e["metric"] for e in draft["evidence"]} == {"invoice_outstanding", "invoice_days_overdue"}

    parsed, struct_issues = validate_draft_structure(draft, agent_name="action_planner")
    assert struct_issues == []
    ver, ev_issues = verify_proposal_evidence(
        _db(invoice=_invoice()), business_id=BIZ, action_type=parsed["action_type"],
        payload=parsed["payload"], evidence=parsed["evidence"],
    )
    assert ev_issues == [] and ver["status"] == "verified"


def test_planner_proposal_with_wrong_amount_fails_verification():
    draft, _ = adapt_agent_draft(_entity_db(), business_id=BIZ, raw_draft=_planner_proposal(
        payload={"invoice_id": str(INV), "amount": 999.0, "days_overdue": 30, "currency": "INR"}))
    parsed, _ = validate_draft_structure(draft, agent_name="action_planner")
    _ver, ev_issues = verify_proposal_evidence(
        _db(invoice=_invoice()), business_id=BIZ, action_type=parsed["action_type"],
        payload=parsed["payload"], evidence=parsed["evidence"],
    )
    assert ev_issues[0].code == "EVIDENCE_MISMATCH"


def test_planner_proposal_for_other_tenant_is_rejected():
    _d, issues = adapt_agent_draft(_entity_db(), business_id=BIZ,
                                   raw_draft=_planner_proposal(business_id=str(uuid.uuid4())))
    assert issues[0].field == "business_id"


def test_planner_proposal_with_non_uuid_invoice_is_rejected():
    _d, issues = adapt_agent_draft(_entity_db(), business_id=BIZ, raw_draft=_planner_proposal(
        target="inv-1002", payload={"invoice_id": "inv-1002"}))
    assert issues[0].code == "PAYLOAD_INVALID"


def test_planner_proposal_without_customer_email_is_rejected():
    db = MagicMock()

    def scalars(stmt):
        res = MagicMock()
        res.first.return_value = _invoice() if "FROM invoices" in str(stmt) else SimpleNamespace(email=None, name="X")
        return res

    db.scalars.side_effect = scalars
    _d, issues = adapt_agent_draft(db, business_id=BIZ, raw_draft=_planner_proposal())
    assert issues[0].code == "PAYLOAD_RECIPIENT_MISMATCH"


def test_contract_drafts_pass_through_unchanged():
    draft = _reminder_draft()
    out, issues = adapt_agent_draft(MagicMock(), business_id=BIZ, raw_draft=draft)
    assert out is draft and issues == []
    assert not is_legacy_agent_draft(draft)


def test_pydantic_planner_proposal_is_accepted():
    from graph.state.models import ActionProposal

    model = ActionProposal(**_planner_proposal())
    draft, issues = adapt_agent_draft(_entity_db(), business_id=BIZ, raw_draft=model)
    assert issues == [] and draft["action_type"] == "invoice_reminder_email"
