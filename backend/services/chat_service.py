"""
Chat Orchestration Service (Day 8).

Hardens POST /api/chat around graph.workflow.run_chat_query with:
- History sanitation, turn/char trimming, and single-place mapping
- Per-user sliding-window rate limiting (in-memory; production requires Redis/shared store)
- Per-business 24h daily cap counted from audit_events
- Dedicated bounded worker pool & concurrency semaphore (DB session released before LLM call)
- Strict timeout, never-crash 7-field normalization, and safe fallbacks (HTTP 200)
- Metadata-only structured logging & audit_events persistence (never logs message/answer text)
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from decimal import Decimal
import math
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple
import uuid

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.auth.schemas import TokenPayload
from backend.core.config import settings
from backend.core.logging import logger
from backend.database.session import SessionLocal
from backend.models.businesses import Business
from backend.schemas.chat import ChatHistoryItem, ChatLimitsInfo, ChatRequest, ChatResponse, ChatStatusResponse
from backend.services.audit_service import count_recent_events, record_event
from backend.services.conversation_service import (
    begin_conversation_turn,
    finish_conversation_turn,
    release_processing_lock,
)

SAFE_FAILURE_MESSAGE = "I could not complete this request right now. Please try again."
BUSY_FALLBACK_MESSAGE = "The assistant is currently busy handling other requests. Please retry in a moment."


class SlidingWindowRateLimiter:
    """
    Thread-safe in-memory per-user sliding-window rate limiter.
    NOTE: In-memory only — multi-worker/multi-instance production deployments require
    a shared store (e.g., Redis) for global rate enforcement.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = {}

    def check_and_record(self, key: str, max_per_minute: int) -> Tuple[bool, int]:
        """
        Returns (allowed, retry_after_seconds).
        If allowed is True, records the hit at current clock timestamp.
        """
        now = self._clock()
        window_start = now - 60.0
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= window_start:
                q.popleft()
            if len(q) >= max_per_minute:
                oldest = q[0]
                retry_after = max(1, int(math.ceil(60.0 - (now - oldest))))
                return False, retry_after
            q.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# Global singletons for rate limiting & bounded graph execution
_rate_limiter = SlidingWindowRateLimiter()
_executor_lock = threading.Lock()
_executor: Optional[ThreadPoolExecutor] = None
_semaphore: Optional[threading.Semaphore] = None
_semaphore_limit: Optional[int] = None


def _get_concurrency_primitives() -> Tuple[ThreadPoolExecutor, threading.Semaphore]:
    global _executor, _semaphore, _semaphore_limit
    limit = max(1, int(settings.CHAT_MAX_CONCURRENCY))
    with _executor_lock:
        if _executor is None or _semaphore is None or _semaphore_limit != limit:
            if _executor is not None:
                _executor.shutdown(wait=False)
            _executor = ThreadPoolExecutor(max_workers=limit, thread_name_prefix="chat-graph")
            _semaphore = threading.Semaphore(limit)
            _semaphore_limit = limit
        return _executor, _semaphore


def _import_run_chat_query() -> Callable[..., Any]:
    """
    Lazy-import run_chat_query so missing/broken agent dependencies (e.g., langgraph)
    cannot prevent the FastAPI backend from booting.
    """
    from graph.workflow import run_chat_query

    return run_chat_query


def trim_and_map_history(
    history: List[ChatHistoryItem],
    max_turns: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> List[Dict[str, str]]:
    """
    Keep at most the last `max_turns` turns and cap total character count to `max_chars`
    by dropping the oldest turns first. Maps to the exact shape run_chat_query expects.
    """
    turns_cap = settings.CHAT_HISTORY_MAX_TURNS if max_turns is None else max_turns
    chars_cap = settings.CHAT_HISTORY_MAX_CHARS if max_chars is None else max_chars

    if not history or turns_cap <= 0 or chars_cap <= 0:
        return []

    recent = history[-turns_cap:]
    kept_reversed: List[Dict[str, str]] = []
    total_chars = 0

    for item in reversed(recent):
        text = item.content
        if total_chars + len(text) > chars_cap:
            break
        kept_reversed.append({"role": item.role, "content": text})
        total_chars += len(text)

    kept_reversed.reverse()
    return kept_reversed


def _coerce_json_value(val: Any) -> Any:
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, dict):
        return {str(k): _coerce_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_coerce_json_value(v) for v in val]
    return str(val)


def _coerce_str_list(val: Any) -> List[str]:
    if not isinstance(val, (list, tuple)):
        return []
    return [str(x) for x in val if x is not None and str(x).strip()]


def normalize_chat_response(
    raw: Any,
    default_report_type: str = "daily",
    default_currency: str = "INR",
) -> Tuple[ChatResponse, bool]:
    """
    Normalize any graph output into the exact 7-field ChatResponse.
    Returns (ChatResponse, is_valid).
    """
    if not isinstance(raw, dict):
        return build_fallback_response("fallback_invalid", default_report_type, default_currency), False

    summary_raw = raw.get("summary")
    if not isinstance(summary_raw, str) or not summary_raw.strip():
        return build_fallback_response("fallback_invalid", default_report_type, default_currency), False

    ev_raw = raw.get("evidence")
    evidence = [_coerce_json_value(item) for item in ev_raw] if isinstance(ev_raw, (list, tuple)) else []

    report_type = str(raw.get("report_type") or default_report_type).strip() or default_report_type
    currency = str(raw.get("currency") or default_currency).strip().upper()[:3] or default_currency

    resp = ChatResponse(
        summary=summary_raw.strip(),
        evidence=evidence,
        caveats=_coerce_str_list(raw.get("caveats")),
        recommendations=_coerce_str_list(raw.get("recommendations")),
        missing_parts=_coerce_str_list(raw.get("missing_parts")),
        report_type=report_type,
        currency=currency,
    )
    return resp, True


def build_fallback_response(
    outcome: str,
    report_type: str = "daily",
    currency: str = "INR",
) -> ChatResponse:
    """
    Safe 7-field fallback response on internal timeout, busy, error, or invalid graph output.
    Never leaks exception text or stack traces.
    """
    msg = BUSY_FALLBACK_MESSAGE if outcome == "fallback_busy" else SAFE_FAILURE_MESSAGE
    return ChatResponse(
        summary=msg,
        evidence=[],
        caveats=[f"fallback:{outcome}"],
        recommendations=[],
        missing_parts=[],
        report_type=report_type,
        currency=currency,
    )


def _record_chat_audit(
    business_id_str: str,
    user_id_str: str,
    metadata: Dict[str, Any],
    event_type: str = "chat.query",
) -> None:
    """Persist metadata-only audit_events row using a fresh short-lived DB session."""
    try:
        biz_uuid = uuid.UUID(str(business_id_str))
    except (ValueError, TypeError):
        return

    actor_uuid: Optional[uuid.UUID] = None
    try:
        actor_uuid = uuid.UUID(str(user_id_str))
    except (ValueError, TypeError):
        actor_uuid = None

    db = SessionLocal()
    try:
        record_event(
            db,
            business_id=biz_uuid,
            event_type=event_type,
            actor_type="user",
            actor_id=actor_uuid,
            metadata=metadata,
        )
    except Exception as exc:
        logger.warning(f"Failed to persist chat.query audit event: {type(exc).__name__}")
    finally:
        db.close()


def _log_chat_event(
    *,
    request_id: str,
    business_id: str,
    user_id: str,
    message_len: int,
    history_len: int,
    history_turns_used: int,
    duration_ms: float,
    outcome: str,
) -> None:
    """Emit one structured metadata-only log line (NEVER logs message/history/answer text)."""
    logger.info(
        f"chat.query request_id={request_id} business_id={business_id} user_id={user_id} "
        f"message_len={message_len} history_len={history_len} history_turns_used={history_turns_used} "
        f"duration_ms={duration_ms:.2f} outcome={outcome}"
    )


def get_chat_status() -> ChatStatusResponse:
    """Check whether graph.workflow.run_chat_query imports and OPENAI_API_KEY is set."""
    graph_available = False
    try:
        fn = _import_run_chat_query()
        graph_available = callable(fn)
    except Exception:
        graph_available = False

    llm_configured = bool(settings.OPENAI_API_KEY and settings.OPENAI_API_KEY.strip())
    return ChatStatusResponse(
        graph_available=graph_available,
        llm_configured=llm_configured,
        limits=ChatLimitsInfo(
            per_minute=settings.CHAT_RATE_LIMIT_PER_MINUTE,
            daily_per_business=settings.CHAT_DAILY_LIMIT_PER_BUSINESS,
            timeout_seconds=settings.CHAT_TIMEOUT_SECONDS,
        ),
    )


