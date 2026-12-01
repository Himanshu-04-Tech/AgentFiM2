"""Add integration_connections and email_outbox tables (Day 11)

Revision ID: 0006_integrations_and_outbox
Revises: 0005_action_proposals
Create Date: 2026-12-01 00:00:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0006_integrations_and_outbox"
down_revision: Union[str, None] = "0005_action_proposals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "integration_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cursor", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("last_error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["last_batch_id"], ["import_batches.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("business_id", "provider", name="uq_integration_connections_biz_provider"),
        sa.CheckConstraint("provider IN ('mock_bank')", name="ck_integration_connections_provider"),
        sa.CheckConstraint("status IN ('active', 'error', 'disabled')", name="ck_integration_connections_status"),
    )
    op.create_index("ix_integration_connections_business_id", "integration_connections", ["business_id"])
    op.execute("ALTER TABLE integration_connections ENABLE ROW LEVEL SECURITY;")

    op.create_table(
        "email_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("to_email", sa.String(length=254), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("provider_message_id", sa.String(length=200), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.String(length=300), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposal_id"], ["action_proposals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "status IN ('sending', 'sent', 'failed', 'suppressed', 'unknown')",
            name="ck_email_outbox_status",
        ),
    )
    op.create_index("ix_email_outbox_business_id", "email_outbox", ["business_id"])
    op.create_index(
        "uq_email_outbox_proposal_id",
        "email_outbox",
        ["proposal_id"],
        unique=True,
        postgresql_where=sa.text("proposal_id IS NOT NULL"),
    )
    op.create_index("ix_email_outbox_biz_created", "email_outbox", ["business_id", "created_at"])
    op.create_index("ix_email_outbox_biz_status", "email_outbox", ["business_id", "status"])
    op.create_index("ix_email_outbox_biz_inv_created", "email_outbox", ["business_id", "invoice_id", "created_at"])
    op.execute("ALTER TABLE email_outbox ENABLE ROW LEVEL SECURITY;")


def downgrade() -> None:
    op.drop_index("ix_email_outbox_biz_inv_created", table_name="email_outbox")
    op.drop_index("ix_email_outbox_biz_status", table_name="email_outbox")
    op.drop_index("ix_email_outbox_biz_created", table_name="email_outbox")
    op.drop_index("uq_email_outbox_proposal_id", table_name="email_outbox")
    op.drop_index("ix_email_outbox_business_id", table_name="email_outbox")
    op.drop_table("email_outbox")

    op.drop_index("ix_integration_connections_business_id", table_name="integration_connections")
    op.drop_table("integration_connections")
