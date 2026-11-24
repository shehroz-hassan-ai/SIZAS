from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import JSON_DOCUMENT


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_agent_steps_task_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "task_id", "user_id", name="uq_agent_steps_id_task_owner"),
        UniqueConstraint("task_id", "sequence", name="uq_agent_steps_task_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    step_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    input_data: Mapped[dict[str, object] | None] = mapped_column(JSON_DOCUMENT, nullable=True)
    output_data: Mapped[dict[str, object] | None] = mapped_column(JSON_DOCUMENT, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    task: Mapped["AgentTask"] = relationship(back_populates="steps")
    tool_executions: Mapped[list["ToolExecution"]] = relationship(
        back_populates="agent_step",
        viewonly=True,
        primaryjoin="AgentStep.id == ToolExecution.agent_step_id",
    )
