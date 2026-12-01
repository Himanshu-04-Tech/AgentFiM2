"""
SQLAlchemy model for tenant-scoped audit & observability events (e.g., chat.query).
Stores metadata only — never stores PII, message text, or LLM responses.
"""

import uuid
from sqlalchemy import Column, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from backend.database.session import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"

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
    actor_type = Column(String(30), nullable=False, server_default="user")
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    event_type = Column(String(100), nullable=False)
    entity_type = Column(String(60), nullable=True)
    entity_id = Column(String(100), nullable=True)
    proposal_id = Column(UUID(as_uuid=True), nullable=True)
    request_id = Column(String(64), nullable=True)
    metadata_json = Column(JSONB, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        Index(
            "ix_audit_events_biz_type_created",
            "business_id",
            "event_type",
            "created_at",
        ),
        Index(
            "ix_audit_events_biz_proposal_created",
            "business_id",
            "proposal_id",
            "created_at",
        ),
    )
