"""
Integration tests for Day 11 Mock Bank Sync & Email Outbox/Adapter against live Supabase PostgreSQL.
Never calls OpenAI and never opens a real SMTP connection (uses CountingFakeProvider).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import shutil
import threading
import time
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from backend.auth.security import create_access_token, hash_password
from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.integrations.email.executor import set_email_provider_override
from backend.integrations.email.provider import SendResult
from backend.main import app
from backend.models import (
    Account,
    ActionProposal,
    AuditEvent,
    Business,
    Customer,
    EmailOutbox,
    IntegrationConnection,
    Invoice,
    Transaction,
    User,
)
from backend.scripts.reconcile_email_outbox import reconcile_stale_outbox
from backend.services.proposal_intake_service import persist_drafts

pytestmark = pytest.mark.integration
client = TestClient(app)


class CountingFakeProvider:
    def __init__(self, outcome: str = "sent", delay: float = 0.0):
        self.outcome = outcome
        self.delay = delay
        self.calls = []
        self._lock = threading.Lock()

    def send(self, message):
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            self.calls.append(message.to_email)
        if self.outcome == "sent":
            return SendResult(status="sent", provider_message_id=f"fake-msg-{len(self.calls)}", mode_label="email_sent_smtp")
        if self.outcome == "unknown":
            return SendResult(status="unknown", error_code="DELIVERY_UNKNOWN", error_message="Simulated timeout", mode_label="email_sent_smtp")
        return SendResult(status="failed", error_code="SMTP_REJECTED", error_message="Simulated bounce", mode_label="email_sent_smtp")


def _setup_tenant(label: str):
    db = SessionLocal()
    try:
        bid = uuid.uuid4()
        biz = Business(id=bid, name=f"Day11 {label} {bid.hex[:6]}", country="IN", currency="INR", timezone="Asia/Kolkata")
        db.add(biz)
        db.flush()
        users = {}
        for role in ("owner", "admin", "viewer"):
            uid = uuid.uuid4()
            db.add(
                User(
                    id=uid,
                    business_id=bid,
                    email=f"d11_{role}_{bid.hex[:6]}@example.com",
                    password_hash=hash_password("Password123!"),
                    full_name=f"{label} {role}",
                    role=role,
                    is_active=True,
                )
            )
            tok = create_access_token(subject=str(uid), business_id=str(bid), role=role)
            users[role] = {"id": uid, "headers": {"Authorization": f"Bearer {tok}"}}

        cust = Customer(id=uuid.uuid4(), business_id=bid, name=f"Cust {label}", email=f"cust_{bid.hex[:6]}@example.com")
        db.add(cust)
        db.flush()
        inv = Invoice(
            id=uuid.uuid4(),
            business_id=bid,
            customer_id=cust.id,
            invoice_number=f"INV-{bid.hex[:6]}",
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 10, 15),
            amount_total=Decimal("2500.00"),
            amount_paid=Decimal("500.00"),
            currency="INR",
            status="overdue",
        )
        db.add(inv)
        db.commit()
        return {"biz_id": bid, "users": users, "cust": cust, "inv": inv}
    finally:
        db.close()


def _cleanup_tenant(biz_id: uuid.UUID):
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM businesses WHERE id = :bid"), {"bid": biz_id})
        db.commit()
    finally:
        db.close()
    proc_dir = Path("data") / "processed" / str(biz_id)
    if proc_dir.exists():
        shutil.rmtree(proc_dir, ignore_errors=True)


def test_mock_bank_sync_dedup_extension_isolation_concurrency_and_faults(monkeypatch):
    a = _setup_tenant("A")
    b = _setup_tenant("B")
    try:
        # Viewer -> 403
        assert client.post("/api/integrations/mock-bank/sync", headers=a["users"]["viewer"]["headers"], json={}).status_code == 403

        # 1. First sync on fixed window
        r1 = client.post(
            "/api/integrations/mock-bank/sync",
            headers=a["users"]["owner"]["headers"],
            json={"date_from": "2026-11-01", "date_to": "2026-11-05"},
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["status"] == "completed"
        assert b1["totals"]["inserted"] == b1["totals"]["fetched"]
        assert b1["processed_files_written"] is True
        assert (Path("data") / "processed" / str(a["biz_id"]) / "manifest.json").exists()

        # Status check (viewer allowed)
        st = client.get("/api/integrations/status", headers=a["users"]["viewer"]["headers"])
        assert st.status_code == 200
        assert st.json()[0]["account_count"] == 2

        # 2. Re-sync identical window -> no_new_transactions, inserted=0
        r2 = client.post(
            "/api/integrations/mock-bank/sync",
            headers=a["users"]["owner"]["headers"],
            json={"date_from": "2026-11-01", "date_to": "2026-11-05"},
        )
        assert r2.status_code == 200
        assert r2.json()["status"] == "no_new_transactions"
        assert r2.json()["totals"]["inserted"] == 0

        # 3. Extended window appends only new rows
        r3 = client.post(
            "/api/integrations/mock-bank/sync",
            headers=a["users"]["owner"]["headers"],
            json={"date_from": "2026-11-01", "date_to": "2026-11-07"},
        )
        assert r3.status_code == 200
        assert r3.json()["totals"]["inserted"] > 0
        assert r3.json()["totals"]["duplicates"] == b1["totals"]["fetched"]

        # 4. Fault injection only in local
        monkeypatch.setattr(settings, "ENVIRONMENT", "local")
        r_fault = client.post(
            "/api/integrations/mock-bank/sync",
            headers=a["users"]["owner"]["headers"],
            json={"date_from": "2026-11-08", "date_to": "2026-11-09", "inject_faults": True},
        )
        assert r_fault.status_code == 200
        assert r_fault.json()["totals"]["errors"] >= 1
        assert r_fault.json()["totals"]["inserted"] >= 0

        # 5. Disabled flag returns 503
        monkeypatch.setattr(settings, "MOCK_BANK_ENABLED", False)
        assert client.post("/api/integrations/mock-bank/sync", headers=a["users"]["owner"]["headers"], json={}).status_code == 503
        monkeypatch.setattr(settings, "MOCK_BANK_ENABLED", True)

        # 6. Tenant isolation: B sees 0 accounts/transactions from A
        db = SessionLocal()
        try:
            assert db.query(Transaction).filter(Transaction.business_id == b["biz_id"]).count() == 0
            assert db.query(Account).filter(Account.business_id == b["biz_id"]).count() == 0
        finally:
            db.close()
    finally:
        _cleanup_tenant(a["biz_id"])
        _cleanup_tenant(b["biz_id"])


def test_email_outbox_two_key_concurrency_allowlist_limits_crash_and_rls(monkeypatch):
    a = _setup_tenant("EA")
    b = _setup_tenant("EB")
    try:
        def _mk_prop(suffix: str) -> uuid.UUID:
            db = SessionLocal()
            try:
                res = persist_drafts(
                    db,
                    business_id=a["biz_id"],
                    user_id=a["users"]["owner"]["id"],
                    drafts=[{
                        "action_type": "invoice_reminder_email",
                        "title": f"Remind {suffix}",
                        "rationale": "Overdue",
                        "idempotency_key": f"d11:{suffix}:{uuid.uuid4().hex[:6]}",
                        "payload": {
                            "invoice_id": str(a["inv"].id),
                            "to_email": a["cust"].email,
                            "subject": f"SECRET_SUBJECT_{suffix}",
                            "body": f"SECRET_BODY_{suffix}",
                        },
                        "evidence": [{"tool": "read_api", "metric": "invoice_outstanding", "value": "2000.00"}],
                    }],
                    agent_name="action_planner",
                )
                return uuid.UUID(res["created"][0])
            finally:
                db.close()

        # 1. Default outbox mode -> executed, mode='email_recorded_not_sent'
        p1 = _mk_prop("OUTBOX")
        assert client.post(f"/api/action-proposals/{p1}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
        ex1 = client.post(f"/api/action-proposals/{p1}/execute", headers=a["users"]["owner"]["headers"])
        assert ex1.status_code == 200
        assert ex1.json()["status"] == "executed"
        assert ex1.json()["execution_result"]["mode"] == "email_recorded_not_sent"

        # Viewer -> 403 on outbox; owner sees masked email in list, full in detail; B gets 404
        assert client.get("/api/email-outbox", headers=a["users"]["viewer"]["headers"]).status_code == 403
        ob_list = client.get("/api/email-outbox", headers=a["users"]["owner"]["headers"]).json()
        assert ob_list["total"] == 1
        outbox_id = ob_list["items"][0]["id"]
        assert "***@" in ob_list["items"][0]["to_email"]
        assert client.get(f"/api/email-outbox/{outbox_id}", headers=a["users"]["owner"]["headers"]).json()["to_email"] == a["cust"].email
        assert client.get(f"/api/email-outbox/{outbox_id}", headers=b["users"]["owner"]["headers"]).status_code == 404

        # 2. Cooldown blocks second email on same invoice
        p_cool = _mk_prop("COOL")
        assert client.post(f"/api/action-proposals/{p_cool}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
        ex_cool = client.post(f"/api/action-proposals/{p_cool}/execute", headers=a["users"]["owner"]["headers"])
        assert ex_cool.status_code == 200
        assert ex_cool.json()["status"] == "failed"
        assert ex_cool.json()["error_message"] == "EMAIL_COOLDOWN"

        # 3. Allowlist blocks non-allowed recipient -> suppressed
        monkeypatch.setattr(settings, "EMAIL_ALLOWED_RECIPIENTS", ["only-allowed@example.com"])
        p_sup = _mk_prop("SUPP")
        assert client.post(f"/api/action-proposals/{p_sup}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
        ex_sup = client.post(f"/api/action-proposals/{p_sup}/execute", headers=a["users"]["owner"]["headers"])
        assert ex_sup.json()["status"] == "failed"
        assert ex_sup.json()["error_message"] == "RECIPIENT_NOT_ALLOWED"
        monkeypatch.setattr(settings, "EMAIL_ALLOWED_RECIPIENTS", [a["cust"].email])

        # 4. Two-key switch ON + CountingFakeProvider + 5 concurrent executes -> exactly 1 provider call
        # Clear prior outbox rows for invoice so cooldown doesn't block this test
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM email_outbox WHERE business_id = :bid"), {"bid": a["biz_id"]})
            db.commit()
        finally:
            db.close()

        fake_prov = CountingFakeProvider(outcome="sent", delay=0.15)
        set_email_provider_override(fake_prov)
        monkeypatch.setattr(settings, "ACTION_EXECUTION_MODE", "live")
        monkeypatch.setattr(settings, "EMAIL_LIVE_ENABLED", True)
        monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")

        p_conc = _mk_prop("CONC")
        assert client.post(f"/api/action-proposals/{p_conc}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200

        def _hit_exec():
            c = TestClient(app)
            return c.post(f"/api/action-proposals/{p_conc}/execute", headers=a["users"]["owner"]["headers"])

        with ThreadPoolExecutor(max_workers=5) as pool:
            res_list = list(pool.map(lambda _: _hit_exec(), range(5)))

        assert len(fake_prov.calls) == 1
        assert any(r.status_code == 200 for r in res_list)

        # 5. Simulated crash ('sending' row) -> second execute returns 409 EXECUTION_IN_PROGRESS; reconcile marks 'unknown'
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM email_outbox WHERE business_id = :bid"), {"bid": a["biz_id"]})
            db.commit()
        finally:
            db.close()
        p_crash = _mk_prop("CRASH")
        assert client.post(f"/api/action-proposals/{p_crash}/approve", headers=a["users"]["owner"]["headers"]).status_code == 200
        db = SessionLocal()
        try:
            db.add(
                EmailOutbox(
                    business_id=a["biz_id"],
                    proposal_id=p_crash,
                    invoice_id=a["inv"].id,
                    customer_id=a["cust"].id,
                    provider="smtp",
                    to_email=a["cust"].email,
                    subject="Crashed",
                    body="Crashed",
                    status="sending",
                    attempts=1,
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
                )
            )
            db.commit()
        finally:
            db.close()
        r_prog = client.post(f"/api/action-proposals/{p_crash}/execute", headers=a["users"]["owner"]["headers"])
        assert r_prog.status_code == 409
        assert r_prog.json()["error"]["code"] == "EXECUTION_IN_PROGRESS"

        db = SessionLocal()
        try:
            assert reconcile_stale_outbox(db, execute=True, stale_minutes=10) >= 1
            # Verify audit metadata NEVER contains recipient/subject/body
            audits = db.query(AuditEvent).filter(AuditEvent.business_id == a["biz_id"]).all()
            audit_blob = str([ev.metadata_json for ev in audits])
            assert a["cust"].email not in audit_blob
            assert "SECRET_SUBJECT_" not in audit_blob
            assert "SECRET_BODY_" not in audit_blob

            # RLS check
            rls = db.execute(
                text("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname='public' AND tablename IN ('integration_connections','email_outbox')")
            ).fetchall()
            assert all(bool(r[1]) for r in rls)
        finally:
            db.close()
    finally:
        set_email_provider_override(None)
        _cleanup_tenant(a["biz_id"])
        _cleanup_tenant(b["biz_id"])
