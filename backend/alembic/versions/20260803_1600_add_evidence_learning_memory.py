"""add consent-gated evidence learning memory

Revision ID: 20260803_1600
Revises: 20260803_1500
Create Date: 2026-08-03
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260803_1600"
down_revision: str | Sequence[str] | None = "20260803_1500"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
MEMORY_PURPOSE_CHECK = (
    "purpose IN ('scene_learning_memory', 'cross_scene_personalization')"
)
MEMORY_DECISION_CHECK = "decision IN ('granted', 'withdrawn')"
MEMORY_LAYER_CHECK = "layer IN ('L2', 'L3')"
MEMORY_PROVENANCE_CHECK = (
    "provenance_type IN ('observed', 'rule_derived', 'llm_inferred', 'user_confirmed')"
)
MEMORY_TOMBSTONE_REASON_CHECK = (
    "reason_code IN ('withdrawn_by_user', 'superseded_by_user', "
    "'consent_withdrawn', 'forget_all', 'source_deleted', "
    "'source_anonymized', 'source_invalidated')"
)


def upgrade() -> None:
    op.create_table(
        "memory_consent_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="memory.consent.v1",
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("purpose", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("stable_event_key", sa.String(length=160), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_memory_consent_event_scope"),
        sa.CheckConstraint(MEMORY_PURPOSE_CHECK, name="ck_memory_consent_event_purpose"),
        sa.CheckConstraint(MEMORY_DECISION_CHECK, name="ck_memory_consent_event_decision"),
        sa.CheckConstraint(
            "length(trim(stable_event_key)) BETWEEN 1 AND 160",
            name="ck_memory_consent_event_key",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "data_scope",
            "purpose",
            "stable_event_key",
            name="uq_memory_consent_event_key",
        ),
    )
    op.create_index(
        "ix_memory_consent_event_user_id", "memory_consent_event", ["user_id"], unique=False
    )
    op.create_index(
        "ix_memory_consent_event_user_scope_purpose_time",
        "memory_consent_event",
        ["user_id", "data_scope", "purpose", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "memory_fact",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="memory.evidence.v1",
            nullable=False,
        ),
        sa.Column("stable_fact_key", sa.String(length=160), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("layer", sa.String(length=8), nullable=False),
        sa.Column("scene_kind", sa.String(length=64), nullable=True),
        sa.Column("fact_key", sa.String(length=128), nullable=False),
        sa.Column("value_code", sa.String(length=160), nullable=False),
        sa.Column("provenance_type", sa.String(length=32), nullable=False),
        sa.Column("consent_event_id", sa.Integer(), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("supersedes_fact_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_memory_fact_scope"),
        sa.CheckConstraint(MEMORY_LAYER_CHECK, name="ck_memory_fact_layer"),
        sa.CheckConstraint(MEMORY_PROVENANCE_CHECK, name="ck_memory_fact_provenance"),
        sa.CheckConstraint(
            "(layer = 'L2' AND course_id IS NOT NULL) OR "
            "(layer = 'L3' AND course_id IS NULL)",
            name="ck_memory_fact_layer_course",
        ),
        sa.CheckConstraint(
            "NOT (data_scope = 'formal' AND provenance_type = 'llm_inferred')",
            name="ck_memory_fact_formal_no_llm",
        ),
        sa.CheckConstraint(
            "length(trim(fact_key)) BETWEEN 1 AND 128",
            name="ck_memory_fact_fact_key",
        ),
        sa.CheckConstraint(
            "length(trim(value_code)) BETWEEN 1 AND 160",
            name="ck_memory_fact_value_code",
        ),
        sa.CheckConstraint(
            "length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)",
            name="ck_memory_fact_input_hash",
        ),
        sa.CheckConstraint("expires_at > observed_at", name="ck_memory_fact_retention"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["consent_event_id"], ["memory_consent_event.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_fact_id"], ["memory_fact.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "stable_fact_key", name="uq_memory_fact_key"),
    )
    for index_name, columns in (
        ("ix_memory_fact_user_id", ["user_id"]),
        ("ix_memory_fact_course_id", ["course_id"]),
        ("ix_memory_fact_consent_event_id", ["consent_event_id"]),
        ("ix_memory_fact_supersedes_fact_id", ["supersedes_fact_id"]),
        (
            "ix_memory_fact_user_scope_course_layer_time",
            ["user_id", "data_scope", "course_id", "layer", "observed_at"],
        ),
        ("ix_memory_fact_supersedes", ["supersedes_fact_id"]),
    ):
        op.create_index(index_name, "memory_fact", columns, unique=False)

    op.create_table(
        "memory_fact_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("memory_fact_id", sa.Integer(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("evidence_role", sa.String(length=32), nullable=False),
        sa.Column("learning_event_id", sa.Integer(), nullable=True),
        sa.Column("learning_event_truth_id", sa.Integer(), nullable=True),
        sa.Column("parent_memory_fact_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_kind IN ('learning_event', 'learning_event_truth', 'memory_fact')",
            name="ck_memory_fact_evidence_kind",
        ),
        sa.CheckConstraint(
            "((CASE WHEN learning_event_id IS NOT NULL THEN 1 ELSE 0 END) + "
            "(CASE WHEN learning_event_truth_id IS NOT NULL THEN 1 ELSE 0 END) + "
            "(CASE WHEN parent_memory_fact_id IS NOT NULL THEN 1 ELSE 0 END)) = 1",
            name="ck_memory_fact_evidence_single_source",
        ),
        sa.CheckConstraint(
            "(source_kind = 'learning_event' AND learning_event_id IS NOT NULL) OR "
            "(source_kind = 'learning_event_truth' AND learning_event_truth_id IS NOT NULL) OR "
            "(source_kind = 'memory_fact' AND parent_memory_fact_id IS NOT NULL)",
            name="ck_memory_fact_evidence_kind_source",
        ),
        sa.ForeignKeyConstraint(["memory_fact_id"], ["memory_fact.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["learning_event_id"], ["learning_event.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["learning_event_truth_id"], ["learning_event_truth.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parent_memory_fact_id"], ["memory_fact.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "memory_fact_id",
            "source_kind",
            "learning_event_id",
            "learning_event_truth_id",
            "parent_memory_fact_id",
            name="uq_memory_fact_evidence_source",
        ),
    )
    for index_name, columns in (
        ("ix_memory_fact_evidence_memory_fact_id", ["memory_fact_id"]),
        ("ix_memory_fact_evidence_learning_event_id", ["learning_event_id"]),
        (
            "ix_memory_fact_evidence_learning_event_truth_id",
            ["learning_event_truth_id"],
        ),
        ("ix_memory_fact_evidence_parent_memory_fact_id", ["parent_memory_fact_id"]),
        ("ix_memory_fact_evidence_fact", ["memory_fact_id"]),
    ):
        op.create_index(index_name, "memory_fact_evidence", columns, unique=False)

    op.create_table(
        "memory_fact_tombstone",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("target_fact_id", sa.Integer(), nullable=True),
        sa.Column("source_learning_event_truth_id", sa.Integer(), nullable=True),
        sa.Column("reason_code", sa.String(length=32), nullable=False),
        sa.Column("stable_event_key", sa.String(length=160), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_memory_tombstone_scope"),
        sa.CheckConstraint(
            MEMORY_TOMBSTONE_REASON_CHECK, name="ck_memory_tombstone_reason"
        ),
        sa.CheckConstraint(
            "target_fact_id IS NOT NULL OR source_learning_event_truth_id IS NOT NULL",
            name="ck_memory_tombstone_target",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_fact_id"], ["memory_fact.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_learning_event_truth_id"], ["learning_event_truth.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "stable_event_key", name="uq_memory_tombstone_key"),
    )
    for index_name, columns in (
        ("ix_memory_fact_tombstone_user_id", ["user_id"]),
        ("ix_memory_fact_tombstone_target_fact_id", ["target_fact_id"]),
        (
            "ix_memory_fact_tombstone_source_learning_event_truth_id",
            ["source_learning_event_truth_id"],
        ),
        ("ix_memory_tombstone_user_scope_time", ["user_id", "data_scope", "occurred_at"]),
    ):
        op.create_index(index_name, "memory_fact_tombstone", columns, unique=False)

    op.create_table(
        "memory_fact_conflict",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("layer", sa.String(length=8), nullable=False),
        sa.Column("fact_key", sa.String(length=128), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("left_fact_id", sa.Integer(), nullable=False),
        sa.Column("right_fact_id", sa.Integer(), nullable=False),
        sa.Column("stable_event_key", sa.String(length=160), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("left_fact_id < right_fact_id", name="ck_memory_fact_conflict_order"),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_memory_fact_conflict_scope"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["left_fact_id"], ["memory_fact.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["right_fact_id"], ["memory_fact.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("left_fact_id", "right_fact_id", name="uq_memory_fact_conflict"),
    )
    for index_name, columns in (
        ("ix_memory_fact_conflict_user_id", ["user_id"]),
        ("ix_memory_fact_conflict_course_id", ["course_id"]),
        ("ix_memory_fact_conflict_left_fact_id", ["left_fact_id"]),
        ("ix_memory_fact_conflict_right_fact_id", ["right_fact_id"]),
        ("ix_memory_fact_conflict_user_scope_key", ["user_id", "data_scope", "fact_key"]),
    ):
        op.create_index(index_name, "memory_fact_conflict", columns, unique=False)

    op.create_table(
        "memory_projection_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="memory.projection.v1",
            nullable=False,
        ),
        sa.Column("run_key", sa.String(length=160), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("algorithm_version", sa.String(length=64), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("output_summary", sa.JSON(none_as_null=True), nullable=False),
        sa.Column("failure_reason_code", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_memory_projection_run_scope"),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_memory_projection_run_status"
        ),
        sa.CheckConstraint(
            "length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)",
            name="ck_memory_projection_run_hash",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key", name="uq_memory_projection_run_key"),
    )
    for index_name, columns in (
        ("ix_memory_projection_run_user_id", ["user_id"]),
        ("ix_memory_projection_run_course_id", ["course_id"]),
        ("ix_memory_projection_run_user_scope_time", ["user_id", "data_scope", "created_at"]),
    ):
        op.create_index(index_name, "memory_projection_run", columns, unique=False)

    if op.get_bind().dialect.name == "sqlite":
        _create_sqlite_scope_integrity_triggers()
        _create_sqlite_immutability_triggers()


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers()
        _drop_sqlite_scope_integrity_triggers()

    for index_name in (
        "ix_memory_projection_run_user_scope_time",
        "ix_memory_projection_run_course_id",
        "ix_memory_projection_run_user_id",
    ):
        op.drop_index(index_name, table_name="memory_projection_run")
    op.drop_table("memory_projection_run")

    for index_name in (
        "ix_memory_fact_conflict_user_scope_key",
        "ix_memory_fact_conflict_right_fact_id",
        "ix_memory_fact_conflict_left_fact_id",
        "ix_memory_fact_conflict_course_id",
        "ix_memory_fact_conflict_user_id",
    ):
        op.drop_index(index_name, table_name="memory_fact_conflict")
    op.drop_table("memory_fact_conflict")

    for index_name in (
        "ix_memory_fact_tombstone_source_learning_event_truth_id",
        "ix_memory_fact_tombstone_target_fact_id",
        "ix_memory_fact_tombstone_user_id",
        "ix_memory_tombstone_user_scope_time",
    ):
        op.drop_index(index_name, table_name="memory_fact_tombstone")
    op.drop_table("memory_fact_tombstone")

    for index_name in (
        "ix_memory_fact_evidence_fact",
        "ix_memory_fact_evidence_parent_memory_fact_id",
        "ix_memory_fact_evidence_learning_event_truth_id",
        "ix_memory_fact_evidence_learning_event_id",
        "ix_memory_fact_evidence_memory_fact_id",
    ):
        op.drop_index(index_name, table_name="memory_fact_evidence")
    op.drop_table("memory_fact_evidence")

    for index_name in (
        "ix_memory_fact_supersedes",
        "ix_memory_fact_user_scope_course_layer_time",
        "ix_memory_fact_supersedes_fact_id",
        "ix_memory_fact_consent_event_id",
        "ix_memory_fact_course_id",
        "ix_memory_fact_user_id",
    ):
        op.drop_index(index_name, table_name="memory_fact")
    op.drop_table("memory_fact")

    op.drop_index(
        "ix_memory_consent_event_user_scope_purpose_time",
        table_name="memory_consent_event",
    )
    op.drop_index("ix_memory_consent_event_user_id", table_name="memory_consent_event")
    op.drop_table("memory_consent_event")


def _create_sqlite_immutability_triggers() -> None:
    for table_name in (
        "memory_consent_event",
        "memory_fact",
        "memory_fact_evidence",
        "memory_fact_tombstone",
        "memory_fact_conflict",
        "memory_projection_run",
    ):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are append-only');
            END
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are append-only');
            END
            """
        )


