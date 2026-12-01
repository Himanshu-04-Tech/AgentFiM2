"""
Pydantic v2 schemas for persisted conversations and messages (Day 9).
Structured outputs keep the exact 7-field names from graph/workflow/chat.py.
"""

from datetime import datetime
from typing import Any, List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.chat import ChatResponse, strip_control_chars


class ConversationListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    message_count: int
    is_archived: bool
    last_message_at: Optional[datetime] = None
    created_at: datetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    role: str
    content: str
    structured: Optional[ChatResponse] = None
    outcome: str
    created_at: datetime


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    status: str
    message_count: int
    is_archived: bool
    last_message_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(BaseModel):
    conversation: ConversationRead
    messages: List[MessageRead]
    total_messages: int
    limit: int
    offset: int


class ConversationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(None, min_length=1, max_length=80)
    is_archived: Optional[bool] = None

    @field_validator("title", mode="before")
    @classmethod
    def sanitize_title(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("title must be a string")
        cleaned = " ".join(strip_control_chars(v).split()).strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned
