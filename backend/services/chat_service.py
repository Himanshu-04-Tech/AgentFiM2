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
            event_type="chat.query",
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
) -> ChatResponse:
    """
    Orchestrate one authenticated chat query safely.
    - Rate limit & daily cap raise HTTP 429 with Retry-After.
    - Everything after validation never raises: failures return safe 7-field fallback HTTP 200.
    """
    t0 = time.perf_counter()
    biz_id_str = str(current_user.business_id)
    user_id_str = str(current_user.sub)
    msg_len = len(request_data.message)
    raw_hist_len = len(request_data.conversation_history)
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

    # 2. Per-business daily cap & currency lookup (release DB session before LLM call)
    if db is not None:
        try:
            biz_uuid = uuid.UUID(biz_id_str)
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
        except HTTPException:
            raise
        except Exception:
            # Do not fail chat if DB metadata lookup has a transient error
            pass
        finally:
            try:
                db.close()
            except Exception:
                pass

    # 3. Trim & map history in one place
    mapped_history = trim_and_map_history(request_data.conversation_history)
    turns_used = len(mapped_history)

    # 4. Never-crash execution block
    outcome = "ok"
    response: Optional[ChatResponse] = None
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
    dur_ms = (time.perf_counter() - t0) * 1000.0

    # 5. Observability: structured log + audit_events (metadata only)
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
    _record_chat_audit(
        biz_id_str,
        user_id_str,
        metadata={
            "request_id": request_id,
            "message_len": msg_len,
            "history_len": raw_hist_len,
            "history_turns_used": turns_used,
            "duration_ms": round(dur_ms, 2),
            "outcome": outcome,
        },
    )

    return response
