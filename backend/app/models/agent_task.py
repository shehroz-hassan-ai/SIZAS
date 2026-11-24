from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import JSON_DOCUMENT


class AgentTask(Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "user_id"],
            ["projects.id", "projects.user_id"],
            name="fk_agent_tasks_project_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "user_id", name="uq_agent_tasks_id_user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(4000), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    input_data: Mapped[dict[str, object] | None] = mapped_column(JSON_DOCUMENT, nullable=True)
    result_data: Mapped[dict[str, object] | None] = mapped_column(JSON_DOCUMENT, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    project: Mapped["Project"] = relationship(
        back_populates="tasks",
        foreign_keys=[project_id],
    )
    user: Mapped["User"] = relationship(back_populates="agent_tasks", foreign_keys=[user_id])
    steps: Mapped[list["AgentStep"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    tool_executions: Mapped[list["ToolExecution"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ToolExecution.task_id,ToolExecution.user_id",
    )
    code_changes: Mapped[list["CodeChange"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    execution_logs: Mapped[list["ExecutionLog"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    report: Mapped["TaskReport | None"] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )
