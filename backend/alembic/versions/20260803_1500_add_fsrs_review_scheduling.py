"""add replayable FSRS review scheduling

Revision ID: 20260803_1500
Revises: 20260802_1400
Create Date: 2026-08-03
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260803_1500"
down_revision: str | Sequence[str] | None = "20260802_1400"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"


def upgrade() -> None:
    op.create_table(
        "review_parameter_set",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.parameter-set.v1",
            nullable=False,
        ),
        sa.Column("parameter_key", sa.String(length=96), nullable=False),
        sa.Column("algorithm_version", sa.String(length=64), nullable=False),
        sa.Column("py_fsrs_version", sa.String(length=32), nullable=False),
        sa.Column("weights", sa.JSON(), nullable=False),
        sa.Column("desired_retention", sa.Float(), nullable=False),
        sa.Column("learning_steps_seconds", sa.JSON(), nullable=False),
        sa.Column("relearning_steps_seconds", sa.JSON(), nullable=False),
        sa.Column("maximum_interval_days", sa.Integer(), nullable=False),
        sa.Column("enable_fuzzing", sa.Boolean(), nullable=False),
        sa.Column("timezone_name", sa.String(length=32), nullable=False),
        sa.Column("optimization_status", sa.String(length=32), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "desired_retention > 0 AND desired_retention < 1",
            name="ck_review_parameter_set_retention",
        ),
        sa.CheckConstraint(
            sa.column("enable_fuzzing").in_([sa.false(), sa.true()]),
            name="ck_review_parameter_set_fuzzing",
        ),
        sa.CheckConstraint(
            "optimization_status IN ('default_unoptimized')",
            name="ck_review_parameter_set_optimization",
        ),
        sa.CheckConstraint(
            "timezone_name = 'UTC'", name="ck_review_parameter_set_timezone"
        ),
        sa.CheckConstraint(
            "length(input_sha256) = 64", name="ck_review_parameter_set_hash"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("parameter_key", name="uq_review_parameter_set_key"),
    )

    op.create_table(
        "review_card",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.card.v1",
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("parameter_set_id", sa.Integer(), nullable=False),
        sa.Column("source_question_mapping_id", sa.Integer(), nullable=False),
        sa.Column("source_course_test_item_id", sa.Integer(), nullable=False),
        sa.Column("source_contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("blocked_reason_code", sa.String(length=128), nullable=True),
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
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_review_card_scope"),
        sa.CheckConstraint(
            "status IN ('active', 'blocked')", name="ck_review_card_status"
        ),
        sa.CheckConstraint(
            "length(source_contract_sha256) = 64", name="ck_review_card_source_hash"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parameter_set_id"], ["review_parameter_set.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_question_mapping_id"],
            ["question_knowledge_point_mapping.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_course_test_item_id"], ["course_test_item.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "course_id",
            "knowledge_point_id",
            "data_scope",
            name="uq_review_card_user_course_point_scope",
        ),
    )
    for column in (
        "user_id",
        "course_id",
        "knowledge_point_id",
        "parameter_set_id",
        "source_question_mapping_id",
        "source_course_test_item_id",
    ):
        op.create_index(f"ix_review_card_{column}", "review_card", [column], unique=False)
    op.create_index(
        "ix_review_card_user_course_scope_status",
        "review_card",
        ["user_id", "course_id", "data_scope", "status"],
        unique=False,
    )

    op.create_table(
        "review_session",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.session.v1",
            nullable=False,
        ),
        sa.Column("review_card_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("source_question_mapping_id", sa.Integer(), nullable=False),
        sa.Column("source_course_test_item_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("hint_used", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("attempt_receipts", sa.JSON(), nullable=False),
        sa.Column("completed_rating", sa.String(length=16), nullable=True),
        sa.Column("completion_reason_code", sa.String(length=128), nullable=True),
        sa.Column("result_payload", sa.JSON(none_as_null=True), nullable=True),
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
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_review_session_scope"),
        sa.CheckConstraint(
            "status IN ('open', 'completed', 'expired', 'abandoned')",
            name="ck_review_session_status",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND attempt_count <= 2", name="ck_review_session_attempts"
        ),
        sa.CheckConstraint(
            "length(trim(idempotency_key)) >= 1", name="ck_review_session_key"
        ),
        sa.ForeignKeyConstraint(["review_card_id"], ["review_card.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_question_mapping_id"],
            ["question_knowledge_point_mapping.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_course_test_item_id"], ["course_test_item.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_review_session_user_key"),
    )
    for column in (
        "review_card_id",
        "user_id",
        "source_question_mapping_id",
        "source_course_test_item_id",
    ):
        op.create_index(f"ix_review_session_{column}", "review_session", [column], unique=False)
    op.create_index(
        "ix_review_session_user_card_status",
        "review_session",
        ["user_id", "review_card_id", "status"],
        unique=False,
    )

    op.create_table(
        "review_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.log.v1",
            nullable=False,
        ),
        sa.Column("review_card_id", sa.Integer(), nullable=False),
        sa.Column("review_session_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("parameter_set_id", sa.Integer(), nullable=False),
        sa.Column("source_question_mapping_id", sa.Integer(), nullable=False),
        sa.Column("source_contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("stable_event_key", sa.String(length=160), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rating", sa.String(length=16), nullable=True),
        sa.Column("is_correct", sa.Boolean(), nullable=True),
        sa.Column("hint_used", sa.Boolean(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("qualification_status", sa.String(length=32), nullable=False),
        sa.Column("qualification_reason_code", sa.String(length=128), nullable=False),
        sa.Column("retrievability_at_review", sa.Float(), nullable=True),
        sa.Column("prior_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resulting_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fsrs_log_payload", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_review_log_scope"),
        sa.CheckConstraint(
            "qualification_status IN ('eligible', 'observation_only')",
            name="ck_review_log_qualification",
        ),
        sa.CheckConstraint(
            "rating IS NULL OR rating IN ('Again', 'Hard', 'Good', 'Easy')",
            name="ck_review_log_rating",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND attempt_count <= 2", name="ck_review_log_attempts"
        ),
        sa.CheckConstraint("length(input_sha256) = 64", name="ck_review_log_hash"),
        sa.ForeignKeyConstraint(["review_card_id"], ["review_card.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["review_session_id"], ["review_session.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parameter_set_id"], ["review_parameter_set.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_question_mapping_id"],
            ["question_knowledge_point_mapping.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("stable_event_key", name="uq_review_log_event_key"),
        sa.UniqueConstraint("review_session_id", name="uq_review_log_session"),
    )
    for column in (
        "review_card_id",
        "review_session_id",
        "user_id",
        "course_id",
        "knowledge_point_id",
        "parameter_set_id",
        "source_question_mapping_id",
    ):
        op.create_index(f"ix_review_log_{column}", "review_log", [column], unique=False)
    op.create_index(
        "ix_review_log_card_time_key",
        "review_log",
        ["review_card_id", "reviewed_at", "stable_event_key"],
        unique=False,
    )
    op.create_index(
        "ix_review_log_user_course_scope_time",
        "review_log",
        ["user_id", "course_id", "data_scope", "reviewed_at"],
        unique=False,
    )

    op.create_table(
        "review_projection_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.projection.v1",
            nullable=False,
        ),
        sa.Column("run_key", sa.String(length=160), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("parameter_set_id", sa.Integer(), nullable=False),
        sa.Column("algorithm_version", sa.String(length=64), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("event_cutoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("failure_reason_code", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_review_projection_run_scope"),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_review_projection_run_status"
        ),
        sa.CheckConstraint(
            "length(input_sha256) = 64", name="ck_review_projection_run_hash"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parameter_set_id"], ["review_parameter_set.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key", name="uq_review_projection_run_key"),
    )
    for column in ("user_id", "course_id", "parameter_set_id"):
        op.create_index(
            f"ix_review_projection_run_{column}",
            "review_projection_run",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_review_projection_run_user_course_scope_created",
        "review_projection_run",
        ["user_id", "course_id", "data_scope", "created_at"],
        unique=False,
    )

    op.create_table(
        "review_schedule_snapshot",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="review.snapshot.v1",
            nullable=False,
        ),
        sa.Column("projection_run_id", sa.Integer(), nullable=False),
        sa.Column("review_card_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("parameter_set_id", sa.Integer(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fsrs_card_payload", sa.JSON(), nullable=False),
        sa.Column("fsrs_state", sa.String(length=16), nullable=False),
        sa.Column("fsrs_step", sa.Integer(), nullable=True),
        sa.Column("difficulty", sa.Float(), nullable=True),
        sa.Column("stability", sa.Float(), nullable=True),
        sa.Column("retrievability", sa.Float(), nullable=True),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_review_log_id", sa.Integer(), nullable=True),
        sa.Column("source_qualification_status", sa.String(length=32), nullable=False),
        sa.Column("source_reason_code", sa.String(length=128), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fsrs_state IN ('Learning', 'Review', 'Relearning')",
            name="ck_review_snapshot_state",
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_review_snapshot_scope"),
        sa.CheckConstraint(
            "retrievability IS NULL OR (retrievability >= 0 AND retrievability <= 1)",
            name="ck_review_snapshot_retrievability",
        ),
        sa.CheckConstraint("length(input_sha256) = 64", name="ck_review_snapshot_hash"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["review_projection_run.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["review_card_id"], ["review_card.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parameter_set_id"], ["review_parameter_set.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["last_review_log_id"], ["review_log.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "projection_run_id", "review_card_id", name="uq_review_snapshot_run_card"
        ),
    )
    for column in (
        "projection_run_id",
        "review_card_id",
        "user_id",
        "course_id",
        "knowledge_point_id",
        "parameter_set_id",
        "last_review_log_id",
    ):
        op.create_index(
            f"ix_review_schedule_snapshot_{column}",
            "review_schedule_snapshot",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_review_schedule_snapshot_card_as_of",
        "review_schedule_snapshot",
        ["review_card_id", "as_of"],
        unique=False,
    )
    op.create_index(
        "ix_review_schedule_snapshot_user_course_scope_due",
        "review_schedule_snapshot",
        ["user_id", "course_id", "data_scope", "next_due_at"],
        unique=False,
    )

    if op.get_bind().dialect.name == "sqlite":
        _create_sqlite_scope_integrity_triggers()
        _create_sqlite_immutability_triggers()
        _create_sqlite_review_card_identity_trigger()
        _create_sqlite_review_session_identity_trigger()


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _drop_sqlite_review_session_identity_trigger()
        _drop_sqlite_review_card_identity_trigger()
        _drop_sqlite_immutability_triggers()
        _drop_sqlite_scope_integrity_triggers()

    _drop_indexes(
        "review_schedule_snapshot",
        (
            "ix_review_schedule_snapshot_user_course_scope_due",
            "ix_review_schedule_snapshot_card_as_of",
            "ix_review_schedule_snapshot_last_review_log_id",
            "ix_review_schedule_snapshot_parameter_set_id",
            "ix_review_schedule_snapshot_knowledge_point_id",
            "ix_review_schedule_snapshot_course_id",
            "ix_review_schedule_snapshot_user_id",
            "ix_review_schedule_snapshot_review_card_id",
            "ix_review_schedule_snapshot_projection_run_id",
        ),
    )
    op.drop_table("review_schedule_snapshot")

    _drop_indexes(
        "review_projection_run",
        (
            "ix_review_projection_run_user_course_scope_created",
            "ix_review_projection_run_parameter_set_id",
            "ix_review_projection_run_course_id",
            "ix_review_projection_run_user_id",
        ),
    )
    op.drop_table("review_projection_run")

    _drop_indexes(
        "review_log",
        (
            "ix_review_log_user_course_scope_time",
            "ix_review_log_card_time_key",
            "ix_review_log_source_question_mapping_id",
            "ix_review_log_parameter_set_id",
            "ix_review_log_knowledge_point_id",
            "ix_review_log_course_id",
            "ix_review_log_user_id",
            "ix_review_log_review_session_id",
            "ix_review_log_review_card_id",
        ),
    )
    op.drop_table("review_log")

    _drop_indexes(
        "review_session",
        (
            "ix_review_session_user_card_status",
            "ix_review_session_source_course_test_item_id",
            "ix_review_session_source_question_mapping_id",
            "ix_review_session_user_id",
            "ix_review_session_review_card_id",
        ),
    )
    op.drop_table("review_session")

    _drop_indexes(
        "review_card",
        (
            "ix_review_card_user_course_scope_status",
            "ix_review_card_source_course_test_item_id",
            "ix_review_card_source_question_mapping_id",
            "ix_review_card_parameter_set_id",
            "ix_review_card_knowledge_point_id",
            "ix_review_card_course_id",
            "ix_review_card_user_id",
        ),
    )
    op.drop_table("review_card")
    op.drop_table("review_parameter_set")


def _drop_indexes(table_name: str, names: tuple[str, ...]) -> None:
    for name in names:
        op.drop_index(name, table_name=table_name)


def _create_sqlite_immutability_triggers() -> None:
    for table_name in (
        "review_parameter_set",
        "review_log",
        "review_projection_run",
        "review_schedule_snapshot",
    ):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )


def _create_sqlite_review_card_identity_trigger() -> None:
    """Allow card availability updates, but never rewrite its source binding."""

    op.execute(
        """
        CREATE TRIGGER trg_review_card_identity_no_update
        BEFORE UPDATE OF
          contract_version,
          user_id,
          course_id,
          knowledge_point_id,
          data_scope,
          parameter_set_id,
          source_question_mapping_id,
          source_course_test_item_id,
          source_contract_sha256,
          created_at
        ON review_card
        WHEN NEW.contract_version IS NOT OLD.contract_version
          OR NEW.user_id IS NOT OLD.user_id
          OR NEW.course_id IS NOT OLD.course_id
          OR NEW.knowledge_point_id IS NOT OLD.knowledge_point_id
          OR NEW.data_scope IS NOT OLD.data_scope
          OR NEW.parameter_set_id IS NOT OLD.parameter_set_id
          OR NEW.source_question_mapping_id IS NOT OLD.source_question_mapping_id
          OR NEW.source_course_test_item_id IS NOT OLD.source_course_test_item_id
          OR NEW.source_contract_sha256 IS NOT OLD.source_contract_sha256
          OR NEW.created_at IS NOT OLD.created_at
        BEGIN
          SELECT RAISE(ABORT, 'review card source identity is immutable');
        END
        """
    )


def _drop_sqlite_review_card_identity_trigger() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_review_card_identity_no_update")


def _create_sqlite_review_session_identity_trigger() -> None:
    """Keep a session's source binding and server-issued lifetime immutable."""

    op.execute(
        """
        CREATE TRIGGER trg_review_session_identity_no_update
        BEFORE UPDATE OF
          contract_version,
          review_card_id,
          user_id,
          course_id,
          data_scope,
          source_question_mapping_id,
          source_course_test_item_id,
          idempotency_key,
          opened_at,
          expires_at,
          created_at
        ON review_session
        WHEN NEW.contract_version IS NOT OLD.contract_version
          OR NEW.review_card_id IS NOT OLD.review_card_id
          OR NEW.user_id IS NOT OLD.user_id
          OR NEW.course_id IS NOT OLD.course_id
          OR NEW.data_scope IS NOT OLD.data_scope
          OR NEW.source_question_mapping_id IS NOT OLD.source_question_mapping_id
          OR NEW.source_course_test_item_id IS NOT OLD.source_course_test_item_id
          OR NEW.idempotency_key IS NOT OLD.idempotency_key
          OR NEW.opened_at IS NOT OLD.opened_at
          OR NEW.expires_at IS NOT OLD.expires_at
          OR NEW.created_at IS NOT OLD.created_at
        BEGIN
          SELECT RAISE(ABORT, 'review session identity is immutable');
        END
        """
    )


