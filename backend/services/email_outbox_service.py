"""
Email Outbox Read Service & Outbox-Claim Helpers (Day 11).
"""

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models.email_outbox import EmailOutbox
from backend.schemas.common import Page
from backend.schemas.email_outbox import EmailOutboxListItem, EmailOutboxRead
from backend.services.query_filters import scoped


def list_email_outbox(
    db: Session,
    *,
    business_id: uuid.UUID,
    statuses: Optional[List[str]] = None,
    invoice_id: Optional[uuid.UUID] = None,
    proposal_id: Optional[uuid.UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    limit: int = 50,
    offset: int = 0,
) -> Page[EmailOutboxListItem]:
    stmt = scoped(EmailOutbox, business_id)
    if statuses:
        stmt = stmt.where(EmailOutbox.status.in_(statuses))
    if invoice_id is not None:
        stmt = stmt.where(EmailOutbox.invoice_id == invoice_id)
    if proposal_id is not None:
        stmt = stmt.where(EmailOutbox.proposal_id == proposal_id)
    if date_from is not None:
        stmt = stmt.where(EmailOutbox.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(EmailOutbox.created_at <= date_to)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(EmailOutbox.created_at.desc(), EmailOutbox.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    items = [EmailOutboxListItem.model_validate(r) for r in rows]
    return Page[EmailOutboxListItem](
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


def get_email_outbox_detail(
    db: Session,
    *,
    business_id: uuid.UUID,
    outbox_id: uuid.UUID,
) -> EmailOutboxRead:
    row = db.scalars(
        scoped(EmailOutbox, business_id).where(EmailOutbox.id == outbox_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "OUTBOX_NOT_FOUND", "message": "Email outbox record not found."},
        )
    return EmailOutboxRead.model_validate(row)
