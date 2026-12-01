"""
Data Retention Purge Script for Persisted Conversations (Day 9).

Deletes conversations whose last_message_at (or created_at if null) is older than
CHAT_RETENTION_DAYS (default 30; 0 = keep forever) in safe batches.
Runs in --dry-run mode by default; pass --yes to execute deletions.
Designed to be scheduled externally (cron / Railway / Render job).
"""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from backend.core.config import settings
from backend.database.session import SessionLocal


def purge_old_conversations(db, retention_days: int, execute: bool = False, batch_size: int = 500) -> int:
    if retention_days <= 0:
        print("CHAT_RETENTION_DAYS <= 0 (keep forever). Nothing to purge.")
        return 0

    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    total_eligible = db.execute(
        text("SELECT COUNT(*) FROM public.conversations WHERE COALESCE(last_message_at, created_at) < :cutoff"),
        {"cutoff": cutoff},
    ).scalar() or 0

    if not execute:
        print(f"[DRY-RUN] retention_days={retention_days} cutoff={cutoff.isoformat()} eligible_conversations={total_eligible}")
        return int(total_eligible)

    deleted_total = 0
    while True:
        res = db.execute(
            text("""
                DELETE FROM public.conversations
                WHERE id IN (
                    SELECT id FROM public.conversations
                    WHERE COALESCE(last_message_at, created_at) < :cutoff
                    LIMIT :lim
                )
            """),
            {"cutoff": cutoff, "lim": batch_size},
        )
        db.commit()
        batch_deleted = res.rowcount or 0
        deleted_total += batch_deleted
        if batch_deleted < batch_size:
            break

    print(f"[PURGE] retention_days={retention_days} deleted_conversations={deleted_total}")
    return deleted_total


def main():
    parser = argparse.ArgumentParser(description="Purge old persisted conversations")
    parser.add_argument("--days", type=int, default=settings.CHAT_RETENTION_DAYS, help="Retention window in days (0 = keep forever)")
    parser.add_argument("--yes", action="store_true", help="Actually delete expired conversations (default is dry-run)")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        purge_old_conversations(db, retention_days=args.days, execute=args.yes)
    finally:
        db.close()


if __name__ == "__main__":
    main()