def _create_sqlite_scope_integrity_triggers() -> None:
    """Close cross-table user/course/scope gaps SQLite cannot express in FKs."""

    statements = {
        "trg_memory_fact_scope_guard": """
            CREATE TRIGGER trg_memory_fact_scope_guard
            BEFORE INSERT ON memory_fact
            WHEN NOT EXISTS (
              SELECT 1 FROM memory_consent_event consent
              WHERE consent.id = NEW.consent_event_id
                AND consent.user_id = NEW.user_id
                AND consent.data_scope = NEW.data_scope
            )
            OR (
              NEW.course_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM user_course membership
                WHERE membership.user_id = NEW.user_id
                  AND membership.course_id = NEW.course_id
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'memory fact scope mismatch');
            END
        """,
        "trg_memory_fact_evidence_scope_guard": """
            CREATE TRIGGER trg_memory_fact_evidence_scope_guard
            BEFORE INSERT ON memory_fact_evidence
            WHEN (
              NEW.learning_event_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1
                FROM memory_fact fact
                JOIN learning_event event ON event.id = NEW.learning_event_id
                WHERE fact.id = NEW.memory_fact_id
                  AND event.user_id = fact.user_id
                  AND event.course_id = fact.course_id
              )
            )
            OR (
              NEW.learning_event_truth_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1
                FROM memory_fact fact
                JOIN learning_event_truth truth ON truth.id = NEW.learning_event_truth_id
                WHERE fact.id = NEW.memory_fact_id
                  AND truth.user_id = fact.user_id
                  AND truth.course_id = fact.course_id
                  AND truth.data_scope = fact.data_scope
              )
            )
            OR (
              NEW.parent_memory_fact_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1
                FROM memory_fact child
                JOIN memory_fact parent ON parent.id = NEW.parent_memory_fact_id
                WHERE child.id = NEW.memory_fact_id
                  AND parent.user_id = child.user_id
                  AND parent.data_scope = child.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'memory evidence scope mismatch');
            END
        """,
        "trg_memory_tombstone_scope_guard": """
            CREATE TRIGGER trg_memory_tombstone_scope_guard
            BEFORE INSERT ON memory_fact_tombstone
            WHEN (
              NEW.target_fact_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM memory_fact fact
                WHERE fact.id = NEW.target_fact_id
                  AND fact.user_id = NEW.user_id
                  AND fact.data_scope = NEW.data_scope
              )
            )
            OR (
              NEW.source_learning_event_truth_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM learning_event_truth truth
                WHERE truth.id = NEW.source_learning_event_truth_id
                  AND truth.user_id = NEW.user_id
                  AND truth.data_scope = NEW.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'memory tombstone scope mismatch');
            END
        """,
        "trg_memory_conflict_scope_guard": """
            CREATE TRIGGER trg_memory_conflict_scope_guard
            BEFORE INSERT ON memory_fact_conflict
            WHEN NOT EXISTS (
              SELECT 1
              FROM memory_fact left_fact
              JOIN memory_fact right_fact ON right_fact.id = NEW.right_fact_id
              WHERE left_fact.id = NEW.left_fact_id
                AND left_fact.user_id = NEW.user_id
                AND right_fact.user_id = NEW.user_id
                AND left_fact.data_scope = NEW.data_scope
                AND right_fact.data_scope = NEW.data_scope
                AND left_fact.layer = NEW.layer
                AND right_fact.layer = NEW.layer
                AND left_fact.fact_key = NEW.fact_key
                AND right_fact.fact_key = NEW.fact_key
                AND (
                  (left_fact.course_id = NEW.course_id)
                  OR (left_fact.course_id IS NULL AND NEW.course_id IS NULL)
                )
                AND (
                  (right_fact.course_id = NEW.course_id)
                  OR (right_fact.course_id IS NULL AND NEW.course_id IS NULL)
                )
            )
            BEGIN
              SELECT RAISE(ABORT, 'memory conflict scope mismatch');
            END
        """,
        "trg_memory_projection_scope_guard": """
            CREATE TRIGGER trg_memory_projection_scope_guard
            BEFORE INSERT ON memory_projection_run
            WHEN (
              NEW.course_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM user_course membership
                WHERE membership.user_id = NEW.user_id
                  AND membership.course_id = NEW.course_id
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'memory projection scope mismatch');
            END
        """,
    }
    for statement in statements.values():
        op.execute(statement)


def _drop_sqlite_scope_integrity_triggers() -> None:
    for trigger_name in (
        "trg_memory_projection_scope_guard",
        "trg_memory_conflict_scope_guard",
        "trg_memory_tombstone_scope_guard",
        "trg_memory_fact_evidence_scope_guard",
        "trg_memory_fact_scope_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")


def _drop_sqlite_immutability_triggers() -> None:
    for table_name in (
        "memory_projection_run",
        "memory_fact_conflict",
        "memory_fact_tombstone",
        "memory_fact_evidence",
        "memory_fact",
        "memory_consent_event",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_delete")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_update")
