"""
Pydantic v2 schemas for Email Outbox reads (Day 11).
"""

from datetime import datetime
from typing import Optional
import uuid
from pydantic import BaseModel, ConfigDict, field_validator


def mask_email(email: str) -> str:
    """Mask email local-part for list views (e.g. john@example.com -> j***@example.com)."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


class EmailOutboxListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    proposal_id: Optional[uuid.UUID] = None
    invoice_id: Optional[uuid.UUID] = None
    provider: str
    status: str
    to_email: str
    subject: str
    created_at: datetime
    sent_at: Optional[datetime] = None
    error_code: Optional[str] = None

    @field_validator("to_email", mode="before")
    @classmethod
    def mask_to_email(cls, v: str) -> str:
        return mask_email(str(v or ""))


class EmailOutboxRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    proposal_id: Optional[uuid.UUID] = None
    invoice_id: Optional[uuid.UUID] = None
    customer_id: Optional[uuid.UUID] = None
    provider: str
    status: str
    to_email: str
    subject: str
    body: str
    provider_message_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    attempts: int
    created_at: datetime
    sent_at: Optional[datetime] = None
    updated_at: datetime
