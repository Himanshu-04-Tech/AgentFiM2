"""
Action Proposal State Machine, Queries, and Atomic Audit Logging (Day 10).

Every transition runs in ONE DB transaction:
1) SELECT ... FOR UPDATE scoped by business_id
2) Lazy expiry check (pending past expires_at -> 'expired' + 409 PROPOSAL_EXPIRED)
3) Validate against PROPOSAL_ALLOWED_TRANSITIONS
4) Update row + record_event(..., commit=False)
5) Commit atomically (or rollback on any failure)
"""

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
import uuid

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from backend.models.action_proposal import ActionProposal
from backend.models.audit_event import AuditEvent
from backend.models.constants import (
    PROPOSAL_ALLOWED_TRANSITIONS,
    PROPOSAL_RISK_LEVELS,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_CANCELLED,
    PROPOSAL_STATUS_EXECUTED,
    PROPOSAL_STATUS_EXPIRED,
    PROPOSAL_STATUS_FAILED,
    PROPOSAL_STATUS_PENDING,
    PROPOSAL_STATUS_REJECTED,
    PROPOSAL_STATUSES,
    USER_ROLE_ADMIN,
    USER_ROLE_OWNER,
)
from backend.schemas.action_proposal import (
    ActionProposalDetail,
    ActionProposalListItem,
    AuditTimelineItem,
    ProposalSummaryRead,
)
from backend.schemas.common import Page
from backend.services.action_executors import (
    ExecutionContext,
    ProposalExecutionSnapshot,
    execute_proposal_action,
)
from backend.services.audit_service import record_event
from backend.services.proposal_intake_service import build_proposal_audit_metadata
from backend.services.proposal_validation import compute_payload_sha256
from backend.services.proposal_verifier import verify_proposal_entity
from backend.services.query_filters import scoped


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "code": "PROPOSAL_NOT_FOUND",
            "message": "Action proposal not found.",
        },
    )


def _forbidden(msg: str = "Insufficient permissions for this proposal action.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "FORBIDDEN", "message": msg},
    )


def _conflict(code: str, msg: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": code, "message": msg},
    )


def apply_lazy_expiry_if_needed(
    db: Session,
    proposal: ActionProposal,
    *,
    now: datetime,
    request_id: Optional[str] = None,
) -> bool:
    """
    If proposal is pending and past expires_at, mark it 'expired' and write
    'proposal.expired' audit event in the current transaction. Returns True if expired.
    """
    if proposal.status != PROPOSAL_STATUS_PENDING:
        return False
    exp = proposal.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp > now:
        return False

    proposal.status = PROPOSAL_STATUS_EXPIRED
    record_event(
        db,
        business_id=proposal.business_id,
        event_type="proposal.expired",
        actor_type="system",
        actor_id=None,
        entity_type=proposal.related_entity_type,
        entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
        proposal_id=proposal.id,
        request_id=request_id,
        metadata=build_proposal_audit_metadata(
            action_type=proposal.action_type,
            risk_level=proposal.risk_level,
            from_status=PROPOSAL_STATUS_PENDING,
            to_status=PROPOSAL_STATUS_EXPIRED,
            has_note=False,
        ),
        commit=False,
    )
    return True


def _lock_proposal(
    db: Session,
    *,
    business_id: uuid.UUID,
    proposal_id: uuid.UUID,
) -> ActionProposal:
    row = db.scalars(
        scoped(ActionProposal, business_id)
        .where(ActionProposal.id == proposal_id)
        .with_for_update()
    ).first()
    if row is None:
        raise _not_found()
    return row


def _check_transition(current_status: str, target_status: str) -> None:
    allowed = PROPOSAL_ALLOWED_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise _conflict(
            "INVALID_TRANSITION",
            f"Cannot transition proposal from '{current_status}' to '{target_status}'.",
        )


