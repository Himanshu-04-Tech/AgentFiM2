"""
Pydantic v2 schemas for Audit Event Log reads (Day 10).
"""

from datetime import datetime
from typing import Any, Dict, Optional
import uuid
from pydantic import BaseModel, ConfigDict


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    actor_type: str
    actor_id: Optional[uuid.UUID] = None
    event_type: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    proposal_id: Optional[uuid.UUID] = None
    request_id: Optional[str] = None
    metadata_json: Optional[Dict[str, Any]] = None
    created_at: datetime
