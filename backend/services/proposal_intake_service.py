"""
Proposal Intake Service (Day 10).

Validates, verifies, deduplicates, and atomically persists agent-produced
ActionProposal drafts alongside metadata-only 'proposal.created' audit events.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.models.action_proposal import ActionProposal
from backend.models.constants import PROPOSAL_STATUS_PENDING
from backend.services.audit_service import record_event
from backend.services.proposal_draft_adapter import adapt_agent_draft
from backend.services.proposal_validation import (
    ERR_PAYLOAD_INVALID,
    ERR_PENDING_LIMIT_REACHED,
    compute_fallback_idempotency_key,
    validate_draft_structure,
)
from backend.services.proposal_verifier import verify_proposal_entity, verify_proposal_evidence
from backend.services.query_filters import scoped


def build_proposal_audit_metadata(
    *,
    action_type: str,
    risk_level: str,
    from_status: Optional[str],
    to_status: Optional[str],
    has_note: bool = False,
    executor_mode: Optional[str] = None,
    error_code: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build strictly metadata-only audit payload.
    NEVER includes payload, email body, subject, recipient address, note text, or evidence values.
    """
    meta: Dict[str, Any] = {
        "action_type": action_type,
        "risk_level": risk_level,
        "from_status": from_status,
        "to_status": to_status,
        "has_note": bool(has_note),
    }
    if executor_mode is not None:
        meta["executor_mode"] = executor_mode
    if error_code is not None:
        meta["error_code"] = error_code
    return meta


def persist_drafts(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: Optional[uuid.UUID],
    drafts: List[Any],
    agent_name: str,
    conversation_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Validate, verify, deduplicate, and persist up to ACTION_MAX_DRAFTS_PER_CALL drafts.
    Returns {"created": [str], "duplicates": [str], "rejected": [{"index": int, "errors": [...]}]}.
    """
    created: List[str] = []
    duplicates: List[str] = []
    rejected: List[Dict[str, Any]] = []

    max_per_call = max(1, int(settings.ACTION_MAX_DRAFTS_PER_CALL))
    max_pending = max(1, int(settings.ACTION_MAX_PENDING_PER_BUSINESS))
    ttl_days = max(1, int(settings.ACTION_PROPOSAL_TTL_DAYS))

    pending_count = int(
        db.scalar(
            select(func.count(ActionProposal.id)).where(
                ActionProposal.business_id == business_id,
                ActionProposal.status == PROPOSAL_STATUS_PENDING,
            )
        )
        or 0
    )

    for idx, raw_draft in enumerate(drafts):
        if idx >= max_per_call:
            rejected.append({
                "index": idx,
                "errors": [{
                    "code": ERR_PAYLOAD_INVALID,
                    "field": "drafts",
                    "message": f"Exceeded max {max_per_call} drafts per call",
                }],
            })
            continue

        # 0. Convert the action planner's own proposal shape into the draft contract
        raw_draft, adapt_issues = adapt_agent_draft(db, business_id=business_id, raw_draft=raw_draft)
        if adapt_issues:
            rejected.append({
                "index": idx,
                "errors": [i.model_dump() for i in adapt_issues],
            })
            continue

        # 1. Structural & schema validation
        parsed, struct_issues = validate_draft_structure(raw_draft, agent_name=agent_name)
        if struct_issues or parsed is None:
            rejected.append({
                "index": idx,
                "errors": [i.model_dump() for i in struct_issues],
            })
            continue

        # 2. Dedup check (before pending cap so duplicate drafts still return existing id)
        explicit_idemp = parsed["idempotency_key"]
        if explicit_idemp:
            existing = db.scalars(
                scoped(ActionProposal, business_id).where(
                    ActionProposal.idempotency_key == explicit_idemp
                )
            ).first()
            if existing is not None:
                duplicates.append(str(existing.id))
                continue
            effective_idemp = explicit_idemp
        else:
            fallback_key = compute_fallback_idempotency_key(
                parsed["action_type"],
                parsed["related_entity_id"],
                parsed["payload_sha256"],
            )
            existing = db.scalars(
                scoped(ActionProposal, business_id).where(
                    ActionProposal.status == PROPOSAL_STATUS_PENDING,
                    ActionProposal.idempotency_key == fallback_key,
                )
            ).first()
            if existing is not None:
                duplicates.append(str(existing.id))
                continue
            effective_idemp = fallback_key

        # 3. Pending cap check
        if pending_count >= max_pending:
            rejected.append({
                "index": idx,
                "errors": [{
                    "code": ERR_PENDING_LIMIT_REACHED,
                    "field": "status",
                    "message": f"Pending proposal limit ({max_pending}) reached for this business",
                }],
            })
            continue

        # 4. Entity verification (scoped DB check)
        entity_issues = verify_proposal_entity(
            db,
            business_id=business_id,
            action_type=parsed["action_type"],
            payload=parsed["payload"],
            related_entity_type=parsed["related_entity_type"],
            related_entity_id=parsed["related_entity_id"],
        )
        if entity_issues:
            rejected.append({
                "index": idx,
                "errors": [i.model_dump() for i in entity_issues],
            })
            continue

        # 5. Evidence verification (DB + M3 finance_engine)
        verification, ev_issues = verify_proposal_evidence(
            db,
            business_id=business_id,
            action_type=parsed["action_type"],
            payload=parsed["payload"],
            evidence=parsed["evidence"],
        )
        if ev_issues:
            rejected.append({
                "index": idx,
                "errors": [i.model_dump() for i in ev_issues],
            })
            continue

        # 6. Atomic insert of ActionProposal + 'proposal.created' AuditEvent
        now = datetime.now(timezone.utc)
        proposal = ActionProposal(
            id=uuid.uuid4(),
            business_id=business_id,
            created_by_agent=agent_name,
            requested_by=user_id,
            conversation_id=str(conversation_id) if conversation_id else None,
            action_type=parsed["action_type"],
            title=parsed["title"],
            rationale=parsed["rationale"],
            payload=parsed["payload"],
            payload_sha256=parsed["payload_sha256"],
            evidence=parsed["evidence"],
            verification=verification,
            risk_level=parsed["risk_level"],
            requires_approval=True,
            related_entity_type=parsed["related_entity_type"],
            related_entity_id=parsed["related_entity_id"],
            idempotency_key=effective_idemp,
            status=PROPOSAL_STATUS_PENDING,
            expires_at=now + timedelta(days=ttl_days),
        )
        try:
            db.add(proposal)
            db.flush()
            record_event(
                db,
                business_id=business_id,
                event_type="proposal.created",
                actor_type="agent",
                actor_id=user_id,
                entity_type=parsed["related_entity_type"],
                entity_id=str(parsed["related_entity_id"]) if parsed["related_entity_id"] else None,
                proposal_id=proposal.id,
                request_id=request_id,
                metadata=build_proposal_audit_metadata(
                    action_type=proposal.action_type,
                    risk_level=proposal.risk_level,
                    from_status=None,
                    to_status=PROPOSAL_STATUS_PENDING,
                    has_note=False,
                ),
                commit=False,
            )
            db.commit()
            created.append(str(proposal.id))
            pending_count += 1
        except Exception:
            db.rollback()
            raise

    return {
        "created": created,
        "duplicates": duplicates,
        "rejected": rejected,
    }
