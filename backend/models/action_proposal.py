"""
SQLAlchemy model for tenant-scoped Human-in-the-Loop Action Proposals (Day 10).
"""

import uuid
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from backend.database.session import Base
from backend.models.constants import (
    PROPOSAL_ACTION_TYPES,
    PROPOSAL_RISK_LEVELS,
    PROPOSAL_STATUS_PENDING,
    PROPOSAL_STATUSES,
)


class ActionProposal(Base):
    __tablename__ = "action_proposals"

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
    created_by_agent = Column(String(64), nullable=False)
    requested_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    conversation_id = Column(Text, nullable=True)
    action_type = Column(String(50), nullable=False)
    title = Column(String(200), nullable=False)
    rationale = Column(Text, nullable=False)
    payload = Column(JSONB, nullable=False)
    payload_sha256 = Column(String(64), nullable=False)
    evidence = Column(JSONB, nullable=True)
    verification = Column(JSONB, nullable=True)
    risk_level = Column(String(20), nullable=False, server_default="medium")
    requires_approval = Column(Boolean, nullable=False, server_default=text("true"))
    related_entity_type = Column(String(50), nullable=True)
    related_entity_id = Column(UUID(as_uuid=True), nullable=True)
    idempotency_key = Column(String(160), nullable=True)
    status = Column(String(20), nullable=False, server_default=PROPOSAL_STATUS_PENDING)
    decided_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_note = Column(Text, nullable=True)
    executed_at = Column(DateTime(timezone=True), nullable=True)
    execution_result = Column(JSONB, nullable=True)
    error_message = Column(Text, nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            f"action_type IN {PROPOSAL_ACTION_TYPES}",
            name="ck_action_proposals_action_type",
        ),
        CheckConstraint(
            f"risk_level IN {PROPOSAL_RISK_LEVELS}",
            name="ck_action_proposals_risk_level",
        ),
        CheckConstraint(
            f"status IN {PROPOSAL_STATUSES}",
            name="ck_action_proposals_status",
        ),
        Index(
            "uq_action_proposals_biz_idemp",
            "business_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_action_proposals_biz_status_created",
            "business_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_action_proposals_biz_req_status",
            "business_id",
            "requested_by",
            "status",
        ),
        Index(
            "ix_action_proposals_biz_expires",
            "business_id",
            "status",
            "expires_at",
        ),
    )
