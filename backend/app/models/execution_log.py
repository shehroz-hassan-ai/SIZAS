from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKeyConstraint, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ExecutionLog(Base):
    __tablename__ = "execution_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_execution_logs_task_owner",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    task: Mapped["AgentTask"] = relationship(back_populates="execution_logs")
