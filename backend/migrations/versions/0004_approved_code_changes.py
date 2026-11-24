"""Persist safe, approval-gated file contents.

Revision ID: 0004_approved_code_changes
Revises: 0003_reports_table_name
Create Date: 2026-11-15
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_approved_code_changes"
down_revision: str | None = "0003_reports_table_name"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("code_changes", sa.Column("proposed_content", sa.Text(), nullable=True))
    op.add_column("code_changes", sa.Column("expected_sha256", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("code_changes", "expected_sha256")
    op.drop_column("code_changes", "proposed_content")
