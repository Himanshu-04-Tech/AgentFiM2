"""
Pydantic v2 schemas for Action Proposals, Decisions, Verification, and Execution (Day 10).
"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.chat import strip_control_chars


class VerificationCheckRead(BaseModel):
    name: str
    passed: bool
    detail: str


class VerificationRead(BaseModel):
    status: Literal["verified", "unverified"]
    checks: List[VerificationCheckRead] = Field(default_factory=list)


class ExecutionResultRead(BaseModel):
    mode: Literal["dry_run", "live", "email_recorded_not_sent", "email_sent_smtp"]
    would_do: Optional[str] = None
    executed: bool = False
    outbox_id: Optional[str] = None
    status: Optional[str] = None
    provider_message_id: Optional[str] = None
    sent_at: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Optional[str] = Field(None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def clean_note(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("note must be a string")
        cleaned = strip_control_chars(v).strip()
        return cleaned if cleaned else None


class AuditTimelineItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: Optional[uuid.UUID] = None
    event_type: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    request_id: Optional[str] = None
    metadata_json: Optional[Dict[str, Any]] = None
    created_at: datetime


class ActionProposalListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    action_type: str
    risk_level: str
    status: str
    rationale: str
    created_by_agent: str
    requires_approval: bool
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[uuid.UUID] = None
    requested_by: Optional[uuid.UUID] = None
    created_at: datetime
    expires_at: datetime
    decided_at: Optional[datetime] = None


class ActionProposalRead(ActionProposalListItem):
    business_id: uuid.UUID
    conversation_id: Optional[str] = None
    payload: Dict[str, Any]
    payload_sha256: str
    evidence: Optional[List[Dict[str, Any]]] = None
    verification: Optional[VerificationRead] = None
    idempotency_key: Optional[str] = None
    decided_by: Optional[uuid.UUID] = None
    decision_note: Optional[str] = None
    executed_at: Optional[datetime] = None
    execution_result: Optional[ExecutionResultRead] = None
    error_message: Optional[str] = None
    updated_at: datetime


class ActionProposalDetail(ActionProposalRead):
    timeline: List[AuditTimelineItem] = Field(default_factory=list)


class ProposalSummaryRead(BaseModel):
    total: int
    by_status: Dict[str, int]
    pending_by_risk: Dict[str, int]
