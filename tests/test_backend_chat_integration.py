"""
Integration tests for Day 8 Chat Orchestration against live Supabase PostgreSQL.
Tests audit_events persistence (metadata-only), per-business daily quota isolation,
and append-only immutability trigger. Never calls OpenAI unless RUN_LIVE_LLM=1.
"""

import os
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models.audit_event import AuditEvent
from backend.services import chat_service

pytestmark = pytest.mark.integration
client = TestClient(app)


def _register_and_login(label: str):
    unique = uuid.uuid4().hex[:8]
    email = f"chat_{label}_{unique}@example.com"
    pwd = "Password123!"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": pwd,
            "full_name": f"Chat User {label}",
            "business_name": f"Chat Biz {label} {unique}",
            "country": "IN",
            "currency": "INR",
        },
    )
    assert r.status_code == 201
    biz_id = r.json()["business_id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": pwd}).json()["access_token"]
    return tok, biz_id


def test_chat_writes_metadata_only_audit_event_and_daily_cap_isolated(monkeypatch):
    chat_service._rate_limiter.reset()
    tok_a, biz_a = _register_and_login("A")
    tok_b, biz_b = _register_and_login("B")

    secret_prompt = "CONFIDENTIAL_PROMPT_TEXT_DO_NOT_STORE"
    secret_answer = "CONFIDENTIAL_ANSWER_TEXT_DO_NOT_STORE"

    def fake_graph(business_id, message, conversation_history=None):
        return {
            "summary": secret_answer,
            "evidence": [],
            "caveats": [],
            "recommendations": [],
            "missing_parts": [],
            "report_type": "daily",
            "currency": "INR",
        }

    monkeypatch.setattr(chat_service, "_import_run_chat_query", lambda: fake_graph)
    monkeypatch.setattr(settings, "CHAT_DAILY_LIMIT_PER_BUSINESS", 2)

    # 1. Biz A sends 2 queries -> 200 OK
    assert client.post("/api/chat", headers={"Authorization": f"Bearer {tok_a}"}, json={"message": secret_prompt}).status_code == 200
    assert client.post("/api/chat", headers={"Authorization": f"Bearer {tok_a}"}, json={"message": "second"}).status_code == 200

    # 2. Biz A 3rd query -> 429 CHAT_DAILY_LIMIT
    res_cap = client.post("/api/chat", headers={"Authorization": f"Bearer {tok_a}"}, json={"message": "third"})
    assert res_cap.status_code == 429
    assert res_cap.json()["error"]["code"] == "CHAT_DAILY_LIMIT"
    assert res_cap.headers.get("Retry-After") == "3600"

    # 3. Biz B is NOT affected by Biz A's cap -> 200 OK
    res_b = client.post("/api/chat", headers={"Authorization": f"Bearer {tok_b}"}, json={"message": "biz b ok"})
    assert res_b.status_code == 200

    # 4. Verify audit_events rows contain metadata only (never prompt/answer text)
    db = SessionLocal()
    try:
        rows = db.query(AuditEvent).filter(AuditEvent.business_id == uuid.UUID(biz_a)).all()
        chat_rows = [r for r in rows if r.event_type == "chat.query"]
        assert len(chat_rows) == 2
        for row in rows:
            meta_str = str(row.metadata_json)
            assert secret_prompt not in meta_str
            assert secret_answer not in meta_str
        for row in chat_rows:
            assert "outcome" in row.metadata_json
    finally:
        db.close()

    monkeypatch.setattr(settings, "CHAT_DAILY_LIMIT_PER_BUSINESS", 200)


def test_audit_events_append_only_trigger_blocks_update():
    _, biz_id = _register_and_login("Trigger")
    db = SessionLocal()
    try:
        evt = AuditEvent(
            business_id=uuid.UUID(biz_id),
            event_type="chat.query",
            actor_type="user",
            metadata_json={"outcome": "ok"},
        )
        db.add(evt)
        db.commit()

        with pytest.raises(Exception) as exc_info:
            db.execute(
                text("UPDATE audit_events SET event_type = 'tampered' WHERE id = :id"),
                {"id": evt.id},
            )
            db.commit()
        assert "append-only" in str(exc_info.value).lower()
    finally:
        db.rollback()
        db.close()


@pytest.mark.skipif(os.getenv("RUN_LIVE_LLM") != "1", reason="Live LLM tests require RUN_LIVE_LLM=1")
def test_live_llm_chat_opt_in():
    """Opt-in live LLM test (never run in default CI)."""
    pass
