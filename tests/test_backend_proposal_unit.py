"""
Unit tests for Day 10 Action Proposals (no database required).
Covers state machine transitions, risk floors, canonical SHA-256,
strict payload validation, fake-clock lazy expiry, audit metadata rules,
and entity/evidence validation with mocked DB sessions.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
import uuid

import pytest

from backend.core.config import settings
from backend.models.constants import (
    PROPOSAL_ALLOWED_TRANSITIONS,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_CANCELLED,
    PROPOSAL_STATUS_EXECUTED,
    PROPOSAL_STATUS_EXPIRED,
    PROPOSAL_STATUS_FAILED,
    PROPOSAL_STATUS_PENDING,
    PROPOSAL_STATUS_REJECTED,
    PROPOSAL_STATUSES,
)
from backend.services.proposal_intake_service import build_proposal_audit_metadata, persist_drafts
from backend.services.proposal_service import apply_lazy_expiry_if_needed
from backend.services.proposal_validation import (
    ERR_AGENT_NOT_ALLOWED,
    ERR_PAYLOAD_INVALID,
    compute_fallback_idempotency_key,
    compute_payload_sha256,
    enforce_risk_floor,
    validate_draft_structure,
)
from backend.services.proposal_verifier import verify_proposal_entity, verify_proposal_evidence


def test_state_machine_all_allowed_and_disallowed_transitions():
    expected_allowed = {
        PROPOSAL_STATUS_PENDING: {
            PROPOSAL_STATUS_APPROVED,
            PROPOSAL_STATUS_REJECTED,
            PROPOSAL_STATUS_EXPIRED,
            PROPOSAL_STATUS_CANCELLED,
        },
        PROPOSAL_STATUS_APPROVED: {
            PROPOSAL_STATUS_EXECUTED,
            PROPOSAL_STATUS_FAILED,
        },
        PROPOSAL_STATUS_REJECTED: set(),
        PROPOSAL_STATUS_EXECUTED: set(),
        PROPOSAL_STATUS_FAILED: set(),
        PROPOSAL_STATUS_EXPIRED: set(),
        PROPOSAL_STATUS_CANCELLED: set(),
    }
    assert set(PROPOSAL_ALLOWED_TRANSITIONS.keys()) == set(PROPOSAL_STATUSES)
    for src in PROPOSAL_STATUSES:
        for dst in PROPOSAL_STATUSES:
            is_allowed = dst in PROPOSAL_ALLOWED_TRANSITIONS[src]
            assert is_allowed == (dst in expected_allowed[src])


def test_risk_floor_enforcement():
    assert enforce_risk_floor("invoice_reminder_email", "low") == "medium"
    assert enforce_risk_floor("invoice_reminder_email", "high") == "high"
    assert enforce_risk_floor("other", "low") == "medium"
    assert enforce_risk_floor("expense_review", "low") == "low"
    assert enforce_risk_floor("cash_flow_alert", "low") == "low"
    assert enforce_risk_floor("cash_flow_alert", None) == "medium"


def test_canonical_payload_hashing_determinism():
    uid = uuid.UUID("11111111-1111-4111-8111-111111111111")
    d = date(2026, 11, 30)
    p1 = {"b": Decimal("123.45"), "a": uid, "c": d, "u": "₹500"}
    p2 = {"u": "₹500", "c": d, "a": uid, "b": Decimal("123.45")}
    assert compute_payload_sha256(p1) == compute_payload_sha256(p2)
    assert len(compute_payload_sha256(p1)) == 64


def test_payload_validation_rules():
    inv_id = str(uuid.uuid4())
    # CR/LF in subject rejected
    parsed, issues = validate_draft_structure(
        {
            "action_type": "invoice_reminder_email",
            "title": "Remind customer",
            "rationale": "Overdue",
            "payload": {
                "invoice_id": inv_id,
                "to_email": "cust@example.com",
                "subject": "Bad\r\nSubject",
                "body": "Hello",
            },
        },
        agent_name="action_planner",
    )
    assert parsed is None
    assert any(i.code == ERR_PAYLOAD_INVALID and "subject" in i.field for i in issues)

    # Invalid email & extra field rejected
    parsed, issues = validate_draft_structure(
        {
            "action_type": "invoice_reminder_email",
            "title": "Remind",
            "rationale": "Overdue",
            "payload": {
                "invoice_id": inv_id,
                "to_email": "not-an-email",
                "subject": "OK",
                "body": "Hello",
                "unexpected": 1,
            },
        },
        agent_name="action_planner",
    )
    assert parsed is None
    assert any(i.code == ERR_PAYLOAD_INVALID for i in issues)

    # Oversize body (>5000) rejected
    parsed, issues = validate_draft_structure(
        {
            "action_type": "invoice_reminder_email",
            "title": "Remind",
            "rationale": "Overdue",
            "payload": {
                "invoice_id": inv_id,
                "to_email": "a@b.com",
                "subject": "OK",
                "body": "x" * 5001,
            },
        },
        agent_name="action_planner",
    )
    assert parsed is None
    assert any(i.code == ERR_PAYLOAD_INVALID for i in issues)

    # Nesting depth > 3 for 'other' rejected
    parsed, issues = validate_draft_structure(
        {
            "action_type": "other",
            "title": "Deep",
            "rationale": "Test",
            "payload": {"a": {"b": {"c": {"d": 1}}}},
        },
        agent_name="action_planner",
    )
    assert parsed is None
    assert any(i.code == ERR_PAYLOAD_INVALID for i in issues)

    # Disallowed agent rejected
    parsed, issues = validate_draft_structure(
        {"action_type": "other", "title": "x", "rationale": "y", "payload": {"k": 1}},
        agent_name="rogue_agent",
    )
    assert parsed is None
    assert issues[0].code == ERR_AGENT_NOT_ALLOWED

    # Server-controlled field rejected
    parsed, issues = validate_draft_structure(
        {
            "action_type": "other",
            "title": "x",
            "rationale": "y",
            "status": "approved",
            "business_id": str(uuid.uuid4()),
            "requires_approval": False,
            "payload": {"k": 1},
        },
        agent_name="action_planner",
    )
    assert parsed is None
    assert all(i.code == ERR_PAYLOAD_INVALID for i in issues)


def test_idempotency_key_derivation_and_lazy_expiry_fake_clock():
    ent = uuid.UUID("22222222-2222-4222-8222-222222222222")
    k1 = compute_fallback_idempotency_key("invoice_reminder_email", ent, "abc")
    k2 = compute_fallback_idempotency_key("invoice_reminder_email", ent, "abc")
    k3 = compute_fallback_idempotency_key("invoice_reminder_email", ent, "def")
    assert k1 == k2 and k1 != k3 and k1.startswith("srv:")

    db = MagicMock()
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    prop = SimpleNamespace(
        id=uuid.uuid4(),
        business_id=uuid.uuid4(),
        status=PROPOSAL_STATUS_PENDING,
        expires_at=now - timedelta(minutes=1),
        action_type="other",
        risk_level="medium",
        related_entity_type=None,
        related_entity_id=None,
    )
    assert apply_lazy_expiry_if_needed(db, prop, now=now) is True
    assert prop.status == PROPOSAL_STATUS_EXPIRED


def test_audit_metadata_builder_excludes_sensitive_content():
    meta = build_proposal_audit_metadata(
        action_type="invoice_reminder_email",
        risk_level="medium",
        from_status="pending",
        to_status="approved",
        has_note=True,
        executor_mode="dry_run",
    )
    assert set(meta.keys()) == {
        "action_type",
        "risk_level",
        "from_status",
        "to_status",
        "has_note",
        "executor_mode",
    }


def test_verifier_rejects_foreign_paid_recipient_mismatch_and_evidence_mismatch():
    biz_id = uuid.uuid4()
    inv_id = uuid.uuid4()
    cust_id = uuid.uuid4()

    # 1. Foreign / missing invoice -> ENTITY_NOT_FOUND
    db_missing = MagicMock()
    db_missing.scalars.return_value.first.return_value = None
    issues = verify_proposal_entity(
        db_missing,
        business_id=biz_id,
        action_type="invoice_reminder_email",
        payload={"invoice_id": str(inv_id), "to_email": "a@b.com"},
        related_entity_type="invoice",
        related_entity_id=inv_id,
    )
    assert issues[0].code == "ENTITY_NOT_FOUND"

    # 2. Paid invoice -> ENTITY_NOT_ACTIONABLE
    db_paid = MagicMock()
    db_paid.scalars.return_value.first.return_value = SimpleNamespace(
        id=inv_id,
        customer_id=cust_id,
        status="paid",
        amount_total=Decimal("100.00"),
        amount_paid=Decimal("100.00"),
    )
    issues = verify_proposal_entity(
        db_paid,
        business_id=biz_id,
        action_type="invoice_reminder_email",
        payload={"invoice_id": str(inv_id), "to_email": "a@b.com"},
        related_entity_type="invoice",
        related_entity_id=inv_id,
    )
    assert issues[0].code == "ENTITY_NOT_ACTIONABLE"

    # 3. Recipient mismatch -> PAYLOAD_RECIPIENT_MISMATCH
    db_rec = MagicMock()
    db_rec.scalars.return_value.first.side_effect = [
        SimpleNamespace(
            id=inv_id,
            customer_id=cust_id,
            status="overdue",
            amount_total=Decimal("100.00"),
            amount_paid=Decimal("20.00"),
        ),
        SimpleNamespace(id=cust_id, email="real@customer.com"),
    ]
    issues = verify_proposal_entity(
        db_rec,
        business_id=biz_id,
        action_type="invoice_reminder_email",
        payload={"invoice_id": str(inv_id), "to_email": "attacker@evil.com"},
        related_entity_type="invoice",
        related_entity_id=inv_id,
    )
    assert issues[0].code == "PAYLOAD_RECIPIENT_MISMATCH"

    # 4. Evidence mismatch -> EVIDENCE_MISMATCH; unknown metric -> unverified
    db_ev = MagicMock()
    db_ev.query.return_value.filter.return_value.first.return_value = SimpleNamespace(currency="INR", name="B", fiscal_year_start_month=4)
    db_ev.scalars.return_value.first.return_value = SimpleNamespace(
        id=inv_id,
        amount_total=Decimal("100.00"),
        amount_paid=Decimal("20.00"),
    )
    ver, ev_issues = verify_proposal_evidence(
        db_ev,
        business_id=biz_id,
        action_type="invoice_reminder_email",
        payload={"invoice_id": str(inv_id)},
        evidence=[{"tool": "t", "metric": "invoice_outstanding", "value": "999.00"}],
    )
    assert ev_issues[0].code == "EVIDENCE_MISMATCH"

    db_unk = MagicMock()
    db_unk.query.return_value.filter.return_value.first.return_value = None
    ver_unk, unk_issues = verify_proposal_evidence(
        db_unk,
        business_id=biz_id,
        action_type="other",
        payload={},
        evidence=[{"tool": "custom", "metric": "custom_metric", "value": "42"}],
    )
    assert unk_issues == []
    assert ver_unk["status"] == "unverified"


def test_intake_pending_cap_and_duplicate_with_mock_db(monkeypatch):
    monkeypatch.setattr(settings, "ACTION_MAX_PENDING_PER_BUSINESS", 1)
    db = MagicMock()
    # pending_count = 1, existing idempotency match = None
    db.scalar.return_value = 1
    db.scalars.return_value.first.return_value = None

    res = persist_drafts(
        db,
        business_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        drafts=[{
            "action_type": "other",
            "title": "Over cap",
            "rationale": "Cap test",
            "payload": {"k": "v"},
        }],
        agent_name="action_planner",
    )
    assert res["created"] == []
    assert res["rejected"][0]["errors"][0]["code"] == "PENDING_LIMIT_REACHED"
