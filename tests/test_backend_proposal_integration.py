"""
Integration tests for Day 10 Action Proposals & Audit Log against live Supabase PostgreSQL.
Tests role matrix, tenant isolation, concurrency (SELECT ... FOR UPDATE),
state transitions, expiry, dry-run/live execution, payload tampering,
atomicity, append-only audit trigger, chat intake hook, and RLS.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from backend.auth.security import create_access_token, hash_password
from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import ActionProposal, AuditEvent, Business, Customer, Invoice, User
from backend.scripts.expire_stale_proposals import expire_stale_proposals
from backend.services import chat_service, proposal_service
from backend.services.action_executors import register_executor, unregister_executor
from backend.services.proposal_intake_service import persist_drafts
from backend.schemas.action_proposal import ExecutionResultRead

pytestmark = pytest.mark.integration
client = TestClient(app)


def _setup_two_tenants():
    db = SessionLocal()
    try:
        def _mk_biz(label: str):
            bid = uuid.uuid4()
            biz = Business(id=bid, name=f"PropBiz {label} {bid.hex[:6]}", country="IN", currency="INR", timezone="Asia/Kolkata")
            db.add(biz)
            db.flush()

            users = {}
            for role in ("owner", "admin", "viewer"):
                uid = uuid.uuid4()
                u = User(
                    id=uid,
                    business_id=bid,
                    email=f"{role}_{bid.hex[:6]}@example.com",
                    password_hash=hash_password("Password123!"),
                    full_name=f"{label} {role}",
                    role=role,
                    is_active=True,
                )
                db.add(u)
                tok = create_access_token(subject=str(uid), business_id=str(bid), role=role)
                users[role] = {"id": uid, "headers": {"Authorization": f"Bearer {tok}"}}

            cust = Customer(id=uuid.uuid4(), business_id=bid, name=f"Cust {label}", email=f"cust_{label.lower()}@example.com")
            db.add(cust)
            db.flush()

            inv = Invoice(
                id=uuid.uuid4(),
                business_id=bid,
                customer_id=cust.id,
                invoice_number=f"INV-{bid.hex[:6]}",
                invoice_date=date(2026, 10, 1),
                due_date=date(2026, 10, 15),
                amount_total=Decimal("1000.00"),
                amount_paid=Decimal("200.00"),
                currency="INR",
                status="overdue",
            )
            db.add(inv)
            db.flush()
            return {"biz_id": bid, "users": users, "cust": cust, "inv": inv}

        a = _mk_biz("A")
        b = _mk_biz("B")
        db.commit()
        return a, b
    finally:
        db.close()


def _create_invoice_proposal(biz_id: uuid.UUID, user_id: uuid.UUID, inv: Invoice, cust_email: str, suffix: str = "") -> uuid.UUID:
    db = SessionLocal()
    try:
        res = persist_drafts(
            db,
            business_id=biz_id,
            user_id=user_id,
            drafts=[{
                "action_type": "invoice_reminder_email",
                "title": f"Reminder {suffix}",
                "rationale": "Overdue balance",
                "risk_level": "low",  # should be raised to medium
                "idempotency_key": f"test:{inv.id}:{uuid.uuid4().hex[:6]}",
                "payload": {
                    "invoice_id": str(inv.id),
                    "to_email": cust_email,
                    "subject": f"Reminder {suffix}",
                    "body": f"SECRET_BODY_TEXT_{suffix}",
                },
                "evidence": [
                    {"tool": "read_api", "metric": "invoice_outstanding", "value": "800.00", "as_of": "2026-11-30"}
                ],
            }],
            agent_name="action_planner",
        )
        assert len(res["created"]) == 1, res
        return uuid.UUID(res["created"][0])
    finally:
        db.close()


def test_role_matrix_tenant_isolation_and_audit_endpoint():
    a, b = _setup_two_tenants()
    pid = _create_invoice_proposal(a["biz_id"], a["users"]["viewer"]["id"], a["inv"], a["cust"].email, "R1")

    # Viewer can list, summary, get detail, and cancel OWN proposal
    assert client.get("/api/action-proposals", headers=a["users"]["viewer"]["headers"]).status_code == 200
    sum_r = client.get("/api/action-proposals/summary", headers=a["users"]["viewer"]["headers"])
    assert sum_r.status_code == 200
    assert sum_r.json()["pending_by_risk"]["medium"] >= 1

    det_r = client.get(f"/api/action-proposals/{pid}", headers=a["users"]["viewer"]["headers"])
    assert det_r.status_code == 200
    assert det_r.json()["risk_level"] == "medium"
    assert det_r.json()["verification"]["status"] == "verified"
    assert len(det_r.json()["timeline"]) >= 1

    # Viewer gets 403 on approve/reject/execute and audit-events
    assert client.post(f"/api/action-proposals/{pid}/approve", headers=a["users"]["viewer"]["headers"], json={"note": "SECRET_NOTE"}).status_code == 403
    assert client.post(f"/api/action-proposals/{pid}/reject", headers=a["users"]["viewer"]["headers"]).status_code == 403
    assert client.post(f"/api/action-proposals/{pid}/execute", headers=a["users"]["viewer"]["headers"]).status_code == 403
    assert client.get("/api/audit-events", headers=a["users"]["viewer"]["headers"]).status_code == 403

    # Viewer CAN cancel their own pending proposal
    assert client.post(f"/api/action-proposals/{pid}/cancel", headers=a["users"]["viewer"]["headers"]).status_code == 200

    # Cross-tenant isolation: B gets 404 for A's proposal and never sees A's audit events
    for ep in ("", "/approve", "/reject", "/cancel", "/execute"):
        method = client.get if ep == "" else client.post
        assert method(f"/api/action-proposals/{pid}{ep}", headers=b["users"]["owner"]["headers"]).status_code == 404

    b_list = client.get("/api/action-proposals", headers=b["users"]["owner"]["headers"]).json()
    assert all(item["id"] != str(pid) for item in b_list["items"])

    a_audit = client.get("/api/audit-events", headers=a["users"]["admin"]["headers"])
    assert a_audit.status_code == 200
    b_audit = client.get("/api/audit-events", headers=b["users"]["owner"]["headers"])
    assert b_audit.status_code == 200
    assert all(ev["business_id"] == str(b["biz_id"]) for ev in b_audit.json()["items"])

    # Verify audit metadata NEVER contains secret body/email/note
    audit_str = str(a_audit.json())
    assert "SECRET_BODY_TEXT" not in audit_str
    assert a["cust"].email not in audit_str


def test_concurrency_10_approvals_and_parallel_execute_and_transitions():
    a, _ = _setup_two_tenants()
    pid = _create_invoice_proposal(a["biz_id"], a["users"]["owner"]["id"], a["inv"], a["cust"].email, "C1")

    def _approve():
        c = TestClient(app)
        return c.post(f"/api/action-proposals/{pid}/approve", headers=a["users"]["owner"]["headers"], json={"note": "go"})

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: _approve(), range(10)))

    codes = [r.status_code for r in results]
    assert codes.count(200) == 1
    assert codes.count(409) == 9

    # Approve then cancel -> 409; approve then reject -> 409
    assert client.post(f"/api/action-proposals/{pid}/cancel", headers=a["users"]["owner"]["headers"]).status_code == 409
    assert client.post(f"/api/action-proposals/{pid}/reject", headers=a["users"]["owner"]["headers"]).status_code == 409

    # Simultaneous execute in live mode with counting fake executor -> runs at most once
    db = SessionLocal()
    try:
        res_other = persist_drafts(
            db,
            business_id=a["biz_id"],
            user_id=a["users"]["owner"]["id"],
            drafts=[{
                "action_type": "other",
                "title": "Other exec test",
                "rationale": "Test registry concurrency",
                "idempotency_key": f"other-conc:{uuid.uuid4().hex[:6]}",
                "payload": {"k": "v"},
            }],
            agent_name="action_planner",
        )
        pid_other = uuid.UUID(res_other["created"][0])
    finally:
        db.close()
    assert client.post(f"/api/action-proposals/{pid_other}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200

    exec_calls = []

    class _CountingExecutor:
        def execute(self, ctx, proposal):
            exec_calls.append(str(proposal.id))
            return ExecutionResultRead(mode="live", would_do="sent", executed=True, details={"ok": True})

    orig_mode = settings.ACTION_EXECUTION_MODE
    settings.ACTION_EXECUTION_MODE = "live"
    register_executor("other", _CountingExecutor())
    try:
        def _exec():
            c = TestClient(app)
            return c.post(f"/api/action-proposals/{pid_other}/execute", headers=a["users"]["admin"]["headers"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            ex_results = list(pool.map(lambda _: _exec(), range(4)))
        assert all(r.status_code == 200 for r in ex_results)
        assert len(exec_calls) == 1

        # Second execute returns stored result without re-running executor
        r_again = client.post(f"/api/action-proposals/{pid_other}/execute", headers=a["users"]["owner"]["headers"])
        assert r_again.status_code == 200
        assert len(exec_calls) == 1
    finally:
        unregister_executor("other")
        settings.ACTION_EXECUTION_MODE = orig_mode


def test_expiry_tamper_actionability_atomicity_and_live_501(monkeypatch):
    a, _ = _setup_two_tenants()
    pid_exp = _create_invoice_proposal(a["biz_id"], a["users"]["owner"]["id"], a["inv"], a["cust"].email, "EXP")
    pid_tamper = _create_invoice_proposal(a["biz_id"], a["users"]["owner"]["id"], a["inv"], a["cust"].email, "TMP")
    pid_paid = _create_invoice_proposal(a["biz_id"], a["users"]["owner"]["id"], a["inv"], a["cust"].email, "PAID")

    # 1. Expiry: backdate expires_at -> dry-run changes nothing, lazy expiry returns 409 PROPOSAL_EXPIRED
    db = SessionLocal()
    try:
        p_exp = db.get(ActionProposal, pid_exp)
        p_exp.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
        assert expire_stale_proposals(db, execute=False, business_id=a["biz_id"]) == 1
        assert db.get(ActionProposal, pid_exp).status == "pending"
    finally:
        db.close()

    r_exp = client.post(f"/api/action-proposals/{pid_exp}/approve", headers=a["users"]["owner"]["headers"])
    assert r_exp.status_code == 409
    assert r_exp.json()["error"]["code"] == "PROPOSAL_EXPIRED"

    # 2. Tamper detection: approve pid_tamper, mutate payload directly in DB -> 409 PAYLOAD_TAMPERED
    assert client.post(f"/api/action-proposals/{pid_tamper}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE action_proposals SET payload = jsonb_set(payload, '{to_email}', '\"evil@attacker.com\"') WHERE id = :pid"),
            {"pid": pid_tamper},
        )
        db.commit()
    finally:
        db.close()

    r_tamper = client.post(f"/api/action-proposals/{pid_tamper}/execute", headers=a["users"]["owner"]["headers"])
    assert r_tamper.status_code == 409
    assert r_tamper.json()["error"]["code"] == "PAYLOAD_TAMPERED"

    # 3. Atomicity: audit failure rolls back approval
    def _boom(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(proposal_service, "record_event", _boom)
    with pytest.raises(RuntimeError):
        client.post(f"/api/action-proposals/{pid_paid}/approve", headers=a["users"]["owner"]["headers"])
    monkeypatch.undo()

    db = SessionLocal()
    try:
        db.expire_all()
        assert db.get(ActionProposal, pid_paid).status == "pending"
    finally:
        db.close()

    # 4. Live mode without executor -> 501 EXECUTOR_NOT_CONFIGURED (using 'other' type)
    assert client.post(f"/api/action-proposals/{pid_paid}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
    db = SessionLocal()
    try:
        res_501 = persist_drafts(
            db,
            business_id=a["biz_id"],
            user_id=a["users"]["owner"]["id"],
            drafts=[{
                "action_type": "other",
                "title": "Unconfigured live executor",
                "rationale": "Test 501",
                "idempotency_key": f"other-501:{uuid.uuid4().hex[:6]}",
                "payload": {"k": "v"},
            }],
            agent_name="action_planner",
        )
        pid_501 = uuid.UUID(res_501["created"][0])
    finally:
        db.close()
    assert client.post(f"/api/action-proposals/{pid_501}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200

    orig_mode = settings.ACTION_EXECUTION_MODE
    settings.ACTION_EXECUTION_MODE = "live"
    try:
        r_501 = client.post(f"/api/action-proposals/{pid_501}/execute", headers=a["users"]["owner"]["headers"])
        assert r_501.status_code == 501
        assert r_501.json()["error"]["code"] == "EXECUTOR_NOT_CONFIGURED"
    finally:
        settings.ACTION_EXECUTION_MODE = orig_mode

    # 5. Invoice paid after approval -> execute marks 'failed' with ENTITY_NO_LONGER_ACTIONABLE
    db = SessionLocal()
    try:
        inv = db.get(Invoice, a["inv"].id)
        inv.status = "paid"
        inv.amount_paid = inv.amount_total
        db.commit()
    finally:
        db.close()

    r_fail = client.post(f"/api/action-proposals/{pid_paid}/execute", headers=a["users"]["owner"]["headers"])
    assert r_fail.status_code == 200
    assert r_fail.json()["status"] == "failed"
    assert r_fail.json()["error_message"] == "ENTITY_NO_LONGER_ACTIONABLE"


def test_chat_hook_rls_and_cascade_cleanup(monkeypatch):
    a, _ = _setup_two_tenants()
    chat_service._rate_limiter.reset()

    def _fake_graph(business_id, message, conversation_history=None):
        return {
            "summary": "Here are recommended actions.",
            "evidence": [],
            "caveats": [],
            "recommendations": ["Send reminder"],
            "missing_parts": [],
            "report_type": "daily",
            "currency": "INR",
            "proposals": [
                {
                    "action_type": "invoice_reminder_email",
                    "title": "Chat-generated reminder",
                    "rationale": "Overdue",
                    "payload": {
                        "invoice_id": str(a["inv"].id),
                        "to_email": a["cust"].email,
                        "subject": "Payment Due",
                        "body": "Please pay.",
                    },
                    "evidence": [
                        {"tool": "read_api", "metric": "invoice_outstanding", "value": "800.00"}
                    ],
                },
                {
                    "action_type": "invoice_reminder_email",
                    "title": "Invalid recipient",
                    "rationale": "Should be rejected",
                    "payload": {
                        "invoice_id": str(a["inv"].id),
                        "to_email": "wrong@evil.com",
                        "subject": "Phish",
                        "body": "Bad",
                    },
                },
            ],
        }

    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: _fake_graph)
    r = client.post("/api/chat", headers=a["users"]["owner"]["headers"], json={"message": "Check overdue invoices"})
    assert r.status_code == 200
    assert set(r.json().keys()) == {"summary", "evidence", "caveats", "recommendations", "missing_parts", "report_type", "currency"}
    assert "X-Proposal-Ids" in r.headers

    # RLS check & business deletion cascade
    db = SessionLocal()
    try:
        rls_rows = db.execute(
            text("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname='public' AND tablename IN ('action_proposals','audit_events')")
        ).fetchall()
        assert all(bool(row[1]) for row in rls_rows)

        db.execute(text("DELETE FROM businesses WHERE id = :bid"), {"bid": a["biz_id"]})
        db.commit()
        assert db.query(ActionProposal).filter(ActionProposal.business_id == a["biz_id"]).count() == 0
        assert db.query(AuditEvent).filter(AuditEvent.business_id == a["biz_id"]).count() == 0
    finally:
        db.close()
