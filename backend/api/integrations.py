"""
Integrations API endpoints (Day 11: Mock Bank Sync & Status).
"""

from typing import List
import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from backend.api.deps import get_current_user, get_db, require_role
from backend.auth.schemas import TokenPayload
from backend.models.constants import USER_ROLE_ADMIN, USER_ROLE_OWNER
from backend.schemas.integrations import IntegrationStatusRead, SyncRequest, SyncResult
from backend.services.bank_sync_service import get_integration_statuses, sync_mock_bank

router = APIRouter(prefix="/integrations", tags=["Integrations"])
hidden_router = APIRouter(prefix="/integrations", include_in_schema=False)


@router.post(
    "/mock-bank/sync",
    response_model=SyncResult,
    status_code=status.HTTP_200_OK,
    summary="Synchronize deterministic mock bank feed into canonical transactions (owner/admin only)",
)
def sync_mock_bank_endpoint(
    request: Request,
    body: SyncRequest = SyncRequest(),
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> SyncResult:
    req_id = getattr(request.state, "request_id", None)
    return sync_mock_bank(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        role=current_user.role,
        request_data=body,
        request_id=req_id,
    )


@hidden_router.post("/mock-bank/sync", response_model=SyncResult, status_code=status.HTTP_200_OK)
def sync_mock_bank_hidden_alias(
    request: Request,
    body: SyncRequest = SyncRequest(),
    current_user: TokenPayload = Depends(require_role(USER_ROLE_OWNER, USER_ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> SyncResult:
    return sync_mock_bank_endpoint(request=request, body=body, current_user=current_user, db=db)


@router.get(
    "/status",
    response_model=List[IntegrationStatusRead],
    status_code=status.HTTP_200_OK,
    summary="List integration connection statuses for the authenticated business",
)
def get_integrations_status_endpoint(
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[IntegrationStatusRead]:
    return get_integration_statuses(
        db,
        business_id=uuid.UUID(str(current_user.business_id)),
    )
