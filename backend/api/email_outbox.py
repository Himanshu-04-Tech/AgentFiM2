"""
Email Outbox API endpoints (Day 11 - owner/admin only).
"""

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from backend.api.deps import get_db, require_role
from backend.auth.schemas import TokenPayload
from backend.models.constants import USER_ROLE_ADMIN, USER_ROLE_OWNER
from backend.schemas.common import Page
from backend.schemas.email_outbox import EmailOutboxListItem, EmailOutboxRead
from backend.services.email_outbox_service import get_email_outbox_detail, list_email_outbox

router = APIRouter(prefix="/email-outbox", tags=["Email Outbox"])


@router.get(
    "",
    response_model=Page[EmailOutboxListItem],
    status_code=status.HTTP_200_OK,
    summary="List email outbox records with masked recipients (owner/admin only)",
)
def list_email_outbox_endpoint(
    status_filter: Optional[List[str]] = Query(None, alias="status"),
    invoice_id: Optional[uuid.UUID] = Query(None),
    proposal_id: Optional[uuid.UUID] = Query(None),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> Page[EmailOutboxListItem]:
    return list_email_outbox(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        statuses=status_filter,
        invoice_id=invoice_id,
        proposal_id=proposal_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{outbox_id}",
    response_model=EmailOutboxRead,
    status_code=status.HTTP_200_OK,
    summary="Get full email outbox message details (owner/admin only)",
)
def get_email_outbox_detail_endpoint(
    outbox_id: uuid.UUID,
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> EmailOutboxRead:
    return get_email_outbox_detail(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        outbox_id=outbox_id,
    )
