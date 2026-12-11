"""add stage 13 evaluation tracking tables

Revision ID: 20260805_1000
Revises: 20260727_1100
Create Date: 2026-08-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260805_1000"
down_revision: str | None = "20260727_1100"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "eval_dataset_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_version", sa.String(length=32), nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("personas", sa.JSON(), nullable=False),
        sa.Column("case_counts", sa.JSON(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "frozen_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "human_authored",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_eval_dataset_version_dataset_id",
        "eval_dataset_version",
        ["dataset_id"],
        unique=False,
    )
    op.create_table(
        "eval_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("dataset_version_id", sa.Integer(), nullable=False),
        sa.Column("split", sa.String(length=16), nullable=False),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("participant_authenticity", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("case_total", sa.Integer(), nullable=False),
        sa.Column("case_passed", sa.Integer(), nullable=False),
        sa.Column("case_failed", sa.Integer(), nullable=False),
        sa.Column("case_timeout", sa.Integer(), nullable=False),
        sa.Column("case_fallback", sa.Integer(), nullable=False),
        sa.Column("case_aborted", sa.Integer(), nullable=False),
        sa.Column("case_skipped", sa.Integer(), nullable=False),
        sa.Column("denominator", sa.Integer(), nullable=False),
        sa.Column("metrics_json", sa.JSON(), nullable=False),
        sa.Column("report_path", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column(
            "run_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["eval_dataset_version.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_eval_run_dataset_version_id",
        "eval_run",
        ["dataset_version_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_eval_run_dataset_version_id", table_name="eval_run")
    op.drop_table("eval_run")
    op.drop_index("ix_eval_dataset_version_dataset_id", table_name="eval_dataset_version")
    op.drop_table("eval_dataset_version")