def execute_chat_query(
    *,
    request_data: ChatRequest,
    current_user: TokenPayload,
    request_id: str,
    db: Optional[Session] = None,
    out_proposal_ids: Optional[List[str]] = None,
) -> Tuple[ChatResponse, Optional[uuid.UUID]]:
    """
    Orchestrate one authenticated chat query safely with Option B persisted conversations.
    - Rate limit & daily cap raise HTTP 429 with Retry-After.
    - Ownership/lock/quota checks raise HTTP 404 or 409.
    - Failure to persist the initial user message raises HTTP 503.
    - Everything after validation/user-save never raises: failures return safe 7-field fallback HTTP 200.
    Returns (ChatResponse, conversation_id).
    """
    t0 = time.perf_counter()
    biz_id_str = str(current_user.business_id)
    user_id_str = str(current_user.sub)
    msg_len = len(request_data.message)
    raw_hist_len = len(request_data.conversation_history)
    client_history_ignored = raw_hist_len > 0
    report_type_guess = "monthly" if "month" in request_data.message.lower() else "daily"
    currency = "INR"

    # 1. Per-user sliding-window rate limit
    allowed, retry_after = _rate_limiter.check_and_record(
        key=f"{biz_id_str}:{user_id_str}",
        max_per_minute=settings.CHAT_RATE_LIMIT_PER_MINUTE,
    )
    if not allowed:
        dur_ms = (time.perf_counter() - t0) * 1000.0
        _log_chat_event(
            request_id=request_id,
            business_id=biz_id_str,
            user_id=user_id_str,
            message_len=msg_len,
            history_len=raw_hist_len,
            history_turns_used=0,
            duration_ms=dur_ms,
            outcome="rate_limited",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "CHAT_RATE_LIMITED",
                "message": "Too many chat requests. Please wait before retrying.",
            },
            headers={"Retry-After": str(retry_after)},
        )

    # 2. Check UUID validity (synthetic non-UUID unit tests fall back to stateless execution)
    biz_uuid: Optional[uuid.UUID] = None
    user_uuid: Optional[uuid.UUID] = None
    try:
        biz_uuid = uuid.UUID(biz_id_str)
        user_uuid = uuid.UUID(user_id_str)
    except (ValueError, TypeError):
        pass

    conv_id: Optional[uuid.UUID] = None
    turn_index = 1
    is_new_conv = False
    mapped_history: List[Dict[str, str]] = []

    # 3. Daily cap, currency lookup, and short transaction to lock/create conversation & save user message
    if db is not None and biz_uuid is not None and user_uuid is not None:
        try:
            biz = db.query(Business).filter(Business.id == biz_uuid).first()
            if biz and getattr(biz, "currency", None):
                currency = str(biz.currency)
            daily_count = count_recent_events(
                db,
                business_id=biz_uuid,
                event_type="chat.query",
                hours=24,
            )
            if daily_count >= settings.CHAT_DAILY_LIMIT_PER_BUSINESS:
                dur_ms = (time.perf_counter() - t0) * 1000.0
                _log_chat_event(
                    request_id=request_id,
                    business_id=biz_id_str,
                    user_id=user_id_str,
                    message_len=msg_len,
                    history_len=raw_hist_len,
                    history_turns_used=0,
                    duration_ms=dur_ms,
                    outcome="daily_limit",
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "CHAT_DAILY_LIMIT",
                        "message": "Daily chat quota exceeded for this business.",
                    },
                    headers={"Retry-After": "3600"},
                )

            try:
                conv_id, turn_index, mapped_history, is_new_conv = begin_conversation_turn(
                    db,
                    business_id=biz_uuid,
                    user_id=user_uuid,
                    conversation_id=request_data.conversation_id,
                    message=request_data.message,
                    request_id=request_id,
                )
            except HTTPException:
                raise
            except Exception as exc:
                logger.error(f"Failed to persist user message request_id={request_id}: {type(exc).__name__}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "USER_MESSAGE_PERSISTENCE_FAILED",
                        "message": "Unable to persist chat message right now. Please retry.",
                    },
                )
        finally:
            try:
                db.close()
            except Exception:
                pass
    else:
        # Synthetic non-UUID unit test fallback
        mapped_history = trim_and_map_history(request_data.conversation_history)

    turns_used = len(mapped_history)

    # 4. Never-crash execution block (DB session is closed!)
    outcome = "ok"
    response: Optional[ChatResponse] = None
    raw_result: Any = None
    executor, semaphore = _get_concurrency_primitives()

    acquired = False
    try:
        acquired = semaphore.acquire(timeout=max(0.05, float(settings.CHAT_QUEUE_WAIT_SECONDS)))
        if not acquired:
            outcome = "fallback_busy"
            response = build_fallback_response(outcome, report_type_guess, currency)
        else:
            run_chat_fn = _import_run_chat_query()
            future = executor.submit(
                run_chat_fn,
                business_id=biz_id_str,
                message=request_data.message,
                conversation_history=mapped_history,
            )
            try:
                raw_result = future.result(timeout=max(0.05, float(settings.CHAT_TIMEOUT_SECONDS)))
                response, is_valid = normalize_chat_response(
                    raw_result,
                    default_report_type=report_type_guess,
                    default_currency=currency,
                )
                if not is_valid:
                    outcome = "fallback_invalid"
            except FuturesTimeoutError:
                future.cancel()
                outcome = "fallback_timeout"
                response = build_fallback_response(outcome, report_type_guess, currency)
    except Exception:
        logger.exception(f"Chat orchestration error request_id={request_id}")
        outcome = "fallback_error"
        response = build_fallback_response(outcome, report_type_guess, currency)
    finally:
        if acquired:
            semaphore.release()

    assert response is not None

    # 4a. Invoke M4's action planner when invoice/overdue/reminder queries have no inline proposals
    if (
        outcome == "ok"
        and isinstance(raw_result, dict)
        and "proposals" not in raw_result
        and any(w in request_data.message.lower() for w in ("invoice", "overdue", "remind"))
    ):
        try:
            from agents.actions import plan_actions

            plan = plan_actions(biz_id_str)
            if getattr(plan, "proposals", None):
                raw_result["proposals"] = [p.model_dump(mode="json") for p in plan.proposals[:5]]
        except Exception as exc:
            logger.warning(f"Action planner invocation skipped request_id={request_id}: {type(exc).__name__}")

    # 4b. Proposal intake hook (never affects the 7-field response or turns good answer into error)
    if (
        outcome == "ok"
        and isinstance(raw_result, dict)
        and isinstance(raw_result.get("proposals"), list)
        and raw_result["proposals"]
        and biz_uuid is not None
    ):
        intake_db = SessionLocal()
        try:
            from backend.services.proposal_intake_service import persist_drafts

            agent_name = str(raw_result.get("agent_name") or "action_planner")
            intake_res = persist_drafts(
                intake_db,
                business_id=biz_uuid,
                user_id=user_uuid,
                drafts=raw_result["proposals"],
                agent_name=agent_name,
                conversation_id=str(conv_id) if conv_id else None,
                request_id=request_id,
            )
            if out_proposal_ids is not None:
                out_proposal_ids.extend(intake_res.get("created") or [])
                out_proposal_ids.extend(intake_res.get("duplicates") or [])
            rejected_list = intake_res.get("rejected") or []
            if rejected_list:
                codes = [
                    err.get("code", "UNKNOWN")
                    for item in rejected_list
                    for err in (item.get("errors") or [])
                ]
                _record_chat_audit(
                    biz_id_str,
                    user_id_str,
                    metadata={
                        "request_id": request_id,
                        "rejected_count": len(rejected_list),
                        "error_codes": codes[:10],
                    },
                    event_type="proposal.rejected_invalid",
                )
        except Exception as exc:
            logger.warning(f"Proposal intake failed request_id={request_id}: {type(exc).__name__}")
            _record_chat_audit(
                biz_id_str,
                user_id_str,
                metadata={
                    "request_id": request_id,
                    "error_type": type(exc).__name__,
                },
                event_type="proposal.rejected_invalid",
            )
        finally:
            intake_db.close()

    # 5. Second short transaction: persist assistant message & reset status='idle'
    assistant_persist_failed = False
    if conv_id is not None and biz_uuid is not None and user_uuid is not None:
        try:
            saved = finish_conversation_turn(
                business_id=biz_uuid,
                user_id=user_uuid,
                conversation_id=conv_id,
                assistant_response=response,
                outcome=outcome,
                request_id=request_id,
            )
            if not saved:
                assistant_persist_failed = True
        finally:
            release_processing_lock(
                business_id=biz_uuid,
                user_id=user_uuid,
                conversation_id=conv_id,
            )

    dur_ms = (time.perf_counter() - t0) * 1000.0

    # 6. Observability: structured log + audit_events (metadata only)
    _log_chat_event(
        request_id=request_id,
        business_id=biz_id_str,
        user_id=user_id_str,
        message_len=msg_len,
        history_len=raw_hist_len,
        history_turns_used=turns_used,
        duration_ms=dur_ms,
        outcome=outcome,
    )
    if is_new_conv and conv_id is not None:
        _record_chat_audit(
            biz_id_str,
            user_id_str,
            metadata={"request_id": request_id, "conversation_id": str(conv_id)},
            event_type="conversation.created",
        )
    _record_chat_audit(
        biz_id_str,
        user_id_str,
        metadata={
            "request_id": request_id,
            "conversation_id": str(conv_id) if conv_id else None,
            "turn_index": turn_index,
            "client_history_ignored": client_history_ignored,
            "assistant_persist_failed": assistant_persist_failed,
            "message_len": msg_len,
            "history_len": raw_hist_len,
            "history_turns_used": turns_used,
            "duration_ms": round(dur_ms, 2),
            "outcome": outcome,
        },
    )

    return response, conv_id
