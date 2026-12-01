"""
Reconcile stale 'sending' email_outbox rows older than 10 minutes (Day 11).

Defaults to --dry-run (reports eligible rows only). Pass --yes to mark them
'unknown' and write 'email.unknown' system audit events for manual review.
"""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.database.session import SessionLocal
from backend.models.constants import OUTBOX_STATUS_SENDING, OUTBOX_STATUS_UNKNOWN
from backend.models.email_outbox import EmailOutbox
from backend.services.audit_service import record_event


def reconcile_stale_outbox(
    db: Session,
    *,
    execute: bool = False,
    stale_minutes: int = 10,
    now: Optional[datetime] = None,
) -> int:
    ref_now = now or datetime.now(timezone.utc)
    cutoff = ref_now - timedelta(minutes=stale_minutes)
    stmt = select(EmailOutbox).where(
        EmailOutbox.status == OUTBOX_STATUS_SENDING,
        EmailOutbox.created_at <= cutoff,
    )

    if not execute:
        return int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)

    rows = list(db.scalars(stmt.with_for_update(skip_locked=True)).all())
    for row in rows:
        row.status = OUTBOX_STATUS_UNKNOWN
        row.error_code = "DELIVERY_UNKNOWN"
        row.error_message = "Reconciled stale 'sending' outbox row after crash/timeout"
        record_event(
            db,
            business_id=row.business_id,
            event_type="email.unknown",
            actor_type="system",
            actor_id=None,
            entity_type="email_outbox",
            entity_id=str(row.id),
            proposal_id=row.proposal_id,
            metadata={"provider": row.provider, "status": OUTBOX_STATUS_UNKNOWN, "error_code": "DELIVERY_UNKNOWN"},
            commit=False,
        )
        print(f"Reconciled outbox_id={row.id} proposal_id={row.proposal_id} -> unknown")
    db.commit()
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile stale 'sending' email_outbox rows")
    parser.add_argument("--dry-run", action="store_true", help="Report eligible count only (default)")
    parser.add_argument("--yes", action="store_true", help="Apply reconciliation to DB")
    parser.add_argument("--minutes", type=int, default=10, help="Stale threshold in minutes (default 10)")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        cnt = reconcile_stale_outbox(db, execute=bool(args.yes), stale_minutes=args.minutes)
        mode = "APPLIED" if args.yes else "DRY-RUN"
        print(f"[{mode}] Stale sending outbox rows reconciled/eligible: {cnt}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
