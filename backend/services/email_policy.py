"""
Email Sending Policy: Two-Key Switch, Recipient Allowlist, and Rate/Cooldown Limits (Day 11).
"""

from datetime import datetime, timedelta, timezone
from typing import List, Optional
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.models.constants import (
    EMAIL_PROVIDER_OUTBOX,
    EMAIL_PROVIDER_SMTP,
    OUTBOX_STATUS_SENDING,
    OUTBOX_STATUS_SENT,
    OUTBOX_STATUS_UNKNOWN,
)
from backend.models.email_outbox import EmailOutbox


def is_live_email_enabled() -> bool:
    """
    Two-key (+ provider) switch: real sending requires ALL THREE:
    ACTION_EXECUTION_MODE='live' AND EMAIL_LIVE_ENABLED=True AND EMAIL_PROVIDER='smtp'.
    """
    return (
        (settings.ACTION_EXECUTION_MODE or "").strip().lower() == "live"
        and bool(settings.EMAIL_LIVE_ENABLED)
        and (settings.EMAIL_PROVIDER or "").strip().lower() == EMAIL_PROVIDER_SMTP
    )


def effective_email_provider_name() -> str:
    return EMAIL_PROVIDER_SMTP if is_live_email_enabled() else EMAIL_PROVIDER_OUTBOX


def is_recipient_allowed(
    to_email: str,
    *,
    allowed_patterns: Optional[List[str]] = None,
    environment: Optional[str] = None,
    live_mode: Optional[bool] = None,
) -> bool:
    """
    Check EMAIL_ALLOWED_RECIPIENTS (exact addresses or @domains).
    - If allowed_patterns is non-empty: recipient must match one entry.
    - If allowed_patterns is empty AND live_mode is True AND environment != 'production':
      refuse by default so a demo can never email a real customer by accident.
    """
    addr = (to_email or "").strip().lower()
    if not addr or "@" not in addr:
        return False

    patterns = [
        p.strip().lower()
        for p in (allowed_patterns if allowed_patterns is not None else settings.EMAIL_ALLOWED_RECIPIENTS)
        if p and p.strip()
    ]
    env = (environment if environment is not None else settings.ENVIRONMENT or "").strip().lower()
    is_live = live_mode if live_mode is not None else is_live_email_enabled()

    if not patterns:
        if is_live and env != "production":
            return False
        return True

    for pat in patterns:
        if pat.startswith("@"):
            if addr.endswith(pat):
                return True
        elif addr == pat:
            return True
    return False


def check_email_limits(
    db: Session,
    *,
    business_id: uuid.UUID,
    invoice_id: Optional[uuid.UUID],
    customer_id: Optional[uuid.UUID],
    now: Optional[datetime] = None,
) -> Optional[str]:
    """
    Enforce daily per-business cap, per-invoice cooldown, and per-customer daily cap.
    Returns None if allowed, or an error_code string if blocked.
    """
    ref_now = now or datetime.now(timezone.utc)
    day_ago = ref_now - timedelta(hours=24)
    active_statuses = (OUTBOX_STATUS_SENDING, OUTBOX_STATUS_SENT, OUTBOX_STATUS_UNKNOWN)

    biz_count = int(
        db.scalar(
            select(func.count(EmailOutbox.id)).where(
                EmailOutbox.business_id == business_id,
                EmailOutbox.status.in_(active_statuses),
                EmailOutbox.created_at >= day_ago,
            )
        )
        or 0
    )
    if biz_count >= max(1, int(settings.EMAIL_MAX_PER_BUSINESS_PER_DAY)):
        return "EMAIL_LIMIT_REACHED"

    if invoice_id is not None:
        cooldown_days = max(1, int(settings.EMAIL_INVOICE_COOLDOWN_DAYS))
        cooldown_cutoff = ref_now - timedelta(days=cooldown_days)
        inv_recent = int(
            db.scalar(
                select(func.count(EmailOutbox.id)).where(
                    EmailOutbox.business_id == business_id,
                    EmailOutbox.invoice_id == invoice_id,
                    EmailOutbox.status.in_(active_statuses),
                    EmailOutbox.created_at >= cooldown_cutoff,
                )
            )
            or 0
        )
        if inv_recent >= 1:
            return "EMAIL_COOLDOWN"

    if customer_id is not None:
        cust_count = int(
            db.scalar(
                select(func.count(EmailOutbox.id)).where(
                    EmailOutbox.business_id == business_id,
                    EmailOutbox.customer_id == customer_id,
                    EmailOutbox.status.in_(active_statuses),
                    EmailOutbox.created_at >= day_ago,
                )
            )
            or 0
        )
        if cust_count >= max(1, int(settings.EMAIL_MAX_PER_CUSTOMER_PER_DAY)):
            return "EMAIL_LIMIT_REACHED"

    return None
