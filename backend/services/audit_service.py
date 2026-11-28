"""
Audit event persistence & query service (metadata-only, tenant-scoped).
Never stores PII, raw message text, or LLM responses.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models.audit_event import AuditEvent
from backend.services.query_filters import scoped


def record_event(
    db: Session,
    *,
    business_id: uuid.UUID,
    event_type: str,
    actor_type: str = "user",
    actor_id: Optional[uuid.UUID] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> AuditEvent:
    """
    Insert a single immutable audit_events row for the verified business tenant.
    """
    evt = AuditEvent(
        business_id=business_id,
        actor_type=actor_type,
        actor_id=actor_id,
        event_type=event_type,
        metadata_json=metadata or {},
    )
    db.add(evt)
    db.commit()
    db.refresh(evt)
    return evt


def count_recent_events(
    db: Session,
    *,
    business_id: uuid.UUID,
    event_type: str,
    hours: int = 24,
) -> int:
    """
    Count audit events for a business within the trailing `hours` window.
    Uses composite index (business_id, event_type, created_at).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    stmt = (
        select(func.count(AuditEvent.id))
        .select_from(AuditEvent)
        .where(
            AuditEvent.business_id == business_id,
            AuditEvent.event_type == event_type,
            AuditEvent.created_at >= cutoff,
        )
    )
    return int(db.scalar(stmt) or 0)
