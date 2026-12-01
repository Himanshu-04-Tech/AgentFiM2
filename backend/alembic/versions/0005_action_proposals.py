"""Add action_proposals table and audit_events proposal/entity columns (Day 10)

Revision ID: 0005_action_proposals
Revises: 0004_conversations
Create Date: 2026-11-30 00:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_action_proposals"
down_revision: Union[str, None] = "0004_conversations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "action_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by_agent", sa.String(length=64), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("conversation_id", sa.Text(), nullable=True),
        sa.Column("action_type", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("verification", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("risk_level", sa.String(length=20), server_default="medium", nullable=False),
        sa.Column("requires_approval", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("related_entity_type", sa.String(length=50), nullable=True),
        sa.Column("related_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("execution_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "action_type IN ('invoice_reminder_email', 'expense_review', 'cash_flow_alert', 'other')",
            name="ck_action_proposals_action_type",
        ),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_action_proposals_risk_level",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'executed', 'failed', 'expired', 'cancelled')",
            name="ck_action_proposals_status",
        ),
    )

    op.create_index("ix_action_proposals_business_id", "action_proposals", ["business_id"])
    op.create_index(
        "uq_action_proposals_biz_idemp",
        "action_proposals",
        ["business_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_action_proposals_biz_status_created",
        "action_proposals",
        ["business_id", "status", "created_at"],
    )
    op.create_index(
        "ix_action_proposals_biz_req_status",
        "action_proposals",
        ["business_id", "requested_by", "status"],
    )
    op.create_index(
        "ix_action_proposals_biz_expires",
        "action_proposals",
        ["business_id", "status", "expires_at"],
    )
    op.execute("ALTER TABLE action_proposals ENABLE ROW LEVEL SECURITY;")

    # Additive columns on audit_events
    op.add_column("audit_events", sa.Column("entity_type", sa.String(length=60), nullable=True))
    op.add_column("audit_events", sa.Column("entity_id", sa.String(length=100), nullable=True))
    op.add_column("audit_events", sa.Column("proposal_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("audit_events", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_audit_events_biz_proposal_created",
        "audit_events",
        ["business_id", "proposal_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_biz_proposal_created", table_name="audit_events")
    op.drop_column("audit_events", "request_id")
    op.drop_column("audit_events", "proposal_id")
    op.drop_column("audit_events", "entity_id")
    op.drop_column("audit_events", "entity_type")

    op.drop_index("ix_action_proposals_biz_expires", table_name="action_proposals")
    op.drop_index("ix_action_proposals_biz_req_status", table_name="action_proposals")
    op.drop_index("ix_action_proposals_biz_status_created", table_name="action_proposals")
    op.drop_index("uq_action_proposals_biz_idemp", table_name="action_proposals")
    op.drop_index("ix_action_proposals_business_id", table_name="action_proposals")
    op.drop_table("action_proposals")
