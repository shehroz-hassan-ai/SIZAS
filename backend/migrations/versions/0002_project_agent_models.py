"""Add user-owned projects and agent task records.

Revision ID: 0002_project_agent_models
Revises: 0001_auth_tables
Create Date: 2026-11-15
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_project_agent_models"
down_revision: str | None = "0001_auth_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_DOCUMENT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column(
        "oauth_transactions",
        sa.Column("nonce_encrypted", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "oauth_transactions",
        sa.Column("code_verifier_encrypted", sa.String(length=512), nullable=True),
    )

    op.create_table(
        "projects",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("id", "user_id", name="uq_projects_id_user_id"),
    )
    op.create_index("ix_projects_user_id", "projects", ["user_id"])

    op.create_table(
        "agent_tasks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.String(length=4000), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("input_data", JSON_DOCUMENT, nullable=True),
        sa.Column("result_data", JSON_DOCUMENT, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "user_id"],
            ["projects.id", "projects.user_id"],
            name="fk_agent_tasks_project_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("id", "user_id", name="uq_agent_tasks_id_user_id"),
    )
    op.create_index("ix_agent_tasks_project_id", "agent_tasks", ["project_id"])
    op.create_index("ix_agent_tasks_user_id", "agent_tasks", ["user_id"])

    op.create_table(
        "agent_steps",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("step_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("input_data", JSON_DOCUMENT, nullable=True),
        sa.Column("output_data", JSON_DOCUMENT, nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_agent_steps_task_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("id", "task_id", "user_id", name="uq_agent_steps_id_task_owner"),
        sa.UniqueConstraint("task_id", "sequence", name="uq_agent_steps_task_sequence"),
    )
    op.create_index("ix_agent_steps_task_id", "agent_steps", ["task_id"])
    op.create_index("ix_agent_steps_user_id", "agent_steps", ["user_id"])

    op.create_table(
        "tool_executions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("agent_step_id", sa.String(length=36), nullable=True),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("input_data", JSON_DOCUMENT, nullable=True),
        sa.Column("output_data", JSON_DOCUMENT, nullable=True),
        sa.Column("error_message", sa.String(length=4000), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_tool_executions_task_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["agent_step_id", "task_id", "user_id"],
            ["agent_steps.id", "agent_steps.task_id", "agent_steps.user_id"],
            name="fk_tool_executions_step_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("id", "user_id", name="uq_tool_executions_id_user_id"),
    )
    op.create_index("ix_tool_executions_task_id", "tool_executions", ["task_id"])
    op.create_index("ix_tool_executions_user_id", "tool_executions", ["user_id"])
    op.create_index("ix_tool_executions_agent_step_id", "tool_executions", ["agent_step_id"])

    op.create_table(
        "code_changes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("file_path", sa.String(length=2048), nullable=False),
        sa.Column("diff", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_code_changes_task_owner",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_code_changes_task_id", "code_changes", ["task_id"])
    op.create_index("ix_code_changes_user_id", "code_changes", ["user_id"])

    op.create_table(
        "execution_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_execution_logs_task_owner",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_execution_logs_task_id", "execution_logs", ["task_id"])
    op.create_index("ix_execution_logs_user_id", "execution_logs", ["user_id"])

    op.create_table(
        "task_reports",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("report_data", JSON_DOCUMENT, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_task_reports_task_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("task_id", name="uq_task_reports_task_id"),
    )
    op.create_index("ix_task_reports_task_id", "task_reports", ["task_id"])
    op.create_index("ix_task_reports_user_id", "task_reports", ["user_id"])


def downgrade() -> None:
    op.drop_table("task_reports")
    op.drop_table("execution_logs")
    op.drop_table("code_changes")
    op.drop_table("tool_executions")
    op.drop_table("agent_steps")
    op.drop_table("agent_tasks")
    op.drop_table("projects")
    op.drop_column("oauth_transactions", "code_verifier_encrypted")
    op.drop_column("oauth_transactions", "nonce_encrypted")
