"""
SQLAlchemy model for tenant-scoped integration connections (Day 11).
"""

import uuid
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from backend.database.session import Base
from backend.models.constants import (
    INTEGRATION_PROVIDERS,
    INTEGRATION_STATUS_ACTIVE,
    INTEGRATION_STATUSES,
)


class IntegrationConnection(Base):
    __tablename__ = "integration_connections"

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
    provider = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False, server_default=INTEGRATION_STATUS_ACTIVE)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_batch_id = Column(
        UUID(as_uuid=True),
        ForeignKey("import_batches.id", ondelete="SET NULL"),
        nullable=True,
    )
    cursor = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    last_error_code = Column(String(80), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("business_id", "provider", name="uq_integration_connections_biz_provider"),
        CheckConstraint(f"provider IN {INTEGRATION_PROVIDERS}", name="ck_integration_connections_provider"),
        CheckConstraint(f"status IN {INTEGRATION_STATUSES}", name="ck_integration_connections_status"),
    )
