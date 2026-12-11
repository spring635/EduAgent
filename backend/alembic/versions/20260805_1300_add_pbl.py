"""add stage 14C pbl tables

Revision ID: 20260805_1300
Revises: 20260805_1200
Create Date: 2026-08-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260805_1300"
down_revision: str | None = "20260805_1200"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pbl_template",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("milestone_schema", sa.JSON(), nullable=False),
        sa.Column("tool_whitelist", sa.JSON(), nullable=False),
        sa.Column("ruleset_version", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "data_scope",
            sa.String(length=16),
            server_default="demo",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'retired')",
            name="ck_pbl_template_status",
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("template_id", name="uq_pbl_template_id"),
    )
    op.create_index("ix_pbl_template_course_id", "pbl_template", ["course_id"])

    op.create_table(
        "pbl_session",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_uuid", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("template_id", sa.Integer(), nullable=False),
        sa.Column(
            "milestone_index",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="not_started",
            nullable=False,
        ),
        sa.Column(
            "data_scope",
            sa.String(length=16),
            server_default="demo",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('not_started', 'in_progress', 'completed', 'abandoned')",
            name="ck_pbl_session_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["template_id"], ["pbl_template.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_uuid", name="uq_pbl_session_uuid"),
    )
    op.create_index(
        "ix_pbl_session_user", "pbl_session", ["user_id", "template_id"]
    )

    op.create_table(
        "pbl_submission",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("microtask_key", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["pbl_session.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "session_id",
            "microtask_key",
            name="uq_pbl_submission_microtask",
        ),
    )
    op.create_index("ix_pbl_submission_session_id", "pbl_submission", ["session_id"])

    op.create_table(
        "pbl_evaluation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column(
            "evaluator",
            sa.String(length=16),
            server_default="rule",
            nullable=False,
        ),
        sa.Column("score", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_score", sa.Integer(), server_default="0", nullable=False),
        sa.Column("passed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("criteria", sa.JSON(), nullable=False),
        sa.Column(
            "evaluated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "evaluator IN ('rule', 'mock')",
            name="ck_pbl_evaluation_evaluator",
        ),
        sa.CheckConstraint("score >= 0", name="ck_pbl_evaluation_score"),
        sa.ForeignKeyConstraint(
            ["submission_id"], ["pbl_submission.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", name="uq_pbl_evaluation_submission"),
    )
    op.create_index(
        "ix_pbl_evaluation_submission_id", "pbl_evaluation", ["submission_id"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pbl_evaluation_submission_id", table_name="pbl_evaluation"
    )
    op.drop_table("pbl_evaluation")
    op.drop_index("ix_pbl_submission_session_id", table_name="pbl_submission")
    op.drop_table("pbl_submission")
    op.drop_index("ix_pbl_session_user", table_name="pbl_session")
    op.drop_table("pbl_session")
    op.drop_index("ix_pbl_template_course_id", table_name="pbl_template")
    op.drop_table("pbl_template")
