"""
Audit Event Log API endpoint (Day 10 - owner/admin only).
"""

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from backend.api.deps import get_db, require_role
from backend.auth.schemas import TokenPayload
from backend.models.constants import USER_ROLE_ADMIN, USER_ROLE_OWNER
from backend.schemas.audit_event import AuditEventRead
from backend.schemas.common import Page
from backend.services.audit_service import list_audit_events

router = APIRouter(prefix="/audit-events", tags=["Audit Log"])


@router.get(
    "",
    response_model=Page[AuditEventRead],
    status_code=status.HTTP_200_OK,
    summary="List metadata-only audit events for the authenticated business (owner/admin only)",
)
def list_audit_events_endpoint(
    event_type: Optional[List[str]] = Query(None),
    actor_type: Optional[str] = Query(None),
    entity_type: Optional[str] = Query(None),
    entity_id: Optional[str] = Query(None),
    proposal_id: Optional[uuid.UUID] = Query(None),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> Page[AuditEventRead]:
    return list_audit_events(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        event_types=event_type,
        actor_type=actor_type,
        entity_type=entity_type,
        entity_id=entity_id,
        proposal_id=proposal_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
