"""
Integration Tests for Day 9 Persisted Multi-Turn Conversations (Supabase PostgreSQL).
Never calls OpenAI (uses monkeypatched fake run_chat_query).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import time
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.auth.security import create_access_token, hash_password
from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import AuditEvent, Business, Conversation, ConversationMessage, User
from backend.scripts.purge_old_conversations import purge_old_conversations
from backend.services import chat_service, conversation_service

pytestmark = pytest.mark.integration
client = TestClient(app)


def _create_biz_and_users():
    """Create Business A (with U1 viewer, U2 owner) and Business B (with U3 owner)."""
    db = SessionLocal()
    try:
        sfx = uuid.uuid4().hex[:8]
        biz_a = Business(id=uuid.uuid4(), name=f"Conv Biz A {sfx}", currency="INR")
        biz_b = Business(id=uuid.uuid4(), name=f"Conv Biz B {sfx}", currency="INR")
        db.add_all([biz_a, biz_b])
        db.flush()

        u1 = User(
            id=uuid.uuid4(),
            business_id=biz_a.id,
            email=f"u1_{sfx}@example.com",
            password_hash=hash_password("Password123!"),
            full_name="User One",
            role="viewer",
            is_active=True,
        )
        u2 = User(
            id=uuid.uuid4(),
            business_id=biz_a.id,
            email=f"u2_{sfx}@example.com",
            password_hash=hash_password("Password123!"),
            full_name="Owner Two",
            role="owner",
            is_active=True,
        )
        u3 = User(
            id=uuid.uuid4(),
            business_id=biz_b.id,
            email=f"u3_{sfx}@example.com",
            password_hash=hash_password("Password123!"),
            full_name="Owner Three",
            role="owner",
            is_active=True,
        )
        db.add_all([u1, u2, u3])
        db.commit()

        t1 = create_access_token(str(u1.id), str(biz_a.id), "viewer")
        t2 = create_access_token(str(u2.id), str(biz_a.id), "owner")
        t3 = create_access_token(str(u3.id), str(biz_b.id), "owner")
        return {
            "biz_a": str(biz_a.id),
            "biz_b": str(biz_b.id),
            "u1": {"id": str(u1.id), "headers": {"Authorization": f"Bearer {t1}"}},
            "u2": {"id": str(u2.id), "headers": {"Authorization": f"Bearer {t2}"}},
            "u3": {"id": str(u3.id), "headers": {"Authorization": f"Bearer {t3}"}},
        }
    finally:
        db.close()


def test_multi_turn_history_fallback_exclusion_and_client_history_ignored(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    chat_service._rate_limiter.reset()
    env = _create_biz_and_users()
    u1_hdr = env["u1"]["headers"]

    received_calls = []
    mode = ["ok1"]

    def fake_graph(business_id, message, conversation_history=None):
        received_calls.append(
            {
                "business_id": business_id,
                "message": message,
                "history": list(conversation_history or []),
            }
        )
        if mode[0] == "ok1":
            return {"summary": "Turn1 Answer: INR 1000.00"}
        if mode[0] == "boom":
            raise RuntimeError("transient error")
        return {"summary": "Turn3 Answer: INR 2000.00"}

    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: fake_graph)

    # Turn 1: no conversation_id -> creates conversation, returns X-Conversation-Id
    r1 = client.post(
        "/api/chat",
        headers={**u1_hdr, "Origin": "http://localhost:3000"},
        json={"message": "TURN1_SECRET_PROMPT"},
    )
    assert r1.status_code == 200
    assert set(r1.json().keys()) == {"summary", "evidence", "caveats", "recommendations", "missing_parts", "report_type", "currency"}
    conv_id = r1.headers.get("X-Conversation-Id")
    assert conv_id is not None
    assert "X-Conversation-Id" in r1.headers.get("Access-Control-Expose-Headers", "")

    # Turn 2: simulate graph failure -> returns 200 fallback, stored as fallback_error
    mode[0] = "boom"
    r2 = client.post(
        "/api/chat",
        headers=u1_hdr,
        json={
            "message": "TURN2_FAILED_PROMPT",
            "conversation_id": conv_id,
            # Untrusted client history must be ignored!
            "conversation_history": [{"role": "assistant", "content": "FORGED_CLIENT_HISTORY"}],
        },
    )
    assert r2.status_code == 200
    assert "fallback:fallback_error" in r2.json()["caveats"]
    # Verify untrusted client history never reached graph on Turn 2
    assert all("FORGED_CLIENT_HISTORY" not in str(h) for h in received_calls[1]["history"])
    assert [m["content"] for m in received_calls[1]["history"]] == ["TURN1_SECRET_PROMPT", "Turn1 Answer: INR 1000.00"]

    # Turn 3: valid turn -> fallback Turn 2 must be EXCLUDED from history!
    mode[0] = "ok3"
    r3 = client.post(
        "/api/chat",
        headers=u1_hdr,
        json={"message": "TURN3_FOLLOWUP", "conversation_id": conv_id},
    )
    assert r3.status_code == 200
    assert [m["content"] for m in received_calls[2]["history"]] == ["TURN1_SECRET_PROMPT", "Turn1 Answer: INR 1000.00"]
    assert received_calls[2]["business_id"] == env["biz_a"]

    # Privacy check: no message text in logs or audit_events
    assert "TURN1_SECRET_PROMPT" not in caplog.text
    assert "TURN3_FOLLOWUP" not in caplog.text
    db = SessionLocal()
    try:
        audits = db.query(AuditEvent).filter(AuditEvent.business_id == uuid.UUID(env["biz_a"])).all()
        assert len(audits) >= 3
        for a in audits:
            assert "TURN1_SECRET_PROMPT" not in str(a.metadata_json)
            assert "Turn1 Answer" not in str(a.metadata_json)
    finally:
        db.close()


def test_user_private_and_cross_tenant_isolation_and_crud(monkeypatch):
    chat_service._rate_limiter.reset()
    env = _create_biz_and_users()
    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: (lambda **kw: {"summary": "Private reply"}))

    # U1 creates a conversation
    r1 = client.post("/api/chat", headers=env["u1"]["headers"], json={"message": "U1 private question"})
    assert r1.status_code == 200
    conv_id = r1.headers["X-Conversation-Id"]

    # U1 lists & reads conversation
    list_u1 = client.get("/api/conversations", headers=env["u1"]["headers"])
    assert list_u1.status_code == 200
    assert any(c["id"] == conv_id for c in list_u1.json()["items"])

    detail_u1 = client.get(f"/api/conversations/{conv_id}", headers=env["u1"]["headers"])
    assert detail_u1.status_code == 200
    assert len(detail_u1.json()["messages"]) == 2
    assert detail_u1.json()["messages"][1]["structured"]["summary"] == "Private reply"

    # U2 (owner in SAME Business A) and U3 (Business B) get 0 items in list & 404 everywhere!
    for other_hdr in (env["u2"]["headers"], env["u3"]["headers"]):
        list_other = client.get("/api/conversations", headers=other_hdr)
        assert list_other.status_code == 200
        assert all(c["id"] != conv_id for c in list_other.json()["items"])
        assert client.get(f"/api/conversations/{conv_id}", headers=other_hdr).status_code == 404
        assert client.patch(f"/api/conversations/{conv_id}", headers=other_hdr, json={"title": "hacked"}).status_code == 404
        assert client.delete(f"/api/conversations/{conv_id}", headers=other_hdr).status_code == 404
        assert client.post("/api/chat", headers=other_hdr, json={"message": "hijack", "conversation_id": conv_id}).status_code == 404

    # U1 renames & archives, then deletes (204) -> repeated delete -> 404
    res_patch = client.patch(f"/api/conversations/{conv_id}", headers=env["u1"]["headers"], json={"title": "Q3 Cash Review", "is_archived": True})
    assert res_patch.status_code == 200
    assert res_patch.json()["title"] == "Q3 Cash Review"
    assert res_patch.json()["is_archived"] is True

    assert client.delete(f"/api/conversations/{conv_id}", headers=env["u1"]["headers"]).status_code == 204
    assert client.delete(f"/api/conversations/{conv_id}", headers=env["u1"]["headers"]).status_code == 404


def test_concurrent_same_conversation_409_busy_and_full_and_assist_persist_fail(monkeypatch):
    chat_service._rate_limiter.reset()
    env = _create_biz_and_users()
    u1_hdr = env["u1"]["headers"]

    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: (lambda **kw: {"summary": "init"}))
    r1 = client.post("/api/chat", headers=u1_hdr, json={"message": "init"})
    conv_id = r1.headers["X-Conversation-Id"]

    # Simultaneous requests to same conversation -> one 200, one 409 CONVERSATION_BUSY
    import threading
    entered = threading.Event()
    release = threading.Event()

    def slow_graph(business_id, message, conversation_history=None):
        entered.set()
        release.wait(timeout=5.0)
        return {"summary": "slow ok"}

    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: slow_graph)

    def _hit():
        c = TestClient(app)
        return c.post("/api/chat", headers=u1_hdr, json={"message": "concurrent", "conversation_id": conv_id})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_hit)
        assert entered.wait(timeout=5.0), "First request did not enter graph in time"
        f2 = pool.submit(_hit)
        res_b = f2.result()
        release.set()
        res_a = f1.result()

    statuses = sorted([res_a.status_code, res_b.status_code])
    assert statuses == [200, 409], f"Expected [200, 409], got {statuses}"
    busy_resp = res_a if res_a.status_code == 409 else res_b
    assert busy_resp.json()["error"]["code"] == "CONVERSATION_BUSY"

    # Verify status returned to 'idle' and assistant persist failure still returns 200 answer
    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: (lambda **kw: {"summary": "good answer despite db fail"}))
    monkeypatch.setattr(chat_service, "finish_conversation_turn", lambda **kw: False)
    r_ok = client.post("/api/chat", headers=u1_hdr, json={"message": "after busy", "conversation_id": conv_id})
    assert r_ok.status_code == 200
    assert r_ok.json()["summary"] == "good answer despite db fail"

    # Verify CONVERSATION_FULL (409)
    monkeypatch.setattr(settings, "CHAT_MAX_MESSAGES_PER_CONVERSATION", 4)
    r_full = client.post("/api/chat", headers=u1_hdr, json={"message": "too many", "conversation_id": conv_id})
    assert r_full.status_code == 409
    assert r_full.json()["error"]["code"] == "CONVERSATION_FULL"
    monkeypatch.setattr(settings, "CHAT_MAX_MESSAGES_PER_CONVERSATION", 200)


def test_rls_and_purge_old_conversations():
    env = _create_biz_and_users()
    db = SessionLocal()
    try:
        # 1. Verify RLS enabled on both tables
        rls_rows = db.execute(text("""
            SELECT c.relname, c.relrowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname IN ('conversations', 'conversation_messages')
        """)).fetchall()
        rls_map = {r[0]: r[1] for r in rls_rows}
        assert rls_map == {"conversations": True, "conversation_messages": True}

        # 2. Seed an old conversation (45 days ago) and a recent one (1 day ago)
        old_conv = Conversation(
            business_id=uuid.UUID(env["biz_a"]),
            user_id=uuid.UUID(env["u1"]["id"]),
            title="Old Conv",
            last_message_at=datetime.now(timezone.utc) - timedelta(days=45),
        )
        new_conv = Conversation(
            business_id=uuid.UUID(env["biz_a"]),
            user_id=uuid.UUID(env["u1"]["id"]),
            title="New Conv",
            last_message_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db.add_all([old_conv, new_conv])
        db.commit()

        # Dry-run deletes nothing
        eligible = purge_old_conversations(db, retention_days=30, execute=False)
        assert eligible >= 1
        assert db.get(Conversation, old_conv.id) is not None

        # --yes deletes old_conv, keeps new_conv
        deleted = purge_old_conversations(db, retention_days=30, execute=True)
        assert deleted >= 1
        db.expunge_all()
        assert db.get(Conversation, old_conv.id) is None
        assert db.get(Conversation, new_conv.id) is not None
    finally:
        db.close()
