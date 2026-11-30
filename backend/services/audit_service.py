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
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    proposal_id: Optional[uuid.UUID] = None,
    request_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    commit: bool = True,
) -> AuditEvent:
    """
    Insert a single immutable audit_events row for the verified business tenant.
    When commit=False, flushes into the caller's active transaction so proposal state
    changes and audit writes commit or roll back atomically.
    """
    evt = AuditEvent(
        business_id=business_id,
        actor_type=actor_type,
        actor_id=actor_id,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        proposal_id=proposal_id,
        request_id=request_id,
        metadata_json=metadata or {},
    )
    db.add(evt)
    if commit:
        db.commit()
        db.refresh(evt)
    else:
        db.flush()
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


def list_audit_events(
    db: Session,
    *,
    business_id: uuid.UUID,
    event_types: Optional[list[str]] = None,
    actor_type: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    proposal_id: Optional[uuid.UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    limit: int = 50,
    offset: int = 0,
):
    """Query tenant-scoped audit events with pagination."""
    from backend.schemas.audit_event import AuditEventRead
    from backend.schemas.common import Page

    stmt = scoped(AuditEvent, business_id)
    if event_types:
        stmt = stmt.where(AuditEvent.event_type.in_(event_types))
    if actor_type:
        stmt = stmt.where(AuditEvent.actor_type == actor_type)
    if entity_type:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    if proposal_id is not None:
        stmt = stmt.where(AuditEvent.proposal_id == proposal_id)
    if date_from is not None:
        stmt = stmt.where(AuditEvent.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(AuditEvent.created_at <= date_to)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    items = [AuditEventRead.model_validate(r) for r in rows]
    return Page[AuditEventRead](
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )
