"""
End-to-End Conversation Context Smoke Verification Script (Day 9).

Runs in SAFE FAKE MODE by default (never calls OpenAI or spends credits).
Pass --live to invoke the real LangGraph workflow (requires langgraph + OPENAI_API_KEY).
Pass --cleanup --yes to delete only the dedicated SMOKE businesses.
"""

import argparse
from pathlib import Path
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
from backend.models import Business, User
from backend.services import chat_service

SMOKE_BUSINESS_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")
SMOKE_BUSINESS_ID_2 = uuid.UUID("66666666-6666-4666-8666-666666666666")
ALLOWED_SMOKE_IDS = frozenset({SMOKE_BUSINESS_ID, SMOKE_BUSINESS_ID_2})

SMOKE_EMAIL_1 = "smoke.conv1@example.com"
SMOKE_EMAIL_1B = "smoke.conv1b@example.com"
SMOKE_EMAIL_2 = "smoke.conv2@example.com"
SMOKE_PASSWORD = "SmokeTestPassword123!"
MARKER_TITLE = "MARKER_CONV_ISOLATION_999"

SEVEN_KEYS = {
    "summary",
    "evidence",
    "caveats",
    "recommendations",
    "missing_parts",
    "report_type",
    "currency",
}


def _ensure_smoke_user(db, biz_id: uuid.UUID, biz_name: str, email: str, role: str = "owner") -> None:
    if not db.get(Business, biz_id):
        db.add(Business(id=biz_id, name=biz_name, country="IN", currency="INR", timezone="Asia/Kolkata"))
        db.flush()
    uid = uuid.uuid5(biz_id, f"smoke-conv-user-{email}")
    if not db.get(User, uid):
        db.add(
            User(
                id=uid,
                business_id=biz_id,
                email=email,
                password_hash=hash_password(SMOKE_PASSWORD),
                full_name=f"Smoke {email}",
                role=role,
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


def main() -> None:
    parser = argparse.ArgumentParser(description="End-to-end conversation context smoke check")
    parser.add_argument("--live", action="store_true", help="Invoke real LangGraph workflow (uses OpenAI)")
    parser.add_argument("--cleanup", action="store_true", help="Delete only dedicated SMOKE businesses")
    parser.add_argument("--yes", action="store_true", help="Confirm --cleanup")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.cleanup:
            cleanup_smoke(db, args.yes)
            return

        _ensure_smoke_user(db, SMOKE_BUSINESS_ID, "Smoke Conv Biz 1", SMOKE_EMAIL_1, role="owner")
        _ensure_smoke_user(db, SMOKE_BUSINESS_ID, "Smoke Conv Biz 1", SMOKE_EMAIL_1B, role="admin")
        _ensure_smoke_user(db, SMOKE_BUSINESS_ID_2, "Smoke Conv Biz 2", SMOKE_EMAIL_2, role="owner")
    finally:
        db.close()

    seen_histories: List[List[Dict[str, str]]] = []
    orig_importer = chat_service._import_run_chat_query
    if not args.live:
        def _fake_runner(business_id: str, message: str, conversation_history=None):
            hist = list(conversation_history or [])
            seen_histories.append(hist)
            return {
                "summary": f"Smoke response ({len(hist)} prior msgs): {message}",
                "evidence": [{"source": "smoke_fake", "turn_history_len": len(hist)}],
                "caveats": ["Safe fake mode (no LLM called)."],
                "recommendations": ["Review persisted conversation in UI."],
                "missing_parts": [],
                "report_type": "financial_summary",
                "currency": "INR",
            }

        chat_service._import_run_chat_query = lambda: _fake_runner

    try:
        client = TestClient(app)
        tok1 = client.post(
            "/api/auth/login",
            json={"email": SMOKE_EMAIL_1, "password": SMOKE_PASSWORD},
        ).json()["access_token"]
        tok1b = client.post(
            "/api/auth/login",
            json={"email": SMOKE_EMAIL_1B, "password": SMOKE_PASSWORD},
        ).json()["access_token"]
        tok2 = client.post(
            "/api/auth/login",
            json={"email": SMOKE_EMAIL_2, "password": SMOKE_PASSWORD},
        ).json()["access_token"]

        h1 = {"Authorization": f"Bearer {tok1}"}
        h1b = {"Authorization": f"Bearer {tok1b}"}
        h2 = {"Authorization": f"Bearer {tok2}"}

        # Turn 1: auto-create conversation
        t0 = time.perf_counter()
        r1 = client.post("/api/chat", json={"message": "What was our revenue last month?"}, headers=h1)
        t1_ms = (time.perf_counter() - t0) * 1000
        assert r1.status_code == 200, r1.text
        assert set(r1.json().keys()) == SEVEN_KEYS
        conv_id = r1.headers.get("X-Conversation-Id")
        assert conv_id, "Missing X-Conversation-Id header"

        # Turn 2: follow-up with conversation_id + forged client conversation_history (must be ignored)
        t0 = time.perf_counter()
        r2 = client.post(
            "/api/chat",
            json={
                "message": "Break that down by top customers.",
                "conversation_id": conv_id,
                "conversation_history": [{"role": "user", "content": "FORGED_CLIENT_HISTORY"}],
            },
            headers=h1,
        )
        t2_ms = (time.perf_counter() - t0) * 1000
        assert r2.status_code == 200, r2.text
        assert set(r2.json().keys()) == SEVEN_KEYS
        assert r2.headers.get("X-Conversation-Id") == conv_id

        if not args.live:
            assert len(seen_histories) == 2
            assert seen_histories[0] == []
            assert len(seen_histories[1]) == 2
            assert "FORGED_CLIENT_HISTORY" not in str(seen_histories[1])

        # Detail & list check
        detail = client.get(f"/api/conversations/{conv_id}", headers=h1)
        assert detail.status_code == 200, detail.text
        detail_body = detail.json()
        assert len(detail_body["messages"]) == 4
        assert detail_body["messages"][1]["structured"]["report_type"] == "financial_summary"

        # Rename with marker & check user-private + cross-tenant 404 isolation
        patch_r = client.patch(
            f"/api/conversations/{conv_id}",
            json={"title": MARKER_TITLE, "is_archived": True},
            headers=h1,
        )
        assert patch_r.status_code == 200, patch_r.text
        assert patch_r.json()["title"] == MARKER_TITLE
        assert patch_r.json()["is_archived"] is True

        for other_hdr in (h1b, h2):
            assert client.get(f"/api/conversations/{conv_id}", headers=other_hdr).status_code == 404
            assert client.patch(f"/api/conversations/{conv_id}", json={"title": "x"}, headers=other_hdr).status_code == 404
            assert client.delete(f"/api/conversations/{conv_id}", headers=other_hdr).status_code == 404
            assert client.post(
                "/api/chat",
                json={"message": "hijack", "conversation_id": conv_id},
                headers=other_hdr,
            ).status_code == 404
            other_list = client.get("/api/conversations", headers=other_hdr).json()
            assert MARKER_TITLE not in str(other_list)

        # Delete & verify 404
        del_r = client.delete(f"/api/conversations/{conv_id}", headers=h1)
        assert del_r.status_code == 204
        assert client.get(f"/api/conversations/{conv_id}", headers=h1).status_code == 404

        mode = "LIVE" if args.live else "FAKE (offline)"
        print(f"SMOKE_CONVERSATION_E2E PASS [{mode}]")
        print(f"  Turn 1: 200 OK ({t1_ms:.1f} ms), X-Conversation-Id={conv_id}")
        print(f"  Turn 2: 200 OK ({t2_ms:.1f} ms), server history turns={len(seen_histories[1]) if not args.live else 'live'}")
        print("  CRUD + User-private (same-tenant 404) + Cross-tenant (404) + Marker isolation: PASS")
    finally:
        chat_service._import_run_chat_query = orig_importer


if __name__ == "__main__":
    main()
