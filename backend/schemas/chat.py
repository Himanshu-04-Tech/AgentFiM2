"""
Pydantic v2 request and response schemas for POST /api/chat and GET /api/chat/status.
Strictly enforces the 7-field output contract defined in graph/workflow/chat.py.
"""

import re
from typing import Any, List, Literal, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, field_validator

# Control characters except \n, \r, \t (always strip NUL \x00 and C0/C1 controls)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_control_chars(value: str) -> str:
    """Remove NUL and unsafe ASCII control characters while preserving newlines and tabs."""
    return _CONTROL_CHAR_RE.sub("", value)


class ChatHistoryItem(BaseModel):
    """Single validated conversation turn from client-supplied history."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content", mode="before")
    @classmethod
    def sanitize_content(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("content must be a string")
        cleaned = strip_control_chars(v).strip()
        if not cleaned:
            raise ValueError("content must not be blank")
        if len(cleaned) > 4000:
            raise ValueError("content must be at most 4000 characters")
        return cleaned


class ChatRequest(BaseModel):
    """
    Request payload for POST /api/chat.
    extra="forbid" ensures client-supplied business_id or unknown keys return 422.
    """

    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[uuid.UUID] = None
    conversation_history: List[ChatHistoryItem] = Field(default_factory=list, max_length=20)

    @field_validator("message", mode="before")
    @classmethod
    def sanitize_message(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("message must be a string")
        cleaned = strip_control_chars(v).strip()
        if not cleaned:
            raise ValueError("message must not be blank")
        if len(cleaned) > 4000:
            raise ValueError("message must be at most 4000 characters")
        return cleaned


class ChatResponse(BaseModel):
    """
    Canonical 7-field chat response matching graph/workflow/chat.py:
    summary, evidence, caveats, recommendations, missing_parts, report_type, currency.
    """

    summary: str
    evidence: List[Any] = Field(default_factory=list)
    caveats: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    missing_parts: List[str] = Field(default_factory=list)
    report_type: str = "daily"
    currency: str = "INR"


class ChatLimitsInfo(BaseModel):
    per_minute: int
    daily_per_business: int
    timeout_seconds: int


class ChatStatusResponse(BaseModel):
    graph_available: bool
    llm_configured: bool
    limits: ChatLimitsInfo
