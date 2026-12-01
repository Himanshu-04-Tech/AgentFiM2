"""
Unit tests for Day 9 Conversation History Builder, Title Derivation, Validation, and Stale Lock Logic (no DB).
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import uuid
import pytest

from backend.models.conversation import Conversation, ConversationMessage
from backend.schemas.chat import ChatRequest, ChatResponse
from backend.schemas.conversation import ConversationUpdateRequest
from backend.services.conversation_service import (
    build_history_from_messages,
    cap_structured_payload,
    derive_title,
    is_processing_stale,
)


def _msg(seq: int, role: str, content: str, outcome: str = "ok"):
    return SimpleNamespace(seq=seq, role=role, content=content, outcome=outcome)


def test_build_history_excludes_fallback_pairs_and_trims_oldest():
    msgs = [
        _msg(1, "user", "First question", "ok"),
        _msg(2, "assistant", "First answer", "ok"),
        _msg(3, "user", "Question that timed out", "ok"),
        _msg(4, "assistant", "I could not complete this request.", "fallback_timeout"),
        _msg(5, "user", "Second valid question", "ok"),
        _msg(6, "assistant", "Second valid answer", "ok"),
    ]
    hist = build_history_from_messages(msgs, max_turns=10, max_chars=10000)
    # Fallback pair (seq 3, 4) must be excluded completely
    assert len(hist) == 4
    assert [m["content"] for m in hist] == [
        "First question",
        "First answer",
        "Second valid question",
        "Second valid answer",
    ]
    assert all(m["role"] in ("user", "assistant") for m in hist)

    # Trim by max_turns=2 -> keeps only last pair
    hist_2 = build_history_from_messages(msgs, max_turns=2, max_chars=10000)
    assert [m["content"] for m in hist_2] == ["Second valid question", "Second valid answer"]

    # Trim by max_chars=45 -> keeps only last pair (len = 21 + 19 = 40 <= 45)
    hist_c = build_history_from_messages(msgs, max_turns=10, max_chars=45)
    assert [m["content"] for m in hist_c] == ["Second valid question", "Second valid answer"]


def test_derive_title_sanitizes_and_truncates():
    raw = "  What\x00   was   my \n\t net cash flow   for   the   entire   fiscal   year   2025-2026   and   how   does   it   compare?  "
    title = derive_title(raw)
    assert len(title) <= 80
    assert "\x00" not in title
    assert "  " not in title
    assert title.endswith("...")


def test_request_and_update_validation():
    # Bad conversation_id UUID format -> validation error
    with pytest.raises(Exception):
        ChatRequest(message="hi", conversation_id="not-a-uuid")
    # Extra field business_id -> validation error
    with pytest.raises(Exception):
        ChatRequest(message="hi", business_id=str(uuid.uuid4()))

    # ConversationUpdateRequest
    upd = ConversationUpdateRequest(title="  Renamed\x00   Thread  ", is_archived=True)
    assert upd.title == "Renamed Thread"
    with pytest.raises(Exception):
        ConversationUpdateRequest(title="   ")
    with pytest.raises(Exception):
        ConversationUpdateRequest(title="a" * 81)
    with pytest.raises(Exception):
        ConversationUpdateRequest(title="ok", business_id=str(uuid.uuid4()))


def test_processing_marker_staleness_with_fake_clock():
    t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
    conv_none = SimpleNamespace(processing_started_at=None)
    assert is_processing_stale(conv_none, timeout_seconds=60) is True

    conv_active = SimpleNamespace(processing_started_at=t0)
    # At t0 + 65s (within 60 + 10 = 70s) -> NOT stale
    assert is_processing_stale(conv_active, timeout_seconds=60, now_fn=lambda: t0 + timedelta(seconds=65)) is False
    # At t0 + 71s (past 60 + 10 = 70s) -> STALE
    assert is_processing_stale(conv_active, timeout_seconds=60, now_fn=lambda: t0 + timedelta(seconds=71)) is True


def test_structured_payload_cap_and_7_fields():
    resp = ChatResponse(summary="ok")
    assert set(resp.model_dump().keys()) == {
        "summary",
        "evidence",
        "caveats",
        "recommendations",
        "missing_parts",
        "report_type",
        "currency",
    }
    huge = {"summary": "ok", "evidence": [{"blob": "x" * 1000} for _ in range(100)]}
    capped = cap_structured_payload(huge)
    import json
    assert len(json.dumps(capped).encode("utf-8")) <= 65536
