"""Persist approved project file versions.

Revision ID: 0008_project_file_versions
Revises: 0007_admin_dashboard
Create Date: 2026-11-20
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0008_project_file_versions"
down_revision: str | None = "0007_admin_dashboard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "project_file_versions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("change_id", sa.String(length=36), nullable=False),
        sa.Column("file_path", sa.String(length=2048), nullable=False),
        sa.Column("previous_content", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "user_id"],
            ["projects.id", "projects.user_id"],
            name="fk_project_file_versions_project_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["agent_tasks.id", "agent_tasks.user_id"],
            name="fk_project_file_versions_task_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["change_id"],
            ["code_changes.id"],
            name="fk_project_file_versions_change_id_code_changes",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("change_id", name="uq_project_file_versions_change_id"),
    )
    op.create_index(
        "ix_project_file_versions_project_id",
        "project_file_versions",
        ["project_id"],
    )
    op.create_index(
        "ix_project_file_versions_task_id",
        "project_file_versions",
        ["task_id"],
    )
    op.create_index(
        "ix_project_file_versions_user_id",
        "project_file_versions",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_file_versions_user_id", table_name="project_file_versions")
    op.drop_index("ix_project_file_versions_task_id", table_name="project_file_versions")
    op.drop_index("ix_project_file_versions_project_id", table_name="project_file_versions")
    op.drop_table("project_file_versions")
