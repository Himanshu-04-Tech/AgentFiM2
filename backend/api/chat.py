"""
Chat Orchestration API routes: POST /api/chat and GET /api/chat/status.
"""

import uuid
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from backend.api.deps import get_current_user, get_db
from backend.auth.schemas import TokenPayload
from backend.schemas.chat import ChatRequest, ChatResponse, ChatStatusResponse
from backend.services.chat_service import execute_chat_query, get_chat_status

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post(
    "",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Send a natural-language finance question to the multi-agent assistant",
)
def chat_endpoint(
    body: ChatRequest,
    request: Request,
    response: Response,
    current_user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """
    Authenticated multi-agent chat entrypoint.
    Tenant identity (business_id) is extracted exclusively from the verified JWT.
    Always returns the canonical 7-field response shape (with safe fallback on internal errors).
    Exposes X-Conversation-Id in response headers.
    """
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    proposal_ids: list[str] = []
    chat_resp, conv_id = execute_chat_query(
        request_data=body,
        current_user=current_user,
        request_id=request_id,
        db=db,
        out_proposal_ids=proposal_ids,
    )
    if conv_id is not None:
        response.headers["X-Conversation-Id"] = str(conv_id)
    if proposal_ids:
        response.headers["X-Proposal-Ids"] = ",".join(proposal_ids)
    return chat_resp


@router.get(
    "/status",
    response_model=ChatStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Check chat graph availability, LLM key configuration, and quota limits",
)
def chat_status_endpoint(
    current_user: TokenPayload = Depends(get_current_user),
) -> ChatStatusResponse:
    """
    Returns chat subsystem readiness and configured rate/quota limits without exposing any secrets.
    """
    return get_chat_status()
