"""Rename task_reports to reports.

Revision ID: 0003_reports_table_name
Revises: 0002_project_agent_models
Create Date: 2026-11-15
"""

from typing import Sequence

from alembic import op

revision: str = "0003_reports_table_name"
down_revision: str | None = "0002_project_agent_models"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.rename_table("task_reports", "reports")
    op.drop_index("ix_task_reports_task_id", table_name="reports")
    op.drop_index("ix_task_reports_user_id", table_name="reports")
    op.create_index("ix_reports_task_id", "reports", ["task_id"])
    op.create_index("ix_reports_user_id", "reports", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_reports_task_id", table_name="reports")
    op.drop_index("ix_reports_user_id", table_name="reports")
    op.create_index("ix_task_reports_task_id", "reports", ["task_id"])
    op.create_index("ix_task_reports_user_id", "reports", ["user_id"])
    op.rename_table("reports", "task_reports")