def _drop_sqlite_review_session_identity_trigger() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_review_session_identity_no_update")


def _create_sqlite_scope_integrity_triggers() -> None:
    statements = {
        "trg_review_card_scope_guard": """
            CREATE TRIGGER trg_review_card_scope_guard
            BEFORE INSERT ON review_card
            WHEN NOT EXISTS (
              SELECT 1
              FROM user_course membership
              JOIN question_knowledge_point_mapping mapping
                ON mapping.id = NEW.source_question_mapping_id
              JOIN course_test_item item ON item.id = NEW.source_course_test_item_id
              JOIN knowledge_point point ON point.id = NEW.knowledge_point_id
              WHERE membership.user_id = NEW.user_id
                AND membership.course_id = NEW.course_id
                AND mapping.course_id = NEW.course_id
                AND mapping.course_test_item_id = item.id
                AND mapping.knowledge_point_id = point.id
                AND mapping.data_scope = NEW.data_scope
                AND point.data_scope = NEW.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'review card scope mismatch');
            END
        """,
        "trg_review_session_scope_guard": """
            CREATE TRIGGER trg_review_session_scope_guard
            BEFORE INSERT ON review_session
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_card card
              WHERE card.id = NEW.review_card_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.data_scope = NEW.data_scope
                AND card.source_question_mapping_id = NEW.source_question_mapping_id
                AND card.source_course_test_item_id = NEW.source_course_test_item_id
            )
            BEGIN
              SELECT RAISE(ABORT, 'review session scope mismatch');
            END
        """,
        "trg_review_log_scope_guard": """
            CREATE TRIGGER trg_review_log_scope_guard
            BEFORE INSERT ON review_log
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_card card
              WHERE card.id = NEW.review_card_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.knowledge_point_id = NEW.knowledge_point_id
                AND card.data_scope = NEW.data_scope
                AND card.parameter_set_id = NEW.parameter_set_id
                AND card.source_question_mapping_id = NEW.source_question_mapping_id
            )
            OR (
              NEW.review_session_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM review_session session
                WHERE session.id = NEW.review_session_id
                  AND session.review_card_id = NEW.review_card_id
                  AND session.user_id = NEW.user_id
                  AND session.course_id = NEW.course_id
                  AND session.data_scope = NEW.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'review log scope mismatch');
            END
        """,
        "trg_review_projection_run_scope_guard": """
            CREATE TRIGGER trg_review_projection_run_scope_guard
            BEFORE INSERT ON review_projection_run
            WHEN NOT EXISTS (
              SELECT 1 FROM user_course membership
              WHERE membership.user_id = NEW.user_id
                AND membership.course_id = NEW.course_id
            )
            BEGIN
              SELECT RAISE(ABORT, 'review projection scope mismatch');
            END
        """,
        "trg_review_schedule_snapshot_scope_guard": """
            CREATE TRIGGER trg_review_schedule_snapshot_scope_guard
            BEFORE INSERT ON review_schedule_snapshot
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_projection_run run
              JOIN review_card card ON card.id = NEW.review_card_id
              WHERE run.id = NEW.projection_run_id
                AND run.user_id = NEW.user_id
                AND run.course_id = NEW.course_id
                AND run.data_scope = NEW.data_scope
                AND run.parameter_set_id = NEW.parameter_set_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.knowledge_point_id = NEW.knowledge_point_id
                AND card.data_scope = NEW.data_scope
                AND card.parameter_set_id = NEW.parameter_set_id
            )
            OR (
              NEW.last_review_log_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM review_log log
                WHERE log.id = NEW.last_review_log_id
                  AND log.review_card_id = NEW.review_card_id
                  AND log.user_id = NEW.user_id
                  AND log.course_id = NEW.course_id
                  AND log.data_scope = NEW.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'review snapshot scope mismatch');
            END
        """,
    }
    for statement in statements.values():
        op.execute(statement)


def _drop_sqlite_scope_integrity_triggers() -> None:
    for trigger_name in (
        "trg_review_schedule_snapshot_scope_guard",
        "trg_review_projection_run_scope_guard",
        "trg_review_log_scope_guard",
        "trg_review_session_scope_guard",
        "trg_review_card_scope_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")


def _drop_sqlite_immutability_triggers() -> None:
    for table_name in (
        "review_schedule_snapshot",
        "review_projection_run",
        "review_log",
        "review_parameter_set",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_delete")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_update")
