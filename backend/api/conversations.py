"""
User-private, tenant-scoped Conversation CRUD routes (Day 9).
"""

import uuid
from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from backend.api.deps import get_current_user, get_db
from backend.auth.schemas import TokenPayload
from backend.schemas.common import Page
from backend.schemas.conversation import (
    ConversationDetailResponse,
    ConversationListItem,
    ConversationRead,
    ConversationUpdateRequest,
)
from backend.services.conversation_service import (
    delete_conversation,
    get_conversation_detail,
    list_conversations,
    update_conversation,
)

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.get(
    "",
    response_model=Page[ConversationListItem],
    summary="List caller's own conversations (newest first)",
)
def list_conversations_endpoint(
    is_archived: bool = Query(False, description="Filter archived vs active conversations"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[ConversationListItem]:
    return list_conversations(
        db=db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        is_archived=is_archived,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Get conversation metadata and ordered messages (paginated by seq ascending)",
)
def get_conversation_detail_endpoint(
    conversation_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    return get_conversation_detail(
        db=db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        conversation_id=conversation_id,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/{conversation_id}",
    response_model=ConversationRead,
    summary="Rename or archive/unarchive caller's own conversation",
)
def update_conversation_endpoint(
    conversation_id: uuid.UUID,
    body: ConversationUpdateRequest,
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationRead:
    return update_conversation(
        db=db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        conversation_id=conversation_id,
        payload=body,
    )


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Permanently delete caller's own conversation and its messages",
)
def delete_conversation_endpoint(
    conversation_id: uuid.UUID,
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    delete_conversation(
        db=db,
        business_id=uuid.UUID(str(current_user.business_id)),
        user_id=uuid.UUID(str(current_user.sub)),
        conversation_id=conversation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
