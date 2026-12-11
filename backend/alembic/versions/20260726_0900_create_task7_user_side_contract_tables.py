"""create task7 user side contract tables

Revision ID: 20260726_0900
Revises: 20260609_0801
Create Date: 2026-07-26 09:00:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260726_0900"
down_revision: str | Sequence[str] | None = "20260609_0801"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tutor_session",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "provider_request_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "effective_input_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "effective_output_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("effective_cost_micros", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=True),
        sa.Column("pricing_version", sa.String(length=64), nullable=True),
        sa.Column(
            "usage_complete",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_tutor_session_course_id"), "tutor_session", ["course_id"])
    op.create_index(
        op.f("ix_tutor_session_last_message_at"),
        "tutor_session",
        ["last_message_at"],
    )
    op.create_index(op.f("ix_tutor_session_status"), "tutor_session", ["status"])
    op.create_index(op.f("ix_tutor_session_user_id"), "tutor_session", ["user_id"])

    op.create_table(
        "tutor_message",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("answer_payload", sa.JSON(), nullable=True),
        sa.Column("request_id", sa.Integer(), nullable=True),
        sa.Column(
            "source",
            sa.String(length=32),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column(
            "execution_mode",
            sa.String(length=32),
            server_default="live",
            nullable=False,
        ),
        sa.Column(
            "fallback_used",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("safe_usage", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["tutor_session.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "sequence_no"),
    )
    op.create_index(op.f("ix_tutor_message_request_id"), "tutor_message", ["request_id"])
    op.create_index(op.f("ix_tutor_message_role"), "tutor_message", ["role"])
    op.create_index(op.f("ix_tutor_message_session_id"), "tutor_message", ["session_id"])
    op.create_index(op.f("ix_tutor_message_status"), "tutor_message", ["status"])

    op.create_table(
        "tutor_request",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("client_request_id", sa.String(length=128), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("user_message_id", sa.Integer(), nullable=True),
        sa.Column("assistant_message_id", sa.Integer(), nullable=True),
        sa.Column("retry_of_message_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=64),
            server_default="reserved",
            nullable=False,
        ),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column(
            "replay_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["tutor_session.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_message_id"],
            ["tutor_message.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["tutor_message.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_message_id"],
            ["tutor_message.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "course_id", "client_request_id"),
    )
    op.create_index(
        op.f("ix_tutor_request_assistant_message_id"),
        "tutor_request",
        ["assistant_message_id"],
    )
    op.create_index(op.f("ix_tutor_request_course_id"), "tutor_request", ["course_id"])
    op.create_index(
        op.f("ix_tutor_request_lease_expires_at"),
        "tutor_request",
        ["lease_expires_at"],
    )
    op.create_index(
        op.f("ix_tutor_request_retry_of_message_id"),
        "tutor_request",
        ["retry_of_message_id"],
    )
    op.create_index(op.f("ix_tutor_request_session_id"), "tutor_request", ["session_id"])
    op.create_index(op.f("ix_tutor_request_status"), "tutor_request", ["status"])
    op.create_index(op.f("ix_tutor_request_user_id"), "tutor_request", ["user_id"])
    op.create_index(
        op.f("ix_tutor_request_user_message_id"),
        "tutor_request",
        ["user_message_id"],
    )

    op.create_table(
        "tutor_provider_dispatch",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("dispatch_kind", sa.String(length=32), nullable=False),
        sa.Column("reservation_status", sa.String(length=32), nullable=False),
        sa.Column("active_slot_key", sa.String(length=128), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("pricing_version", sa.String(length=64), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=True),
        sa.Column("reserved_input_tokens", sa.Integer(), nullable=True),
        sa.Column("reserved_output_tokens", sa.Integer(), nullable=True),
        sa.Column("reserved_cost_micros", sa.BigInteger(), nullable=True),
        sa.Column("actual_input_tokens", sa.Integer(), nullable=True),
        sa.Column("actual_output_tokens", sa.Integer(), nullable=True),
        sa.Column("actual_cost_micros", sa.BigInteger(), nullable=True),
        sa.Column(
            "effective_input_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "effective_output_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("effective_cost_micros", sa.BigInteger(), nullable=True),
        sa.Column(
            "usage_complete",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "timeout_seconds",
            sa.Integer(),
            server_default="60",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("finish_reason", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("request_sha256", sa.String(length=64), nullable=True),
        sa.Column("grounding_context_sha256", sa.String(length=64), nullable=True),
        sa.Column("response_sha256", sa.String(length=64), nullable=True),
        sa.Column("lease_token", sa.String(length=128), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["tutor_request.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["tutor_session.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id", "attempt_no"),
    )
    op.create_index(
        "uq_tutor_provider_dispatch_active_slot",
        "tutor_provider_dispatch",
        ["active_slot_key"],
        unique=True,
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_course_id"),
        "tutor_provider_dispatch",
        ["course_id"],
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_lease_expires_at"),
        "tutor_provider_dispatch",
        ["lease_expires_at"],
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_request_id"),
        "tutor_provider_dispatch",
        ["request_id"],
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_reservation_status"),
        "tutor_provider_dispatch",
        ["reservation_status"],
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_session_id"),
        "tutor_provider_dispatch",
        ["session_id"],
    )
    op.create_index(
        op.f("ix_tutor_provider_dispatch_user_id"),
        "tutor_provider_dispatch",
        ["user_id"],
    )

    op.create_table(
        "tutor_grounding_receipt",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.Integer(), nullable=False),
        sa.Column("assistant_message_id", sa.Integer(), nullable=True),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("receipt_payload", sa.JSON(), nullable=False),
        sa.Column("receipt_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["tutor_message.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["tutor_request.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id"),
    )
    op.create_index(
        op.f("ix_tutor_grounding_receipt_assistant_message_id"),
        "tutor_grounding_receipt",
        ["assistant_message_id"],
    )
    op.create_index(
        op.f("ix_tutor_grounding_receipt_receipt_sha256"),
        "tutor_grounding_receipt",
        ["receipt_sha256"],
    )
    op.create_index(
        op.f("ix_tutor_grounding_receipt_request_id"),
        "tutor_grounding_receipt",
        ["request_id"],
    )

    op.create_table(
        "learning_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("source_entity_type", sa.String(length=64), nullable=True),
        sa.Column("source_entity_id", sa.String(length=128), nullable=True),
        sa.Column("source_event_id", sa.Integer(), nullable=True),
        sa.Column("action_request_id", sa.Integer(), nullable=True),
        sa.Column("tutor_session_id", sa.Integer(), nullable=True),
        sa.Column("tutor_message_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("evidence_payload", sa.JSON(), nullable=False),
        sa.Column("event_payload", sa.JSON(), nullable=False),
        sa.Column(
            "source",
            sa.String(length=32),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column(
            "execution_mode",
            sa.String(length=32),
            server_default="live",
            nullable=False,
        ),
        sa.Column(
            "fallback_used",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["source_event_id"],
            ["learning_event.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_message_id"],
            ["tutor_message.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_session_id"],
            ["tutor_session.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "event_type", "idempotency_key"),
    )
    op.create_index(
        op.f("ix_learning_event_action_request_id"),
        "learning_event",
        ["action_request_id"],
    )
    op.create_index(op.f("ix_learning_event_course_id"), "learning_event", ["course_id"])
    op.create_index(op.f("ix_learning_event_event_type"), "learning_event", ["event_type"])
    op.create_index(
        op.f("ix_learning_event_source_event_id"),
        "learning_event",
        ["source_event_id"],
    )
    op.create_index(
        op.f("ix_learning_event_tutor_message_id"),
        "learning_event",
        ["tutor_message_id"],
    )
    op.create_index(
        op.f("ix_learning_event_tutor_session_id"),
        "learning_event",
        ["tutor_session_id"],
    )
    op.create_index(op.f("ix_learning_event_user_id"), "learning_event", ["user_id"])

    op.create_table(
        "learner_weak_point",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_key", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("measurement_status", sa.String(length=32), nullable=False),
        sa.Column(
            "observation_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("first_event_id", sa.Integer(), nullable=True),
        sa.Column("latest_event_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["first_event_id"],
            ["learning_event.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["latest_event_id"],
            ["learning_event.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "course_id", "knowledge_key"),
    )
    op.create_index(
        op.f("ix_learner_weak_point_course_id"),
        "learner_weak_point",
        ["course_id"],
    )
    op.create_index(
        op.f("ix_learner_weak_point_first_event_id"),
        "learner_weak_point",
        ["first_event_id"],
    )
    op.create_index(
        op.f("ix_learner_weak_point_latest_event_id"),
        "learner_weak_point",
        ["latest_event_id"],
    )
    op.create_index(
        op.f("ix_learner_weak_point_status"),
        "learner_weak_point",
        ["status"],
    )
    op.create_index(
        op.f("ix_learner_weak_point_user_id"),
        "learner_weak_point",
        ["user_id"],
    )

    op.create_table(
        "learning_recommendation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("recommendation_type", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source_event_id", sa.Integer(), nullable=False),
        sa.Column("evidence_payload", sa.JSON(), nullable=False),
        sa.Column("action_payload", sa.JSON(), nullable=False),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ignored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_event_id"],
            ["learning_event.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_learning_recommendation_course_id"),
        "learning_recommendation",
        ["course_id"],
    )
    op.create_index(
        op.f("ix_learning_recommendation_recommendation_type"),
        "learning_recommendation",
        ["recommendation_type"],
    )
    op.create_index(
        op.f("ix_learning_recommendation_source_event_id"),
        "learning_recommendation",
        ["source_event_id"],
    )
    op.create_index(
        op.f("ix_learning_recommendation_status"),
        "learning_recommendation",
        ["status"],
    )
    op.create_index(
        op.f("ix_learning_recommendation_user_id"),
        "learning_recommendation",
        ["user_id"],
    )

    op.create_table(
        "recommendation_action_request",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("recommendation_id", sa.Integer(), nullable=False),
        sa.Column("client_request_id", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("expected_version", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="running",
            nullable=False,
        ),
        sa.Column("resulting_version", sa.Integer(), nullable=True),
        sa.Column("primary_event_id", sa.Integer(), nullable=True),
        sa.Column("derived_event_ids", sa.JSON(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["primary_event_id"],
            ["learning_event.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["recommendation_id"],
            ["learning_recommendation.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "recommendation_id", "client_request_id"),
    )
    op.create_index(
        op.f("ix_recommendation_action_request_primary_event_id"),
        "recommendation_action_request",
        ["primary_event_id"],
    )
    op.create_index(
        op.f("ix_recommendation_action_request_recommendation_id"),
        "recommendation_action_request",
        ["recommendation_id"],
    )
    op.create_index(
        op.f("ix_recommendation_action_request_user_id"),
        "recommendation_action_request",
        ["user_id"],
    )

    op.create_table(
        "learning_note",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.String(length=128), nullable=True),
        sa.Column("slide_no", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_learning_note_chapter_id"), "learning_note", ["chapter_id"])
    op.create_index(op.f("ix_learning_note_course_id"), "learning_note", ["course_id"])
    op.create_index(op.f("ix_learning_note_user_id"), "learning_note", ["user_id"])

    op.create_table(
        "wrong_answer_state",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("test_submission_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="unreviewed",
            nullable=False,
        ),
        sa.Column("user_note", sa.Text(), nullable=True),
        sa.Column("last_reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["test_submission_id"],
            ["test_submission.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "test_submission_id", "item_id"),
    )
    op.create_index(
        op.f("ix_wrong_answer_state_status"),
        "wrong_answer_state",
        ["status"],
    )
    op.create_index(
        op.f("ix_wrong_answer_state_test_submission_id"),
        "wrong_answer_state",
        ["test_submission_id"],
    )
    op.create_index(
        op.f("ix_wrong_answer_state_user_id"),
        "wrong_answer_state",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_wrong_answer_state_user_id"), table_name="wrong_answer_state")
    op.drop_index(
        op.f("ix_wrong_answer_state_test_submission_id"),
        table_name="wrong_answer_state",
    )
    op.drop_index(op.f("ix_wrong_answer_state_status"), table_name="wrong_answer_state")
    op.drop_table("wrong_answer_state")

    op.drop_index(op.f("ix_learning_note_user_id"), table_name="learning_note")
    op.drop_index(op.f("ix_learning_note_course_id"), table_name="learning_note")
    op.drop_index(op.f("ix_learning_note_chapter_id"), table_name="learning_note")
    op.drop_table("learning_note")

    op.drop_index(
        op.f("ix_recommendation_action_request_user_id"),
        table_name="recommendation_action_request",
    )
    op.drop_index(
        op.f("ix_recommendation_action_request_recommendation_id"),
        table_name="recommendation_action_request",
    )
    op.drop_index(
        op.f("ix_recommendation_action_request_primary_event_id"),
        table_name="recommendation_action_request",
    )
    op.drop_table("recommendation_action_request")

    op.drop_index(
        op.f("ix_learning_recommendation_user_id"),
        table_name="learning_recommendation",
    )
    op.drop_index(
        op.f("ix_learning_recommendation_status"),
        table_name="learning_recommendation",
    )
    op.drop_index(
        op.f("ix_learning_recommendation_source_event_id"),
        table_name="learning_recommendation",
    )
    op.drop_index(
        op.f("ix_learning_recommendation_recommendation_type"),
        table_name="learning_recommendation",
    )
    op.drop_index(
        op.f("ix_learning_recommendation_course_id"),
        table_name="learning_recommendation",
    )
    op.drop_table("learning_recommendation")

    op.drop_index(
        op.f("ix_learner_weak_point_user_id"),
        table_name="learner_weak_point",
    )
    op.drop_index(
        op.f("ix_learner_weak_point_status"),
        table_name="learner_weak_point",
    )
    op.drop_index(
        op.f("ix_learner_weak_point_latest_event_id"),
        table_name="learner_weak_point",
    )
    op.drop_index(
        op.f("ix_learner_weak_point_first_event_id"),
        table_name="learner_weak_point",
    )
    op.drop_index(
        op.f("ix_learner_weak_point_course_id"),
        table_name="learner_weak_point",
    )
    op.drop_table("learner_weak_point")

    op.drop_index(op.f("ix_learning_event_user_id"), table_name="learning_event")
    op.drop_index(
        op.f("ix_learning_event_tutor_session_id"),
        table_name="learning_event",
    )
    op.drop_index(
        op.f("ix_learning_event_tutor_message_id"),
        table_name="learning_event",
    )
    op.drop_index(
        op.f("ix_learning_event_source_event_id"),
        table_name="learning_event",
    )
    op.drop_index(op.f("ix_learning_event_event_type"), table_name="learning_event")
    op.drop_index(op.f("ix_learning_event_course_id"), table_name="learning_event")
    op.drop_index(
        op.f("ix_learning_event_action_request_id"),
        table_name="learning_event",
    )
    op.drop_table("learning_event")

    op.drop_index(
        op.f("ix_tutor_grounding_receipt_request_id"),
        table_name="tutor_grounding_receipt",
    )
    op.drop_index(
        op.f("ix_tutor_grounding_receipt_receipt_sha256"),
        table_name="tutor_grounding_receipt",
    )
    op.drop_index(
        op.f("ix_tutor_grounding_receipt_assistant_message_id"),
        table_name="tutor_grounding_receipt",
    )
    op.drop_table("tutor_grounding_receipt")

    op.drop_index(
        op.f("ix_tutor_provider_dispatch_user_id"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        op.f("ix_tutor_provider_dispatch_session_id"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        op.f("ix_tutor_provider_dispatch_reservation_status"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        op.f("ix_tutor_provider_dispatch_request_id"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        op.f("ix_tutor_provider_dispatch_lease_expires_at"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        op.f("ix_tutor_provider_dispatch_course_id"),
        table_name="tutor_provider_dispatch",
    )
    op.drop_index(
        "uq_tutor_provider_dispatch_active_slot",
        table_name="tutor_provider_dispatch",
    )
    op.drop_table("tutor_provider_dispatch")

    op.drop_index(op.f("ix_tutor_request_user_message_id"), table_name="tutor_request")
    op.drop_index(op.f("ix_tutor_request_user_id"), table_name="tutor_request")
    op.drop_index(op.f("ix_tutor_request_status"), table_name="tutor_request")
    op.drop_index(op.f("ix_tutor_request_session_id"), table_name="tutor_request")
    op.drop_index(
        op.f("ix_tutor_request_retry_of_message_id"),
        table_name="tutor_request",
    )
    op.drop_index(
        op.f("ix_tutor_request_lease_expires_at"),
        table_name="tutor_request",
    )
    op.drop_index(op.f("ix_tutor_request_course_id"), table_name="tutor_request")
    op.drop_index(
        op.f("ix_tutor_request_assistant_message_id"),
        table_name="tutor_request",
    )
    op.drop_table("tutor_request")

    op.drop_index(op.f("ix_tutor_message_status"), table_name="tutor_message")
    op.drop_index(op.f("ix_tutor_message_session_id"), table_name="tutor_message")
    op.drop_index(op.f("ix_tutor_message_role"), table_name="tutor_message")
    op.drop_index(op.f("ix_tutor_message_request_id"), table_name="tutor_message")
    op.drop_table("tutor_message")

    op.drop_index(op.f("ix_tutor_session_user_id"), table_name="tutor_session")
    op.drop_index(op.f("ix_tutor_session_status"), table_name="tutor_session")
    op.drop_index(
        op.f("ix_tutor_session_last_message_at"),
        table_name="tutor_session",
    )
    op.drop_index(op.f("ix_tutor_session_course_id"), table_name="tutor_session")
    op.drop_table("tutor_session")
