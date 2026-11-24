from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import JSON_DOCUMENT


class AssistantConversation(Base):
    __tablename__ = "assistant_conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "user_id"],
            ["projects.id", "projects.user_id"],
            name="fk_assistant_conversations_project_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "user_id", name="uq_assistant_conversations_id_user_id"),
        Index(
            "ix_assistant_conversations_user_updated",
            "user_id",
            "updated_at",
        ),
        Index(
            "ix_assistant_conversations_project_id",
            "project_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="New conversation")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    messages: Mapped[list["AssistantMessage"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AssistantMessage.created_at",
    )


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user', 'assistant')",
            name="ck_assistant_messages_role",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["assistant_conversations.id", "assistant_conversations.user_id"],
            name="fk_assistant_messages_conversation_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "conversation_id",
            "user_id",
            "client_message_id",
            name="uq_assistant_messages_client_request",
        ),
        UniqueConstraint(
            "reply_to_message_id",
            name="uq_assistant_messages_reply_to",
        ),
        Index(
            "ix_assistant_messages_conversation_created",
            "conversation_id",
            "created_at",
        ),
        Index("ix_assistant_messages_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    conversation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    client_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reply_to_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="CASCADE"),
        nullable=True,
    )
    message_metadata: Mapped[dict[str, object] | None] = mapped_column(
        "metadata",
        JSON_DOCUMENT,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    conversation: Mapped[AssistantConversation] = relationship(
        back_populates="messages",
        foreign_keys=[conversation_id, user_id],
    )
