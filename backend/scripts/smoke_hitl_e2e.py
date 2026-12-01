"""
End-to-End Human-in-the-Loop (HITL) Smoke Script (Day 11).

Runs in SAFE FAKE MODE by default (never calls OpenAI or SMTP).
Pass --live to invoke the real LangGraph workflow (uses OpenAI credits).
Pass --cleanup --yes to remove only the dedicated SMOKE businesses & processed folders.
"""

import argparse
from datetime import date, timedelta
from pathlib import Path
import shutil
import sys
import time
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.auth.security import hash_password
from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import Business, Customer, Invoice, User
from backend.services import chat_service
from backend.services.query_filters import scoped

SMOKE_BIZ_1 = uuid.UUID("77777777-7777-4777-8777-777777777777")
SMOKE_BIZ_2 = uuid.UUID("88888888-8888-4888-8888-888888888888")
ALLOWED_SMOKE_IDS = frozenset({SMOKE_BIZ_1, SMOKE_BIZ_2})
SMOKE_PASSWORD = "SmokeTestPassword123!"


def _ensure_smoke_tenant(db, biz_id: uuid.UUID, name: str, prefix: str) -> dict:
    if not db.get(Business, biz_id):
        db.add(Business(id=biz_id, name=name, country="IN", currency="INR", timezone="Asia/Kolkata"))
        db.flush()
    emails = {}
    for role in ("owner", "admin", "viewer"):
        email = f"{prefix}.{role}@example.com"
        uid = uuid.uuid5(biz_id, f"smoke-hitl-{email}")
        if not db.get(User, uid):
            db.add(
                User(
                    id=uid,
                    business_id=biz_id,
                    email=email,
                    password_hash=hash_password(SMOKE_PASSWORD),
                    full_name=f"Smoke {role}",
                    role=role,
                    is_active=True,
                )
            )
        emails[role] = email

    cust = db.scalars(scoped(Customer, biz_id)).first()
    if not cust:
        cust = Customer(
            id=uuid.uuid5(biz_id, "smoke-cust-1"),
            business_id=biz_id,
            name="Smoke Acme Customer",
            email="billing.smoke@example.com",
        )
        db.add(cust)
        db.flush()

    inv1 = db.scalars(scoped(Invoice, biz_id).where(Invoice.invoice_number == "SMOKE-INV-1")).first()
    if not inv1:
        db.add(
            Invoice(
                id=uuid.uuid5(biz_id, "smoke-inv-1"),
                business_id=biz_id,
                customer_id=cust.id,
                invoice_number="SMOKE-INV-1",
                invoice_date=date.today() - timedelta(days=45),
                due_date=date.today() - timedelta(days=15),
                amount_total="15000.00",
                amount_paid="0.00",
                currency="INR",
                status="overdue",
            )
        )
    inv2 = db.scalars(scoped(Invoice, biz_id).where(Invoice.invoice_number == "SMOKE-INV-2")).first()
    if not inv2:
        db.add(
            Invoice(
                id=uuid.uuid5(biz_id, "smoke-inv-2"),
                business_id=biz_id,
                customer_id=cust.id,
                invoice_number="SMOKE-INV-2",
                invoice_date=date.today() - timedelta(days=40),
                due_date=date.today() - timedelta(days=10),
                amount_total="8000.00",
                amount_paid="0.00",
                currency="INR",
                status="overdue",
            )
        )
    db.commit()
    return emails