def decide_proposal(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    proposal_id: uuid.UUID,
    target_status: str,
    note: Optional[str] = None,
    request_id: Optional[str] = None,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> ActionProposal:
    """
    Transition a pending proposal to 'approved', 'rejected', or 'cancelled' atomically.
    """
    if target_status in (PROPOSAL_STATUS_APPROVED, PROPOSAL_STATUS_REJECTED):
        if role not in (USER_ROLE_OWNER, USER_ROLE_ADMIN):
            raise _forbidden("Only owner or admin can approve or reject proposals.")

    now = clock()
    try:
        proposal = _lock_proposal(db, business_id=business_id, proposal_id=proposal_id)

        if target_status == PROPOSAL_STATUS_CANCELLED:
            is_priv = role in (USER_ROLE_OWNER, USER_ROLE_ADMIN)
            is_requester = proposal.requested_by is not None and proposal.requested_by == user_id
            if not (is_priv or is_requester):
                raise _forbidden("Only owner, admin, or the requesting user can cancel a proposal.")

        if apply_lazy_expiry_if_needed(db, proposal, now=now, request_id=request_id):
            db.commit()
            raise _conflict("PROPOSAL_EXPIRED", "Proposal has expired and can no longer be decided.")

        from_status = proposal.status
        _check_transition(from_status, target_status)

        proposal.status = target_status
        proposal.decided_by = user_id
        proposal.decided_at = now
        if note is not None:
            proposal.decision_note = note

        event_type = f"proposal.{target_status}"
        record_event(
            db,
            business_id=business_id,
            event_type=event_type,
            actor_type="user",
            actor_id=user_id,
            entity_type=proposal.related_entity_type,
            entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
            proposal_id=proposal.id,
            request_id=request_id,
            metadata=build_proposal_audit_metadata(
                action_type=proposal.action_type,
                risk_level=proposal.risk_level,
                from_status=from_status,
                to_status=target_status,
                has_note=bool(note),
            ),
            commit=False,
        )
        db.commit()
        db.refresh(proposal)
        return proposal
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise


def execute_proposal(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    proposal_id: uuid.UUID,
    request_id: Optional[str] = None,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> ActionProposal:
    """
    Execute an approved proposal via the ActionExecutor registry.
    - Repeated execute on 'executed' returns the stored result (200) without re-running.
    - Refuses on payload tampering (409 PAYLOAD_TAMPERED).
    - Re-checks entity actionability at execution time (marks 'failed' if no longer actionable).
    """
    if role not in (USER_ROLE_OWNER, USER_ROLE_ADMIN):
        raise _forbidden("Only owner or admin can execute proposals.")

    now = clock()
    try:
        proposal = _lock_proposal(db, business_id=business_id, proposal_id=proposal_id)

        if proposal.status == PROPOSAL_STATUS_EXECUTED:
            return proposal

        if apply_lazy_expiry_if_needed(db, proposal, now=now, request_id=request_id):
            db.commit()
            raise _conflict("PROPOSAL_EXPIRED", "Proposal has expired and cannot be executed.")

        _check_transition(proposal.status, PROPOSAL_STATUS_EXECUTED)

        # 1. Payload integrity check
        current_sha = compute_payload_sha256(proposal.payload)
        if current_sha != proposal.payload_sha256:
            record_event(
                db,
                business_id=business_id,
                event_type="proposal.execution_blocked",
                actor_type="system",
                actor_id=user_id,
                entity_type=proposal.related_entity_type,
                entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
                proposal_id=proposal.id,
                request_id=request_id,
                metadata=build_proposal_audit_metadata(
                    action_type=proposal.action_type,
                    risk_level=proposal.risk_level,
                    from_status=proposal.status,
                    to_status=proposal.status,
                    error_code="PAYLOAD_TAMPERED",
                ),
                commit=False,
            )
            db.commit()
            raise _conflict("PAYLOAD_TAMPERED", "Proposal payload failed SHA-256 integrity verification.")

        # 2. Re-verify entity actionability at execution time
        entity_issues = verify_proposal_entity(
            db,
            business_id=business_id,
            action_type=proposal.action_type,
            payload=proposal.payload,
            related_entity_type=proposal.related_entity_type,
            related_entity_id=proposal.related_entity_id,
        )
        if entity_issues:
            proposal.status = PROPOSAL_STATUS_FAILED
            proposal.error_message = "ENTITY_NO_LONGER_ACTIONABLE"
            record_event(
                db,
                business_id=business_id,
                event_type="proposal.failed",
                actor_type="system",
                actor_id=user_id,
                entity_type=proposal.related_entity_type,
                entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
                proposal_id=proposal.id,
                request_id=request_id,
                metadata=build_proposal_audit_metadata(
                    action_type=proposal.action_type,
                    risk_level=proposal.risk_level,
                    from_status=PROPOSAL_STATUS_APPROVED,
                    to_status=PROPOSAL_STATUS_FAILED,
                    error_code="ENTITY_NO_LONGER_ACTIONABLE",
                ),
                commit=False,
            )
            db.commit()
            db.refresh(proposal)
            return proposal

        # 3. Dispatch to executor (no DB session or token passed!)
        snapshot = ProposalExecutionSnapshot(
            id=proposal.id,
            action_type=proposal.action_type,
            title=proposal.title,
            payload=dict(proposal.payload),
            related_entity_type=proposal.related_entity_type,
            related_entity_id=proposal.related_entity_id,
        )
        ctx = ExecutionContext(
            business_id=business_id,
            user_id=user_id,
            role=role,
            request_id=request_id,
        )
        try:
            exec_result = execute_proposal_action(ctx, snapshot)
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            proposal.status = PROPOSAL_STATUS_FAILED
            proposal.error_message = f"EXECUTION_FAILED:{type(exc).__name__}"
            record_event(
                db,
                business_id=business_id,
                event_type="proposal.failed",
                actor_type="system",
                actor_id=user_id,
                entity_type=proposal.related_entity_type,
                entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
                proposal_id=proposal.id,
                request_id=request_id,
                metadata=build_proposal_audit_metadata(
                    action_type=proposal.action_type,
                    risk_level=proposal.risk_level,
                    from_status=PROPOSAL_STATUS_APPROVED,
                    to_status=PROPOSAL_STATUS_FAILED,
                    error_code=type(exc).__name__,
                ),
                commit=False,
            )
            db.commit()
            db.refresh(proposal)
            return proposal

        proposal.status = PROPOSAL_STATUS_EXECUTED
        proposal.executed_at = now
        proposal.execution_result = exec_result.model_dump(mode="json")
        record_event(
            db,
            business_id=business_id,
            event_type="proposal.executed",
            actor_type="user",
            actor_id=user_id,
            entity_type=proposal.related_entity_type,
            entity_id=str(proposal.related_entity_id) if proposal.related_entity_id else None,
            proposal_id=proposal.id,
            request_id=request_id,
            metadata=build_proposal_audit_metadata(
                action_type=proposal.action_type,
                risk_level=proposal.risk_level,
                from_status=PROPOSAL_STATUS_APPROVED,
                to_status=PROPOSAL_STATUS_EXECUTED,
                executor_mode=exec_result.mode,
            ),
            commit=False,
        )
        db.commit()
        db.refresh(proposal)
        return proposal
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise


def list_proposals(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    statuses: Optional[List[str]] = None,
    action_types: Optional[List[str]] = None,
    risk_levels: Optional[List[str]] = None,
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[uuid.UUID] = None,
    created_from: Optional[datetime] = None,
    created_to: Optional[datetime] = None,
    requested_by_me: bool = False,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> Page[ActionProposalListItem]:
    stmt = scoped(ActionProposal, business_id)

    if statuses:
        stmt = stmt.where(ActionProposal.status.in_(statuses))
    if action_types:
        stmt = stmt.where(ActionProposal.action_type.in_(action_types))
    if risk_levels:
        stmt = stmt.where(ActionProposal.risk_level.in_(risk_levels))
    if related_entity_type:
        stmt = stmt.where(ActionProposal.related_entity_type == related_entity_type)
    if related_entity_id is not None:
        stmt = stmt.where(ActionProposal.related_entity_id == related_entity_id)
    if created_from is not None:
        stmt = stmt.where(ActionProposal.created_at >= created_from)
    if created_to is not None:
        stmt = stmt.where(ActionProposal.created_at <= created_to)
    if requested_by_me:
        stmt = stmt.where(ActionProposal.requested_by == user_id)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)

    if sort_by == "risk_level":
        order_expr = case(
            (ActionProposal.risk_level == "high", 3),
            (ActionProposal.risk_level == "medium", 2),
            else_=1,
        )
    elif sort_by == "expires_at":
        order_expr = ActionProposal.expires_at
    else:
        order_expr = ActionProposal.created_at

    if sort_dir.lower() == "asc":
        stmt = stmt.order_by(order_expr.asc(), ActionProposal.id.asc())
    else:
        stmt = stmt.order_by(order_expr.desc(), ActionProposal.id.desc())

    rows = list(db.scalars(stmt.limit(limit).offset(offset)).all())
    items = [ActionProposalListItem.model_validate(r) for r in rows]
    return Page[ActionProposalListItem](
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


def get_proposal_detail(
    db: Session,
    *,
    business_id: uuid.UUID,
    proposal_id: uuid.UUID,
) -> ActionProposalDetail:
    row = db.scalars(
        scoped(ActionProposal, business_id).where(ActionProposal.id == proposal_id)
    ).first()
    if row is None:
        raise _not_found()

    # Lazy expiry on read
    now = datetime.now(timezone.utc)
    if apply_lazy_expiry_if_needed(db, row, now=now):
        db.commit()
        db.refresh(row)

    events = list(
        db.scalars(
            scoped(AuditEvent, business_id)
            .where(AuditEvent.proposal_id == proposal_id)
            .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
            .limit(50)
        ).all()
    )
    base_data = ActionProposalDetail.model_validate(row).model_dump()
    base_data["timeline"] = [AuditTimelineItem.model_validate(e) for e in events]
    return ActionProposalDetail(**base_data)


def get_proposal_summary(
    db: Session,
    *,
    business_id: uuid.UUID,
) -> ProposalSummaryRead:
    """Compute counts by status and pending_by_risk in one SQL query."""
    rows = db.execute(
        select(
            ActionProposal.status,
            ActionProposal.risk_level,
            func.count(ActionProposal.id),
        )
        .where(ActionProposal.business_id == business_id)
        .group_by(ActionProposal.status, ActionProposal.risk_level)
    ).all()

    by_status = {s: 0 for s in PROPOSAL_STATUSES}
    pending_by_risk = {r: 0 for r in PROPOSAL_RISK_LEVELS}
    total = 0

    for st, rk, cnt in rows:
        c = int(cnt or 0)
        total += c
        if st in by_status:
            by_status[st] += c
        if st == PROPOSAL_STATUS_PENDING and rk in pending_by_risk:
            pending_by_risk[rk] += c

    return ProposalSummaryRead(
        total=total,
        by_status=by_status,
        pending_by_risk=pending_by_risk,
    )
