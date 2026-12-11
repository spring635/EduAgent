"""add append-only admin audit log

Revision ID: 20260727_1100
Revises: 20260804_1910
Create Date: 2026-07-27 (adapted for stage12 baseline)
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260727_1100"
down_revision: str | None = "20260804_1910"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_audit_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("permission", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("result", sa.String(length=32), nullable=False),
        sa.Column("safe_error_code", sa.String(length=128), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column("masked_ip", sa.String(length=64), nullable=True),
        sa.Column("user_agent_summary", sa.String(length=128), nullable=True),
        sa.Column("user_agent_sha256", sa.String(length=64), nullable=True),
        sa.Column(
            "provider_called",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "logical_request_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "physical_request_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "cost_cny",
            sa.Numeric(precision=18, scale=6),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "rolled_back",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column(
            "safe_metadata_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("event_payload_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "logical_request_count >= 0",
            name="ck_admin_audit_log_logical_request_count_nonnegative",
        ),
        sa.CheckConstraint(
            "physical_request_count >= 0",
            name="ck_admin_audit_log_physical_request_count_nonnegative",
        ),
        sa.CheckConstraint(
            "cost_cny >= 0",
            name="ck_admin_audit_log_cost_cny_nonnegative",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_admin_audit_log_actor_user_id",
        "admin_audit_log",
        ["actor_user_id"],
    )
    op.create_index(
        "ix_admin_audit_log_created_at",
        "admin_audit_log",
        ["created_at"],
    )
    op.create_index(
        "ix_admin_audit_log_event_payload_sha256",
        "admin_audit_log",
        ["event_payload_sha256"],
    )


def downgrade() -> None:
    op.drop_index("ix_admin_audit_log_event_payload_sha256", "admin_audit_log")
    op.drop_index("ix_admin_audit_log_created_at", "admin_audit_log")
    op.drop_index("ix_admin_audit_log_actor_user_id", "admin_audit_log")
    op.drop_table("admin_audit_log")
