"""add persistent generation runtime

Revision ID: 20260730_1100
Revises: 20260726_1000
Create Date: 2026-07-30
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260730_1100"
down_revision: str | Sequence[str] | None = "20260726_1000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "generation_task",
        sa.Column("runtime_contract_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("worker_owner", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column(
            "lease_epoch",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "generation_task",
        sa.Column("lease_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column(
            "provider_request_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "generation_task",
        sa.Column("provider_request_limit", sa.Integer(), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column(
            "model_repair_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "generation_task",
        sa.Column("model_repair_limit", sa.Integer(), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "generation_task",
        sa.Column(
            "recovery_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "generation_task",
        sa.Column("safe_failure_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "generation_task",
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_generation_task_user_idempotency_key",
        "generation_task",
        ["user_id", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_generation_task_lease_expires_at",
        "generation_task",
        ["lease_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_generation_task_deadline_at",
        "generation_task",
        ["deadline_at"],
        unique=False,
    )

    op.create_table(
        "generation_task_checkpoint",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("stage_code", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column(
            "context_payload",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "evidence_trace_payload",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("compressed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["task_id"], ["generation_task.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "task_id",
            "stage_code",
            name="uq_generation_task_checkpoint_stage",
        ),
    )
    op.create_index(
        op.f("ix_generation_task_checkpoint_task_id"),
        "generation_task_checkpoint",
        ["task_id"],
        unique=False,
    )

    op.create_table(
        "generation_task_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("stage_code", sa.String(length=64), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("lease_epoch", sa.Integer(), nullable=True),
        sa.Column(
            "public_metadata",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["task_id"], ["generation_task.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_generation_task_event_event_type"),
        "generation_task_event",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_generation_task_event_task_id"),
        "generation_task_event",
        ["task_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_generation_task_event_task_id"),
        table_name="generation_task_event",
    )
    op.drop_index(
        op.f("ix_generation_task_event_event_type"),
        table_name="generation_task_event",
    )
    op.drop_table("generation_task_event")
    op.drop_index(
        op.f("ix_generation_task_checkpoint_task_id"),
        table_name="generation_task_checkpoint",
    )
    op.drop_table("generation_task_checkpoint")

    op.drop_index("ix_generation_task_deadline_at", table_name="generation_task")
    op.drop_index(
        "ix_generation_task_lease_expires_at",
        table_name="generation_task",
    )
    op.drop_index(
        "uq_generation_task_user_idempotency_key",
        table_name="generation_task",
    )
    for column_name in (
        "terminal_at",
        "safe_failure_code",
        "recovery_count",
        "attempt_count",
        "model_repair_limit",
        "model_repair_count",
        "provider_request_limit",
        "provider_request_count",
        "deadline_at",
        "heartbeat_at",
        "lease_expires_at",
        "lease_token",
        "lease_epoch",
        "worker_owner",
        "request_fingerprint",
        "idempotency_key",
        "runtime_contract_version",
    ):
        op.drop_column("generation_task", column_name)
