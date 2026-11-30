"""
Expire stale pending action proposals past expires_at (Day 10).

Defaults to --dry-run (prints eligible count without modifying DB).
Pass --yes to apply 'expired' status and write 'proposal.expired' system audit events.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Optional
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.database.session import SessionLocal
from backend.models.action_proposal import ActionProposal
from backend.models.constants import PROPOSAL_STATUS_EXPIRED, PROPOSAL_STATUS_PENDING
from backend.services.audit_service import record_event
from backend.services.proposal_intake_service import build_proposal_audit_metadata


def expire_stale_proposals(
    db: Session,
    *,
    execute: bool = False,
    business_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> int:
    """
    Find pending proposals with expires_at <= now.
    If execute=False: returns count without modifying DB.
    If execute=True: marks them 'expired' and records 'proposal.expired' system audit events.
    """
    ref_now = now or datetime.now(timezone.utc)
    stmt = select(ActionProposal).where(
        ActionProposal.status == PROPOSAL_STATUS_PENDING,
        ActionProposal.expires_at <= ref_now,
    )
    if business_id is not None:
        stmt = stmt.where(ActionProposal.business_id == business_id)

    if not execute:
        count_stmt = select(func.count()).select_from(stmt.subquery())
        return int(db.scalar(count_stmt) or 0)

    rows = list(db.scalars(stmt.with_for_update(skip_locked=True)).all())
    for prop in rows:
        prop.status = PROPOSAL_STATUS_EXPIRED
        record_event(
            db,
            business_id=prop.business_id,
            event_type="proposal.expired",
            actor_type="system",
            actor_id=None,
            entity_type=prop.related_entity_type,
            entity_id=str(prop.related_entity_id) if prop.related_entity_id else None,
            proposal_id=prop.id,
            metadata=build_proposal_audit_metadata(
                action_type=prop.action_type,
                risk_level=prop.risk_level,
                from_status=PROPOSAL_STATUS_PENDING,
                to_status=PROPOSAL_STATUS_EXPIRED,
                has_note=False,
            ),
            commit=False,
        )
    db.commit()
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Expire stale pending action proposals")
    parser.add_argument("--dry-run", action="store_true", help="Report eligible count only (default)")
    parser.add_argument("--yes", action="store_true", help="Apply expiration to DB")
    parser.add_argument("--business-id", type=str, default=None, help="Optional business UUID filter")
    args = parser.parse_args()

    biz_uuid = uuid.UUID(args.business_id) if args.business_id else None
    execute = bool(args.yes)

    db = SessionLocal()
    try:
        count = expire_stale_proposals(db, execute=execute, business_id=biz_uuid)
        mode = "APPLIED" if execute else "DRY-RUN"
        print(f"[{mode}] Stale pending proposals expired/eligible: {count}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
