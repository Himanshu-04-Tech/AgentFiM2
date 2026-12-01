"""
SQLAlchemy model for at-most-once Email Outbox (Day 11).
"""

import uuid
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID

from backend.database.session import Base
from backend.models.constants import EMAIL_OUTBOX_STATUSES


class EmailOutbox(Base):
    __tablename__ = "email_outbox"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    business_id = Column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    proposal_id = Column(
        UUID(as_uuid=True),
        ForeignKey("action_proposals.id", ondelete="SET NULL"),
        nullable=True,
    )
    invoice_id = Column(
        UUID(as_uuid=True),
        ForeignKey("invoices.id", ondelete="SET NULL"),
        nullable=True,
    )
    customer_id = Column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider = Column(String(30), nullable=False)
    to_email = Column(String(254), nullable=False)
    subject = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    status = Column(String(20), nullable=False)
    provider_message_id = Column(String(200), nullable=True)
    error_code = Column(String(80), nullable=True)
    error_message = Column(String(300), nullable=True)
    attempts = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    sent_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        CheckConstraint(f"status IN {EMAIL_OUTBOX_STATUSES}", name="ck_email_outbox_status"),
        Index(
            "uq_email_outbox_proposal_id",
            "proposal_id",
            unique=True,
            postgresql_where=text("proposal_id IS NOT NULL"),
        ),
        Index("ix_email_outbox_biz_created", "business_id", "created_at"),
        Index("ix_email_outbox_biz_status", "business_id", "status"),
        Index("ix_email_outbox_biz_inv_created", "business_id", "invoice_id", "created_at"),
    )
