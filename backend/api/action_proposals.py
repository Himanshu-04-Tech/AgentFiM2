"""
Action Proposals API endpoints (Day 10 - Human-in-the-Loop Approval Queue).
"""

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from backend.api.deps import get_current_user, get_db, require_role
from backend.auth.schemas import TokenPayload
from backend.models.constants import (
    PROPOSAL_ACTION_TYPES,
    PROPOSAL_RISK_LEVELS,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_CANCELLED,
    PROPOSAL_STATUS_REJECTED,
    PROPOSAL_STATUSES,
    USER_ROLE_ADMIN,
    USER_ROLE_OWNER,
)
from backend.schemas.action_proposal import (
    ActionProposalDetail,
    ActionProposalListItem,
    ActionProposalRead,
    ProposalDecisionRequest,
    ProposalSummaryRead,
)
from backend.schemas.common import Page
from backend.services.proposal_service import (
    decide_proposal,
    execute_proposal,
    get_proposal_detail,
    get_proposal_summary,
    list_proposals,
)

router = APIRouter(prefix="/action-proposals", tags=["Action Proposals"])


@router.get(
    "",
    response_model=Page[ActionProposalListItem],
    status_code=status.HTTP_200_OK,
    summary="List action proposals for the authenticated business",
)
def list_action_proposals_endpoint(
    status_filter: Optional[List[str]] = Query(None, alias="status"),
    action_type: Optional[List[str]] = Query(None),
    risk_level: Optional[List[str]] = Query(None),
    related_entity_type: Optional[str] = Query(None),
    related_entity_id: Optional[uuid.UUID] = Query(None),
    created_from: Optional[datetime] = Query(None),
    created_to: Optional[datetime] = Query(None),
    requested_by_me: bool = Query(False),
    sort_by: str = Query("created_at", pattern="^(created_at|risk_level|expires_at)$"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[ActionProposalListItem]:
    if status_filter:
        invalid = [s for s in status_filter if s not in PROPOSAL_STATUSES]
        if invalid:
            status_filter = [s for s in status_filter if s in PROPOSAL_STATUSES]
    if action_type:
        action_type = [a for a in action_type if a in PROPOSAL_ACTION_TYPES]
    if risk_level:
        risk_level = [r for r in risk_level if r in PROPOSAL_RISK_LEVELS]

    return list_proposals(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        statuses=status_filter,
        action_types=action_type,
        risk_levels=risk_level,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        created_from=created_from,
        created_to=created_to,
        requested_by_me=requested_by_me,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/summary",
    response_model=ProposalSummaryRead,
    status_code=status.HTTP_200_OK,
    summary="Get action proposal counts by status and pending risk breakdown",
)
def get_action_proposal_summary_endpoint(
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProposalSummaryRead:
    return get_proposal_summary(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
    )


@router.get(
    "/{proposal_id}",
    response_model=ActionProposalDetail,
    status_code=status.HTTP_200_OK,
    summary="Get full details, verification, and audit timeline of an action proposal",
)
def get_action_proposal_detail_endpoint(
    proposal_id: uuid.UUID,
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ActionProposalDetail:
    return get_proposal_detail(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        proposal_id=proposal_id,
    )


@router.post(
    "/{proposal_id}/approve",
    response_model=ActionProposalRead,
    status_code=status.HTTP_200_OK,
    summary="Approve a pending action proposal (owner/admin only)",
)
def approve_action_proposal_endpoint(
    proposal_id: uuid.UUID,
    request: Request,
    body: Optional[ProposalDecisionRequest] = None,
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> ActionProposalRead:
    req_id = getattr(request.state, "request_id", None)
    updated = decide_proposal(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        role=current_user.role,
        proposal_id=proposal_id,
        target_status=PROPOSAL_STATUS_APPROVED,
        note=body.note if body else None,
        request_id=req_id,
    )
    return ActionProposalRead.model_validate(updated)


@router.post(
    "/{proposal_id}/reject",
    response_model=ActionProposalRead,
    status_code=status.HTTP_200_OK,
    summary="Reject a pending action proposal (owner/admin only)",
)
def reject_action_proposal_endpoint(
    proposal_id: uuid.UUID,
    request: Request,
    body: Optional[ProposalDecisionRequest] = None,
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> ActionProposalRead:
    req_id = getattr(request.state, "request_id", None)
    updated = decide_proposal(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        role=current_user.role,
        proposal_id=proposal_id,
        target_status=PROPOSAL_STATUS_REJECTED,
        note=body.note if body else None,
        request_id=req_id,
    )
    return ActionProposalRead.model_validate(updated)


@router.post(
    "/{proposal_id}/cancel",
    response_model=ActionProposalRead,
    status_code=status.HTTP_200_OK,
    summary="Cancel a pending action proposal (owner/admin or requesting user)",
)
def cancel_action_proposal_endpoint(
    proposal_id: uuid.UUID,
    request: Request,
    body: Optional[ProposalDecisionRequest] = None,
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ActionProposalRead:
    req_id = getattr(request.state, "request_id", None)
    updated = decide_proposal(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        role=current_user.role,
        proposal_id=proposal_id,
        target_status=PROPOSAL_STATUS_CANCELLED,
        note=body.note if body else None,
        request_id=req_id,
    )
    return ActionProposalRead.model_validate(updated)


@router.post(
    "/{proposal_id}/execute",
    response_model=ActionProposalRead,
    status_code=status.HTTP_200_OK,
    summary="Execute an approved action proposal (owner/admin only; dry-run by default)",
)
def execute_action_proposal_endpoint(
    proposal_id: uuid.UUID,
    request: Request,
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> ActionProposalRead:
    req_id = getattr(request.state, "request_id", None)
    updated = execute_proposal(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        role=current_user.role,
        proposal_id=proposal_id,
        request_id=req_id,
    )
    return ActionProposalRead.model_validate(updated)
