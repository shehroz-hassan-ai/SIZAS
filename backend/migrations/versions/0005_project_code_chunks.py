"""Store user-scoped project code chunks and embeddings.

Revision ID: 0005_project_code_chunks
Revises: 0004_approved_code_changes
Create Date: 2026-11-15
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_project_code_chunks"
down_revision: str | None = "0004_approved_code_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "project_code_chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("path_key", sa.String(length=64), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", sa.LargeBinary(length=3072), nullable=False),
        sa.Column(
            "metadata",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "indexed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "user_id"],
            ["projects.id", "projects.user_id"],
            name="fk_project_code_chunks_project_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "project_id",
            "embedding_model",
            "path_key",
            "chunk_index",
            name="uq_project_code_chunks_scope_path_index",
        ),
    )
    op.create_index(
        "ix_project_code_chunks_scope_model",
        "project_code_chunks",
        ["user_id", "project_id", "embedding_model"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_code_chunks_scope_model", table_name="project_code_chunks")
    op.drop_table("project_code_chunks")
