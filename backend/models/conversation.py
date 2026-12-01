"""
SQLAlchemy models for user-private, tenant-scoped persisted conversations and messages (Day 9).
"""

import uuid
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from backend.database.session import Base


class Conversation(Base):
    __tablename__ = "conversations"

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
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="idle")
    processing_started_at = Column(DateTime(timezone=True), nullable=True)
    message_count = Column(Integer, nullable=False, server_default="0")
    is_archived = Column(Boolean, nullable=False, server_default=text("false"))
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    messages = relationship(
        "ConversationMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("length(title) <= 80", name="ck_conversations_title_len"),
        CheckConstraint("status IN ('idle', 'processing')", name="ck_conversations_status"),
        Index(
            "ix_conversations_biz_user_last_msg",
            "business_id",
            "user_id",
            text("last_message_at DESC"),
        ),
        Index("ix_conversations_biz_created", "business_id", "created_at"),
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    conversation_id = Column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    business_id = Column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq = Column(Integer, nullable=False)
    role = Column(Text, nullable=False)
    content = Column(Text, nullable=False)
    structured = Column(JSONB, nullable=True)
    outcome = Column(Text, nullable=False, server_default="ok")
    request_id = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    conversation = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uq_conversation_messages_conv_seq"),
        CheckConstraint("role IN ('user', 'assistant')", name="ck_conversation_messages_role"),
        CheckConstraint("length(content) <= 8000", name="ck_conversation_messages_content_len"),
        CheckConstraint(
            "outcome IN ('ok','fallback_timeout','fallback_error','fallback_invalid','fallback_busy')",
            name="ck_conversation_messages_outcome",
        ),
        Index("ix_conversation_messages_conv_seq", "conversation_id", "seq"),
        Index("ix_conversation_messages_biz_created", "business_id", "created_at"),
    )
