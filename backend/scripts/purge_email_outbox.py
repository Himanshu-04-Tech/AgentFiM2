"""
Purge old email_outbox rows past EMAIL_OUTBOX_RETENTION_DAYS (Day 11).

Defaults to --dry-run. Pass --yes to delete eligible rows.
"""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import delete, func, select

from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.models.email_outbox import EmailOutbox


def purge_old_outbox(db, *, retention_days: int, execute: bool = False) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))
    stmt = select(EmailOutbox.id).where(EmailOutbox.created_at < cutoff)
    if not execute:
        return int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    res = db.execute(delete(EmailOutbox).where(EmailOutbox.created_at < cutoff))
    db.commit()
    return int(res.rowcount or 0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Purge old email_outbox rows")
    parser.add_argument("--dry-run", action="store_true", help="Report eligible count only (default)")
    parser.add_argument("--yes", action="store_true", help="Delete eligible rows")
    parser.add_argument("--days", type=int, default=settings.EMAIL_OUTBOX_RETENTION_DAYS)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        cnt = purge_old_outbox(db, retention_days=args.days, execute=bool(args.yes))
        mode = "APPLIED" if args.yes else "DRY-RUN"
        print(f"[{mode}] Email outbox rows eligible/deleted (>{args.days}d): {cnt}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
