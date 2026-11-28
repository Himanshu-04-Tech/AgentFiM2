"""persisted conversations and conversation_messages tables with RLS

Revision ID: 0004_conversations
Revises: 0003_audit_events
Create Date: 2026-11-28 20:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004_conversations"
down_revision: Union[str, None] = "0003_audit_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="idle", nullable=False),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(title) <= 80", name="ck_conversations_title_len"),
        sa.CheckConstraint("status IN ('idle', 'processing')", name="ck_conversations_status"),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_conversations_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_conversations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
    )

    op.create_index("ix_conversations_business_id", "conversations", ["business_id"], unique=False)
    op.create_index("ix_conversations_user_id", "conversations", ["user_id"], unique=False)
    op.create_index("ix_conversations_biz_created", "conversations", ["business_id", "created_at"], unique=False)
    op.execute(
        "CREATE INDEX ix_conversations_biz_user_last_msg ON public.conversations (business_id, user_id, last_message_at DESC);"
    )

    op.create_table(
        "conversation_messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("structured", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("outcome", sa.Text(), server_default="ok", nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_conversation_messages_role"),
        sa.CheckConstraint("length(content) <= 8000", name="ck_conversation_messages_content_len"),
        sa.CheckConstraint(
            "outcome IN ('ok','fallback_timeout','fallback_error','fallback_invalid','fallback_busy')",
            name="ck_conversation_messages_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_conversation_messages_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_conversation_messages_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_messages")),
        sa.UniqueConstraint("conversation_id", "seq", name="uq_conversation_messages_conv_seq"),
    )

    op.create_index("ix_conversation_messages_business_id", "conversation_messages", ["business_id"], unique=False)
    op.create_index("ix_conversation_messages_conv_seq", "conversation_messages", ["conversation_id", "seq"], unique=False)
    op.create_index("ix_conversation_messages_biz_created", "conversation_messages", ["business_id", "created_at"], unique=False)

    # Enable Row-Level Security (RLS) on both tables with zero permissive policies
    op.execute("ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE public.conversation_messages ENABLE ROW LEVEL SECURITY;")


def downgrade() -> None:
    op.drop_index("ix_conversation_messages_biz_created", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_conv_seq", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_business_id", table_name="conversation_messages")
    op.drop_table("conversation_messages")

    op.drop_index("ix_conversations_biz_user_last_msg", table_name="conversations")
    op.drop_index("ix_conversations_biz_created", table_name="conversations")
    op.drop_index("ix_conversations_user_id", table_name="conversations")
    op.drop_index("ix_conversations_business_id", table_name="conversations")
    op.drop_table("conversations")
