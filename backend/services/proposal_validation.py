"""
Strict payload validation, canonical SHA-256 hashing, risk floor enforcement,
and structured validation error codes for Day 10 Action Proposals.
"""

from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend.core.config import settings
from backend.models.constants import (
    PROPOSAL_ACTION_CASH_FLOW_ALERT,
    PROPOSAL_ACTION_EXPENSE_REVIEW,
    PROPOSAL_ACTION_INVOICE_REMINDER,
    PROPOSAL_ACTION_OTHER,
    PROPOSAL_ACTION_TYPES,
    PROPOSAL_RISK_FLOORS,
    PROPOSAL_RISK_LEVELS,
    PROPOSAL_RISK_LOW,
    PROPOSAL_RISK_MEDIUM,
    PROPOSAL_RISK_ORDER,
)
from backend.schemas.chat import strip_control_chars

# Documented validation error codes
ERR_PAYLOAD_INVALID = "PAYLOAD_INVALID"
ERR_PAYLOAD_RECIPIENT_MISMATCH = "PAYLOAD_RECIPIENT_MISMATCH"
ERR_ENTITY_NOT_FOUND = "ENTITY_NOT_FOUND"
ERR_ENTITY_NOT_ACTIONABLE = "ENTITY_NOT_ACTIONABLE"
ERR_EVIDENCE_MISMATCH = "EVIDENCE_MISMATCH"
ERR_AGENT_NOT_ALLOWED = "AGENT_NOT_ALLOWED"
ERR_PENDING_LIMIT_REACHED = "PENDING_LIMIT_REACHED"
ERR_DUPLICATE_PROPOSAL = "DUPLICATE_PROPOSAL"

SERVER_CONTROLLED_FIELDS = frozenset({
    "id",
    "business_id",
    "status",
    "requires_approval",
    "requested_by",
    "decided_by",
    "decided_at",
    "decision_note",
    "executed_at",
    "execution_result",
    "error_message",
    "expires_at",
    "payload_sha256",
    "verification",
    "created_at",
    "updated_at",
})

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def strip_body_control_chars(value: str) -> str:
    """Strip control characters except newline (\n) and tab (\t)."""
    return "".join(
        ch for ch in value
        if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127)
    )


def _validate_email(value: str, field_name: str = "email") -> str:
    cleaned = strip_control_chars(value).strip()
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise ValueError(f"{field_name} must be a valid email address")
    return cleaned


def _json_depth(obj: Any, current: int = 0) -> int:
    if isinstance(obj, dict):
        if not obj:
            return current + 1
        return max(_json_depth(v, current + 1) for v in obj.values())
    if isinstance(obj, list):
        if not obj:
            return current + 1
        return max(_json_depth(v, current + 1) for v in obj)
    return current


MAX_EXPENSE_REVIEW_WINDOW_DAYS = 366
MAX_EVIDENCE_TEXT_CHARS = 100


def _find_non_json_value(obj: Any, path: str = "payload") -> Optional[str]:
    """
    Path of the first value that cannot be stored as standard JSON (NaN/Infinity floats,
    non-finite Decimals, sets, bytes, arbitrary objects), or None when everything is fine.
    PostgreSQL JSONB rejects NaN/Infinity, and json.dumps fails on unknown types, so such
    payloads must be refused up front instead of crashing intake at insert time.
    """
    if obj is None or isinstance(obj, (bool, str, int)):
        return None
    if isinstance(obj, float):
        return None if math.isfinite(obj) else path
    if isinstance(obj, Decimal):
        return None if obj.is_finite() else path
    if isinstance(obj, (datetime, date, uuid.UUID)):
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, (str, int)):
                return f"{path}.<key>"
            bad = _find_non_json_value(v, f"{path}.{k}")
            if bad:
                return bad
        return None
    if isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            bad = _find_non_json_value(v, f"{path}[{i}]")
            if bad:
                return bad
        return None
    return path


