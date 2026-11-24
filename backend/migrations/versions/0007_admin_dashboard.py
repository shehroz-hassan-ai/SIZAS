"""Add persistent admin activity and session creation timestamps.

Revision ID: 0007_admin_dashboard
Revises: 0006_user_roles
Create Date: 2026-11-18
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0007_admin_dashboard"
down_revision: str | None = "0006_user_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "auth_sessions",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_auth_sessions_created_at", "auth_sessions", ["created_at"])
    op.create_table(
        "admin_audit_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "actor_user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=True),
        sa.Column("target_id", sa.String(length=36), nullable=True),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_admin_audit_events_actor_user_id",
        "admin_audit_events",
        ["actor_user_id"],
    )
    op.create_index(
        "ix_admin_audit_events_created_at",
        "admin_audit_events",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_table("admin_audit_events")
    op.drop_index("ix_auth_sessions_created_at", table_name="auth_sessions")
    op.drop_column("auth_sessions", "created_at")