def cleanup_smoke(db, yes: bool) -> None:
    if not yes:
        print("ERROR: --cleanup requires --yes confirmation.")
        sys.exit(1)
    for bid in ALLOWED_SMOKE_IDS:
        assert bid in ALLOWED_SMOKE_IDS
        res = db.execute(text("DELETE FROM businesses WHERE id = :bid"), {"bid": bid})
        proc_dir = Path("data") / "processed" / str(bid)
        if proc_dir.exists():
            shutil.rmtree(proc_dir, ignore_errors=True)
        print(f"Deleted SMOKE business {bid} (rows affected: {res.rowcount})")
    db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="End-to-end HITL smoke verification (Day 11)")
    parser.add_argument("--live", action="store_true", help="Call real LangGraph workflow (uses OpenAI)")
    parser.add_argument("--max-calls", type=int, default=4)
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.cleanup:
            cleanup_smoke(db, args.yes)
            return
        emails1 = _ensure_smoke_tenant(db, SMOKE_BIZ_1, "Smoke HITL Biz 1", "hitl1")
        emails2 = _ensure_smoke_tenant(db, SMOKE_BIZ_2, "Smoke HITL Biz 2", "hitl2")
    finally:
        db.close()

    # Force safe outbox mode
    orig_mode = settings.ACTION_EXECUTION_MODE
    orig_prov = settings.EMAIL_PROVIDER
    orig_live = settings.EMAIL_LIVE_ENABLED
    settings.ACTION_EXECUTION_MODE = "dry_run"
    settings.EMAIL_PROVIDER = "outbox"
    settings.EMAIL_LIVE_ENABLED = False

    orig_importer = chat_service._import_run_chat_query
    if not args.live:
        inv1_id = str(uuid.uuid5(SMOKE_BIZ_1, "smoke-inv-1"))
        inv2_id = str(uuid.uuid5(SMOKE_BIZ_1, "smoke-inv-2"))

        def _fake_graph(business_id: str, message: str, conversation_history=None):
            return {
                "summary": "Found 2 overdue invoices (SMOKE-INV-1, SMOKE-INV-2) and drafted reminders.",
                "evidence": [{"metric": "overdue_count", "value": 2}],
                "caveats": ["Safe fake graph mode (0 LLM credits)."],
                "recommendations": ["Review and approve the drafted reminders."],
                "missing_parts": [],
                "report_type": "daily",
                "currency": "INR",
                "proposals": [
                    {
                        "action_type": "invoice_reminder_email",
                        "title": "Send reminder for SMOKE-INV-1",
                        "rationale": "15 days overdue (INR 15000.00)",
                        "idempotency_key": f"smoke-hitl:{inv1_id}:{uuid.uuid4().hex[:6]}",
                        "payload": {
                            "invoice_id": inv1_id,
                            "to_email": "billing.smoke@example.com",
                            "subject": "Payment Reminder: SMOKE-INV-1",
                            "body": "Please remit INR 15000.00 for SMOKE-INV-1.",
                        },
                        "evidence": [{"tool": "read_api", "metric": "invoice_outstanding", "value": "15000.00"}],
                    },
                    {
                        "action_type": "invoice_reminder_email",
                        "title": "Send reminder for SMOKE-INV-2",
                        "rationale": "10 days overdue (INR 8000.00)",
                        "idempotency_key": f"smoke-hitl:{inv2_id}:{uuid.uuid4().hex[:6]}",
                        "payload": {
                            "invoice_id": inv2_id,
                            "to_email": "billing.smoke@example.com",
                            "subject": "Payment Reminder: SMOKE-INV-2",
                            "body": "Please remit INR 8000.00 for SMOKE-INV-2.",
                        },
                        "evidence": [{"tool": "read_api", "metric": "invoice_outstanding", "value": "8000.00"}],
                    },
                ],
            }

        chat_service._import_run_chat_query = lambda: _fake_graph

    try:
        client = TestClient(app)
        h_owner = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'email': emails1['owner'], 'password': SMOKE_PASSWORD}).json()['access_token']}"}
        h_admin = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'email': emails1['admin'], 'password': SMOKE_PASSWORD}).json()['access_token']}"}
        h_viewer = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'email': emails1['viewer'], 'password': SMOKE_PASSWORD}).json()['access_token']}"}
        h_biz2 = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'email': emails2['owner'], 'password': SMOKE_PASSWORD}).json()['access_token']}"}

        # 1. Mock bank sync
        t0 = time.perf_counter()
        sync_r = client.post("/api/integrations/mock-bank/sync", headers=h_owner, json={"days_back": 7})
        sync_ms = (time.perf_counter() - t0) * 1000
        assert sync_r.status_code == 200, sync_r.text
        assert sync_r.json()["processed_files_written"] is True or sync_r.json()["status"] == "no_new_transactions"

        # 2. Chat -> proposals created as pending
        t0 = time.perf_counter()
        chat_r = client.post(
            "/api/chat",
            headers=h_owner,
            json={"message": "Which invoices are overdue? Draft reminders for the biggest ones."},
        )
        chat_ms = (time.perf_counter() - t0) * 1000
        assert chat_r.status_code == 200, chat_r.text
        prop_ids = [p for p in (chat_r.headers.get("X-Proposal-Ids") or "").split(",") if p]
        assert len(prop_ids) >= 2, f"Expected >=2 proposals, got {prop_ids}"
        p_approve, p_reject = prop_ids[0], prop_ids[1]

        # 3. Viewer approve -> 403; Admin approve 1, reject 1, execute approved -> outbox recorded_not_sent
        assert client.post(f"/api/action-proposals/{p_approve}/approve", headers=h_viewer).status_code == 403
        assert client.post(f"/api/action-proposals/{p_approve}/approve", headers=h_admin, json={"note": "Verified"}).status_code == 200
        assert client.post(f"/api/action-proposals/{p_reject}/reject", headers=h_admin, json={"note": "Hold"}).status_code == 200
        assert client.post(f"/api/action-proposals/{p_reject}/execute", headers=h_admin).status_code == 409

        ex_r = client.post(f"/api/action-proposals/{p_approve}/execute", headers=h_admin)
        assert ex_r.status_code == 200, ex_r.text
        ex_body = ex_r.json()
        assert ex_body["status"] == "executed"
        assert ex_body["execution_result"]["mode"] == "email_recorded_not_sent"

        det_r = client.get(f"/api/action-proposals/{p_approve}", headers=h_admin)
        assert det_r.status_code == 200
        assert len(det_r.json()["timeline"]) >= 3

        # 4. Tenant isolation: Biz 2 sees 404
        assert client.get(f"/api/action-proposals/{p_approve}", headers=h_biz2).status_code == 404
        assert client.get("/api/email-outbox", headers=h_biz2).json()["total"] == 0

        mode = "LIVE" if args.live else "FAKE (offline)"
        print(f"SMOKE_HITL_E2E PASS [{mode}]")
        print(f"  Mock Bank Sync: 200 OK ({sync_ms:.1f} ms), status={sync_r.json()['status']}")
        print(f"  Chat -> Proposals: 200 OK ({chat_ms:.1f} ms), created={len(prop_ids)}")
        print(f"  HITL Approve/Reject/Execute: PASS (mode={ex_body['execution_result']['mode']})")
        print("  Tenant Isolation (Biz 2 -> 404): PASS")
    finally:
        chat_service._import_run_chat_query = orig_importer
        settings.ACTION_EXECUTION_MODE = orig_mode
        settings.EMAIL_PROVIDER = orig_prov
        settings.EMAIL_LIVE_ENABLED = orig_live


if __name__ == "__main__":
    main()
