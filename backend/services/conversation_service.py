"""
Persisted Conversation & Message Management Service (Day 9, Option B).

Enforces strict user-private + tenant isolation:
every query scopes by BOTH business_id (via scoped()) AND user_id.
Foreign/other-user conversations always return 404 (never 403).
"""

from datetime import datetime, timedelta, timezone
import json
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.logging import logger
from backend.database.session import SessionLocal
from backend.models.conversation import Conversation, ConversationMessage
from backend.schemas.chat import ChatResponse, strip_control_chars
from backend.schemas.common import Page
from backend.schemas.conversation import (
    ConversationDetailResponse,
    ConversationListItem,
    ConversationRead,
    ConversationUpdateRequest,
    MessageRead,
)
from backend.services.audit_service import record_event
from backend.services.query_filters import scoped

MAX_STRUCTURED_BYTES = 65536  # 64 KB cap for structured JSONB column


def derive_title(first_message: str) -> str:
    """Derive a clean conversation title (<= 80 chars) from the first user message."""
    cleaned = " ".join(strip_control_chars(first_message).split()).strip()
    if not cleaned:
        return "New Conversation"
    if len(cleaned) <= 80:
        return cleaned
    return cleaned[:77].rstrip() + "..."


def is_processing_stale(
    conv: Conversation,
    timeout_seconds: int,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> bool:
    """
    Returns True if a 'processing' lock is older than timeout_seconds + 10s
    (or missing timestamp), allowing recovery from crashed workers.
    """
    if conv.processing_started_at is None:
        return True
    started = conv.processing_started_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return (now_fn() - started) > timedelta(seconds=timeout_seconds + 10)


def cap_structured_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure structured 7-field JSON fits within the 64 KB DB cap."""
    encoded = json.dumps(payload, default=str).encode("utf-8")
    if len(encoded) <= MAX_STRUCTURED_BYTES:
        return payload
    trimmed = dict(payload)
    evidence = list(trimmed.get("evidence") or [])
    while evidence and len(json.dumps(trimmed, default=str).encode("utf-8")) > MAX_STRUCTURED_BYTES:
        evidence.pop()
        trimmed["evidence"] = evidence
    if len(json.dumps(trimmed, default=str).encode("utf-8")) > MAX_STRUCTURED_BYTES:
        trimmed["evidence"] = []
        trimmed["summary"] = str(trimmed.get("summary", ""))[:4000]
    return trimmed


def build_history_from_messages(
    messages: List[ConversationMessage],
    max_turns: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> List[Dict[str, str]]:
    """
    Build LLM-ready conversation history from persisted ConversationMessage rows.
    - Excludes fallback turns (assistant outcome != 'ok') AND their paired user message
      so transient failures never poison future context.
    - Trims to last max_turns and max_chars (dropping oldest first).
    """
    turns_cap = settings.CHAT_HISTORY_MAX_TURNS if max_turns is None else max_turns
    chars_cap = settings.CHAT_HISTORY_MAX_CHARS if max_chars is None else max_chars

    if not messages or turns_cap <= 0 or chars_cap <= 0:
        return []

    # Filter out failed pairs: walk chronologically and pair user -> assistant
    clean_msgs: List[Dict[str, str]] = []
    i = 0
    n = len(messages)
    while i < n:
        m = messages[i]
        if m.role == "user":
            if i + 1 < n and messages[i + 1].role == "assistant":
                nxt = messages[i + 1]
                if nxt.outcome == "ok":
                    clean_msgs.append({"role": "user", "content": m.content})
                    clean_msgs.append({"role": "assistant", "content": nxt.content})
                i += 2
            else:
                # Trailing user message without assistant reply
                clean_msgs.append({"role": "user", "content": m.content})
                i += 1
        else:
            if m.outcome == "ok":
                clean_msgs.append({"role": "assistant", "content": m.content})
            i += 1

    # Apply turn and character caps (oldest dropped first)
    recent = clean_msgs[-turns_cap:]
    kept_reversed: List[Dict[str, str]] = []
    total_chars = 0
    for item in reversed(recent):
        txt = item["content"]
        if total_chars + len(txt) > chars_cap:
            break
        kept_reversed.append(item)
        total_chars += len(txt)

    kept_reversed.reverse()
    return kept_reversed


def begin_conversation_turn(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: Optional[uuid.UUID],
    message: str,
    request_id: str,
) -> Tuple[uuid.UUID, int, List[Dict[str, str]], bool]:
    """
    Short transaction before calling the graph:
    - Creates a new conversation OR locks existing conversation FOR UPDATE.
    - Enforces user-private + business_id ownership (404 on mismatch).
    - Enforces CONVERSATION_BUSY (409) and CONVERSATION_FULL (409).
    - Inserts the user message and sets status='processing', then commits.
    Returns (conv_id, user_seq, server_built_history, is_new_conversation).
    """
    now = datetime.now(timezone.utc)

    if conversation_id is None:
        conv = Conversation(
            business_id=business_id,
            user_id=user_id,
            title=derive_title(message),
            status="processing",
            processing_started_at=now,
            message_count=1,
            is_archived=False,
            last_message_at=now,
        )
        db.add(conv)
        db.flush()

        user_msg = ConversationMessage(
            conversation_id=conv.id,
            business_id=business_id,
            seq=1,
            role="user",
            content=message,
            structured=None,
            outcome="ok",
            request_id=request_id,
        )
        db.add(user_msg)
        db.commit()
        return conv.id, 1, [], True

    # Existing conversation: lock row scoped by business_id AND user_id
    stmt = (
        scoped(Conversation, business_id)
        .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        .with_for_update()
    )
    conv = db.scalars(stmt).first()
    if not conv:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    if conv.status == "processing" and not is_processing_stale(conv, settings.CHAT_TIMEOUT_SECONDS):
        raise HTTPException(
            status_code=status.HTTP_409_CONVERSATION_BUSY
            if hasattr(status, "HTTP_409_CONVERSATION_BUSY")
            else status.HTTP_409_CONFLICT,
            detail={
                "code": "CONVERSATION_BUSY",
                "message": "This conversation is currently processing another request. Please wait.",
            },
        )

    if conv.message_count + 2 > settings.CHAT_MAX_MESSAGES_PER_CONVERSATION:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CONVERSATION_FULL",
                "message": "This conversation has reached its maximum message limit. Please start a new conversation.",
            },
        )

    # Load prior messages for server-built history
    msg_stmt = (
        scoped(ConversationMessage, business_id)
        .where(ConversationMessage.conversation_id == conv.id)
        .order_by(ConversationMessage.seq.asc())
    )
    prior_messages = list(db.scalars(msg_stmt).all())
    history = build_history_from_messages(prior_messages)

    next_seq = conv.message_count + 1
    conv.status = "processing"
    conv.processing_started_at = now
    conv.message_count = next_seq
    conv.last_message_at = now

    user_msg = ConversationMessage(
        conversation_id=conv.id,
        business_id=business_id,
        seq=next_seq,
        role="user",
        content=message,
        structured=None,
        outcome="ok",
        request_id=request_id,
    )
    db.add(user_msg)
    db.commit()
    return conv.id, next_seq, history, False


def finish_conversation_turn(
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    assistant_response: ChatResponse,
    outcome: str,
    request_id: str,
) -> bool:
    """
    Second short transaction after graph completes:
    Inserts assistant message, updates message_count & last_message_at, resets status='idle'.
    Returns True if persisted, False on DB error (never raises so answer still returns).
    """
    db = SessionLocal()
    try:
        stmt = (
            scoped(Conversation, business_id)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .with_for_update()
        )
        conv = db.scalars(stmt).first()
        if not conv:
            return False

        now = datetime.now(timezone.utc)
        next_seq = conv.message_count + 1
        structured_json = cap_structured_payload(assistant_response.model_dump())

        asst_msg = ConversationMessage(
            conversation_id=conv.id,
            business_id=business_id,
            seq=next_seq,
            role="assistant",
            content=assistant_response.summary[:8000],
            structured=structured_json,
            outcome=outcome,
            request_id=request_id,
        )
        db.add(asst_msg)

        conv.message_count = next_seq
        conv.last_message_at = now
        conv.status = "idle"
        conv.processing_started_at = None
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        logger.warning(f"Assistant message persistence failed request_id={request_id}: {type(exc).__name__}")
        return False
    finally:
        db.close()


def release_processing_lock(
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> None:
    """Safety net (try/finally) to reset conversation status back to 'idle'."""
    db = SessionLocal()
    try:
        stmt = (
            scoped(Conversation, business_id)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        )
        conv = db.scalars(stmt).first()
        if conv and conv.status == "processing":
            conv.status = "idle"
            conv.processing_started_at = None
            db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# CRUD Endpoints for /api/conversations (User-Private + Tenant-Scoped)
# ---------------------------------------------------------------------------

def list_conversations(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    is_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> Page[ConversationListItem]:
    base = scoped(Conversation, business_id).where(
        Conversation.user_id == user_id,
        Conversation.is_archived == is_archived,
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)

    items_stmt = (
        base.order_by(Conversation.last_message_at.desc().nulls_last(), Conversation.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(db.scalars(items_stmt).all())
    items = [ConversationListItem.model_validate(r) for r in rows]
    return Page[ConversationListItem](
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


def get_conversation_detail(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
) -> ConversationDetailResponse:
    conv = db.scalars(
        scoped(Conversation, business_id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    ).first()
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")

    msg_base = scoped(ConversationMessage, business_id).where(
        ConversationMessage.conversation_id == conv.id
    )
    total_msgs = int(db.scalar(select(func.count()).select_from(msg_base.subquery())) or 0)

    msg_rows = list(
        db.scalars(msg_base.order_by(ConversationMessage.seq.asc()).limit(limit).offset(offset)).all()
    )
    messages = [MessageRead.model_validate(m) for m in msg_rows]

    return ConversationDetailResponse(
        conversation=ConversationRead.model_validate(conv),
        messages=messages,
        total_messages=total_msgs,
        limit=limit,
        offset=offset,
    )


def update_conversation(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: ConversationUpdateRequest,
) -> ConversationRead:
    conv = db.scalars(
        scoped(Conversation, business_id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    ).first()
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")

    if payload.title is not None:
        conv.title = payload.title
    if payload.is_archived is not None:
        conv.is_archived = payload.is_archived

    db.commit()
    db.refresh(conv)
    return ConversationRead.model_validate(conv)


def delete_conversation(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> None:
    conv = db.scalars(
        scoped(Conversation, business_id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    ).first()
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")

    msg_cnt = conv.message_count
    db.delete(conv)
    db.commit()

    record_event(
        db,
        business_id=business_id,
        event_type="conversation.deleted",
        actor_type="user",
        actor_id=user_id,
        metadata={"conversation_id": str(conversation_id), "message_count": msg_cnt},
    )
