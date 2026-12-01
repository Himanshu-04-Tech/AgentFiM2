"""
End-to-End Chat Smoke & Oracle Verification Script (Day 8).

Runs in SAFE FAKE MODE by default (never calls OpenAI or spends credits).
Pass --live to invoke the real LangGraph workflow (requires langgraph + OPENAI_API_KEY).
Pass --cleanup --yes to delete only the dedicated SMOKE businesses.
"""

import argparse
from decimal import Decimal
import io
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.auth.security import hash_password
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import Business, Customer, User
from backend.services import chat_service

SMOKE_BUSINESS_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
SMOKE_BUSINESS_ID_2 = uuid.UUID("44444444-4444-4444-8444-444444444444")
ALLOWED_SMOKE_IDS = frozenset({SMOKE_BUSINESS_ID, SMOKE_BUSINESS_ID_2})

SMOKE_EMAIL_1 = "smoke.chat1@example.com"
SMOKE_EMAIL_2 = "smoke.chat2@example.com"
SMOKE_PASSWORD = "SmokeTestPassword123!"
MARKER_CUSTOMER = "MARKER_ISOLATION_CUST_999"

FIXTURES_DIR = PROJECT_ROOT / "backend" / "tests" / "fixtures"
SEVEN_KEYS = {"summary", "evidence", "caveats", "recommendations", "missing_parts", "report_type", "currency"}


def _ensure_smoke_tenant(db, biz_id: uuid.UUID, name: str, email: str) -> None:
    biz = db.get(Business, biz_id)
    if not biz:
        db.add(Business(id=biz_id, name=name, country="IN", currency="INR", timezone="Asia/Kolkata"))
        db.flush()
    uid = uuid.uuid5(biz_id, f"smoke-user-{email}")
    if not db.get(User, uid):
        db.add(
            User(
                id=uid,
                business_id=biz_id,
                email=email,
                password_hash=hash_password(SMOKE_PASSWORD),
                full_name=name,
                role="owner",
                is_active=True,
            )
        )
    db.commit()


def cleanup_smoke(db, yes: bool) -> None:
    if not yes:
        print("ERROR: --cleanup requires --yes confirmation.")
        sys.exit(1)
    for bid in ALLOWED_SMOKE_IDS:
        assert bid in ALLOWED_SMOKE_IDS
        res = db.execute(text("DELETE FROM businesses WHERE id = :bid"), {"bid": bid})
        print(f"Deleted SMOKE business {bid} (rows affected: {res.rowcount})")
    db.commit()


def _extract_numbers(text_val: str) -> List[Decimal]:
    nums = []
    for raw in re.findall(r"(?<![A-Za-z0-9_])([0-9][0-9,]*\.?[0-9]*)", text_val):
        cleaned = raw.replace(",", "")
        if cleaned and cleaned != ".":
            try:
                nums.append(Decimal(cleaned))
            except Exception:
                pass
    return nums


def _compare_numbers(answer_text: str, oracle_nums: List[Decimal]) -> str:
    found = _extract_numbers(answer_text)
    if not found:
        return "NO_NUMBERS"
    for n in found:
        if any(abs(n - o) <= Decimal("0.01") for o in oracle_nums):
            return "MATCH"
    return "MISMATCH"


def main():
    parser = argparse.ArgumentParser(description="End-to-end chat smoke & oracle check")
    parser.add_argument("--live", action="store_true", help="Invoke real LangGraph + OpenAI (costs credits)")
    parser.add_argument("--max-calls", type=int, default=5, help="Max LLM calls allowed")
    parser.add_argument("--cleanup", action="store_true", help="Delete ONLY SMOKE businesses")
    parser.add_argument("--yes", action="store_true", help="Confirm cleanup")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.cleanup:
            cleanup_smoke(db, args.yes)
            return

        _ensure_smoke_tenant(db, SMOKE_BUSINESS_ID, "SMOKE - Chat E2E", SMOKE_EMAIL_1)
        _ensure_smoke_tenant(db, SMOKE_BUSINESS_ID_2, "SMOKE - Isolation Tenant", SMOKE_EMAIL_2)

        # Seed isolation marker customer in SMOKE_BUSINESS_ID_2
        marker_id = uuid.uuid5(SMOKE_BUSINESS_ID_2, "marker-cust")
        if not db.get(Customer, marker_id):
            db.add(Customer(id=marker_id, business_id=SMOKE_BUSINESS_ID_2, name=MARKER_CUSTOMER))
            db.commit()
    finally:
        db.close()

    client = TestClient(app)
    tok1 = client.post("/api/auth/login", json={"email": SMOKE_EMAIL_1, "password": SMOKE_PASSWORD}).json()["access_token"]
    hdr1 = {"Authorization": f"Bearer {tok1}"}

    # Upload small synthetic fixtures via POST /api/imports
    for fname, itype in [("transactions_ok.csv", "transactions"), ("invoices_ok.csv", "invoices"), ("expenses_ok.csv", "expenses")]:
        fpath = FIXTURES_DIR / fname
        if fpath.exists():
            with open(fpath, "rb") as f:
                client.post(
                    "/api/imports",
                    headers=hdr1,
                    data={"import_type": itype, "source_dataset": f"smoke_{itype}"},
                    files={"file": (fname, io.BytesIO(f.read()), "text/csv")},
                )

    # Fetch deterministic oracle summary
    oracle_resp = client.get("/api/financial-summary?period=last_30_days", headers=hdr1)
    assert oracle_resp.status_code == 200
    oracle_json = oracle_resp.json()
    kpis = oracle_json.get("kpis", {})
    oracle_nums = [
        Decimal(str(kpis.get("total_inflow", "0"))),
        Decimal(str(kpis.get("total_outflow", "0"))),
        Decimal(str(kpis.get("net_cash_flow", "0"))),
        Decimal(str(kpis.get("total_expenses", "0"))),
        Decimal(str(oracle_json.get("receivables", {}).get("total_outstanding", "0"))),
    ]

    if not args.live:
        print("MODE: FAKE/OFFLINE GRAPH (pass --live to spend OpenAI credits).")

        def _fake_oracle_graph(business_id, message, conversation_history=None):
            return {
                "summary": (
                    f"For business {business_id}: net cash flow is INR {kpis.get('net_cash_flow', '0.00')} "
                    f"with inflows INR {kpis.get('total_inflow', '0.00')} and expenses INR {kpis.get('total_expenses', '0.00')}."
                ),
                "evidence": [{"net_cash_flow": str(kpis.get("net_cash_flow", "0.00"))}],
                "caveats": ["smoke_mode:fake_graph"],
                "recommendations": ["Review overdue receivables regularly."],
                "missing_parts": [],
                "report_type": "daily",
                "currency": "INR",
            }

        chat_service._import_run_chat_query = lambda: _fake_oracle_graph
    else:
        print(f"MODE: LIVE LLM (max_calls={args.max_calls})")

    questions = [
        ("Cash Flow", "What is our net cash flow and total inflow for the last 30 days?"),
        ("Overdue Invoices", "Which invoices are overdue or outstanding right now?"),
        ("Top Expenses", "What are our total expenses and top expense categories?"),
    ][: args.max_calls]

    print(f"\n{'Question':<18} {'Status':<6} {'7-Keys':<7} {'Oracle':<12} {'Latency':<10}")
    print("-" * 60)
    for label, q_text in questions:
        t0 = time.perf_counter()
        res = client.post("/api/chat", headers=hdr1, json={"message": q_text})
        lat_ms = (time.perf_counter() - t0) * 1000.0
        body = res.json()
        keys_ok = set(body.keys()) == SEVEN_KEYS
        verdict = _compare_numbers(body.get("summary", ""), oracle_nums)
        assert MARKER_CUSTOMER not in str(body), "Cross-tenant marker leaked!"
        print(f"{label:<18} {res.status_code:<6} {str(keys_ok):<7} {verdict:<12} {lat_ms:>7.1f}ms")

    print("\nTenant isolation marker check: PASS (zero cross-tenant markers surfaced).")


if __name__ == "__main__":
    main()