def _canonical_normalize(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _canonical_normalize(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, (list, tuple)):
        return [_canonical_normalize(v) for v in obj]
    return obj


def canonical_payload_json(payload: Dict[str, Any]) -> str:
    """Serialize payload to canonical JSON (sorted keys, no whitespace, Decimal/date/UUID as strings)."""
    normalized = _canonical_normalize(payload)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_payload_sha256(payload: Dict[str, Any]) -> str:
    """Compute SHA-256 hex digest of canonical payload JSON."""
    raw = canonical_payload_json(payload).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_fallback_idempotency_key(
    action_type: str,
    related_entity_id: Optional[uuid.UUID],
    payload_sha256: str,
) -> str:
    """Derive deterministic dedup key when an agent omits idempotency_key."""
    ent = str(related_entity_id) if related_entity_id else ""
    digest = hashlib.sha256(f"{action_type}:{ent}:{payload_sha256}".encode("utf-8")).hexdigest()
    return f"srv:{digest[:48]}"


def enforce_risk_floor(action_type: str, declared_risk: Optional[str]) -> str:
    """Raise risk_level if agent under-declares below the action_type floor."""
    risk = (declared_risk or PROPOSAL_RISK_MEDIUM).strip().lower()
    if risk not in PROPOSAL_RISK_LEVELS:
        risk = PROPOSAL_RISK_MEDIUM
    floor = PROPOSAL_RISK_FLOORS.get(action_type, PROPOSAL_RISK_MEDIUM)
    if PROPOSAL_RISK_ORDER[risk] < PROPOSAL_RISK_ORDER[floor]:
        return floor
    return risk


class ValidationIssue(BaseModel):
    code: str
    field: str
    message: str


class InvoiceReminderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: uuid.UUID
    to_email: str
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=5000)
    cc: Optional[List[str]] = Field(default=None, max_length=2)

    @field_validator("to_email", mode="before")
    @classmethod
    def check_to_email(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("to_email must be a string")
        return _validate_email(v, "to_email")

    @field_validator("subject", mode="before")
    @classmethod
    def check_subject(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("subject must be a string")
        if "\r" in v or "\n" in v:
            raise ValueError("subject must not contain CR or LF characters")
        cleaned = strip_control_chars(v).strip()
        if not cleaned:
            raise ValueError("subject must not be blank")
        return cleaned

    @field_validator("body", mode="before")
    @classmethod
    def check_body(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("body must be a string")
        cleaned = strip_body_control_chars(v).strip()
        if not cleaned:
            raise ValueError("body must not be blank")
        return cleaned

    @field_validator("cc", mode="before")
    @classmethod
    def check_cc(cls, v: Any) -> Optional[List[str]]:
        if v is None:
            return None
        if not isinstance(v, list):
            raise ValueError("cc must be a list of email strings")
        if len(v) > 2:
            raise ValueError("cc may contain at most 2 email addresses")
        return [_validate_email(str(item), "cc") for item in v]


class ExpenseReviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expense_id: Optional[uuid.UUID] = None
    category: Optional[str] = Field(None, min_length=1, max_length=100)
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    note: str = Field(..., min_length=1, max_length=1000)

    @field_validator("note", mode="before")
    @classmethod
    def check_note(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("note must be a string")
        cleaned = strip_body_control_chars(v).strip()
        if not cleaned:
            raise ValueError("note must not be blank")
        return cleaned

    @model_validator(mode="after")
    def check_target(self) -> "ExpenseReviewPayload":
        if self.expense_id is None:
            if not self.category or self.date_from is None or self.date_to is None:
                raise ValueError("Either expense_id OR (category, date_from, date_to) must be provided")
            if self.date_to < self.date_from:
                raise ValueError("date_to must be on or after date_from")
            if (self.date_to - self.date_from).days + 1 > MAX_EXPENSE_REVIEW_WINDOW_DAYS:
                raise ValueError(f"date window may be at most {MAX_EXPENSE_REVIEW_WINDOW_DAYS} days")
        return self


class CashFlowAlertPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_type: str = Field(..., min_length=1, max_length=64)
    threshold: Decimal = Field(..., allow_inf_nan=False, max_digits=18, decimal_places=2)
    projected_date: date
    message: str = Field(..., min_length=1, max_length=1000)

    @field_validator("projected_date")
    @classmethod
    def check_projected_date(cls, v: date) -> date:
        if not (date(2000, 1, 1) <= v <= date(2100, 12, 31)):
            raise ValueError("projected_date must be between 2000-01-01 and 2100-12-31")
        return v

    @field_validator("message", mode="before")
    @classmethod
    def check_message(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("message must be a string")
        cleaned = strip_body_control_chars(v).strip()
        if not cleaned:
            raise ValueError("message must not be blank")
        return cleaned


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(..., min_length=1, max_length=80)
    metric: str = Field(..., min_length=1, max_length=80)
    value: Any
    as_of: Optional[str] = Field(None, max_length=40)

    @field_validator("tool", "metric", mode="before")
    @classmethod
    def check_label(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("must be a string")
        return strip_control_chars(v).strip()

    @field_validator("value", mode="before")
    @classmethod
    def check_value(cls, v: Any) -> Any:
        """Evidence values are scalars: a number or a short string (no objects, lists, NaN)."""
        if v is None:
            return None
        if isinstance(v, bool):
            raise ValueError("value must be a number or a short string, not a boolean")
        if isinstance(v, int):
            return v
        if isinstance(v, (float, Decimal)):
            if not (math.isfinite(v) if isinstance(v, float) else v.is_finite()):
                raise ValueError("value must be a finite number")
            return str(v) if isinstance(v, Decimal) else v
        if isinstance(v, str):
            cleaned = strip_control_chars(v).strip()
            if len(cleaned) > MAX_EVIDENCE_TEXT_CHARS:
                raise ValueError(f"value may be at most {MAX_EVIDENCE_TEXT_CHARS} characters")
            return cleaned
        raise ValueError("value must be a number or a short string")


_PAYLOAD_MODELS = {
    PROPOSAL_ACTION_INVOICE_REMINDER: InvoiceReminderPayload,
    PROPOSAL_ACTION_EXPENSE_REVIEW: ExpenseReviewPayload,
    PROPOSAL_ACTION_CASH_FLOW_ALERT: CashFlowAlertPayload,
}


def validate_draft_structure(
    raw_draft: Any,
    agent_name: str,
) -> Tuple[Optional[Dict[str, Any]], List[ValidationIssue]]:
    """
    Validate raw agent draft structure, forbidden server fields, agent allowlist,
    action_type-specific payload, evidence list, and risk floor.
    """
    issues: List[ValidationIssue] = []

    if agent_name not in settings.ACTION_ALLOWED_AGENTS:
        issues.append(ValidationIssue(
            code=ERR_AGENT_NOT_ALLOWED,
            field="created_by_agent",
            message=f"Agent '{agent_name}' is not in ACTION_ALLOWED_AGENTS",
        ))
        return None, issues

    if not isinstance(raw_draft, dict):
        issues.append(ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="draft",
            message="Draft must be a JSON object",
        ))
        return None, issues

    # Reject any attempt by agent to set server-controlled fields
    forbidden_present = sorted(k for k in raw_draft.keys() if k in SERVER_CONTROLLED_FIELDS)
    if forbidden_present:
        for fk in forbidden_present:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field=fk,
                message=f"Server-controlled field '{fk}' must not be set by agent drafts",
            ))
        return None, issues

    action_type = str(raw_draft.get("action_type") or "").strip()
    if action_type not in PROPOSAL_ACTION_TYPES:
        issues.append(ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="action_type",
            message=f"action_type must be one of {PROPOSAL_ACTION_TYPES}",
        ))
        return None, issues

    title_raw = raw_draft.get("title")
    if not isinstance(title_raw, str) or not strip_control_chars(title_raw).strip():
        issues.append(ValidationIssue(code=ERR_PAYLOAD_INVALID, field="title", message="title is required"))
        return None, issues
    title = strip_control_chars(title_raw).strip()[:200]

    rationale_raw = raw_draft.get("rationale")
    if not isinstance(rationale_raw, str) or not strip_body_control_chars(rationale_raw).strip():
        issues.append(ValidationIssue(code=ERR_PAYLOAD_INVALID, field="rationale", message="rationale is required"))
        return None, issues
    rationale = strip_body_control_chars(rationale_raw).strip()[:4000]

    raw_payload = raw_draft.get("payload")
    if not isinstance(raw_payload, dict):
        issues.append(ValidationIssue(code=ERR_PAYLOAD_INVALID, field="payload", message="payload must be an object"))
        return None, issues

    bad_path = _find_non_json_value(raw_payload)
    if bad_path:
        issues.append(ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field=bad_path,
            message="payload values must be JSON-safe (no NaN/Infinity, sets, bytes or objects)",
        ))
        return None, issues

    validated_payload: Dict[str, Any]
    if action_type == PROPOSAL_ACTION_OTHER:
        if _json_depth(raw_payload) > 3:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="payload",
                message="payload for 'other' exceeds max nesting depth of 3",
            ))
            return None, issues
        serialized = canonical_payload_json(raw_payload)
        if len(serialized.encode("utf-8")) > 10 * 1024:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="payload",
                message="payload for 'other' exceeds 10 KB limit",
            ))
            return None, issues
        validated_payload = _canonical_normalize(raw_payload)
    else:
        model_cls = _PAYLOAD_MODELS[action_type]
        try:
            parsed_payload = model_cls.model_validate(raw_payload)
            validated_payload = _canonical_normalize(parsed_payload.model_dump(mode="json"))
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(x) for x in err.get("loc", ()))
                issues.append(ValidationIssue(
                    code=ERR_PAYLOAD_INVALID,
                    field=f"payload.{loc}" if loc else "payload",
                    message=err.get("msg", "Invalid payload"),
                ))
            return None, issues

    # Evidence list (max 20)
    raw_evidence = raw_draft.get("evidence") or []
    if not isinstance(raw_evidence, list) or len(raw_evidence) > 20:
        issues.append(ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="evidence",
            message="evidence must be a list of at most 20 items",
        ))
        return None, issues

    validated_evidence: List[Dict[str, Any]] = []
    for idx, ev in enumerate(raw_evidence):
        try:
            ev_obj = EvidenceItem.model_validate(ev)
            validated_evidence.append(ev_obj.model_dump(mode="json"))
        except ValidationError as exc:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field=f"evidence[{idx}]",
                message=exc.errors()[0].get("msg", "Invalid evidence item"),
            ))
            return None, issues

    # Related entity parsing
    rel_type = raw_draft.get("related_entity_type")
    rel_id_raw = raw_draft.get("related_entity_id")
    rel_id: Optional[uuid.UUID] = None
    if rel_id_raw is not None:
        try:
            rel_id = uuid.UUID(str(rel_id_raw))
        except (ValueError, TypeError):
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="related_entity_id",
                message="related_entity_id must be a valid UUID",
            ))
            return None, issues

    if action_type == PROPOSAL_ACTION_INVOICE_REMINDER:
        inv_uuid = uuid.UUID(validated_payload["invoice_id"])
        if rel_id is not None and rel_id != inv_uuid:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="related_entity_id",
                message="related_entity_id must match payload.invoice_id",
            ))
            return None, issues
        rel_id = inv_uuid
        rel_type = rel_type or "invoice"
    elif action_type == PROPOSAL_ACTION_EXPENSE_REVIEW and validated_payload.get("expense_id"):
        exp_uuid = uuid.UUID(validated_payload["expense_id"])
        if rel_id is not None and rel_id != exp_uuid:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="related_entity_id",
                message="related_entity_id must match payload.expense_id",
            ))
            return None, issues
        rel_id = exp_uuid
        rel_type = rel_type or "expense"

    idemp_raw = raw_draft.get("idempotency_key")
    idemp: Optional[str] = None
    if idemp_raw is not None:
        if not isinstance(idemp_raw, str) or not strip_control_chars(idemp_raw).strip():
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field="idempotency_key",
                message="idempotency_key must be a non-empty string",
            ))
            return None, issues
        idemp = strip_control_chars(idemp_raw).strip()[:160]

    declared_risk = raw_draft.get("risk_level")
    if declared_risk is not None and str(declared_risk).strip().lower() not in PROPOSAL_RISK_LEVELS:
        issues.append(ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="risk_level",
            message=f"risk_level must be one of {PROPOSAL_RISK_LEVELS}",
        ))
        return None, issues

    effective_risk = enforce_risk_floor(action_type, declared_risk)
    payload_sha256 = compute_payload_sha256(validated_payload)

    return {
        "action_type": action_type,
        "title": title,
        "rationale": rationale,
        "payload": validated_payload,
        "payload_sha256": payload_sha256,
        "evidence": validated_evidence,
        "risk_level": effective_risk,
        "related_entity_type": str(rel_type)[:50] if rel_type else None,
        "related_entity_id": rel_id,
        "idempotency_key": idemp,
    }, []
