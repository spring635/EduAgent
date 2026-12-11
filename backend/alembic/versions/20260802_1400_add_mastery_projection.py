"""add replayable mastery projection

Revision ID: 20260802_1400
Revises: 20260731_1300
Create Date: 2026-08-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260802_1400"
down_revision: str | Sequence[str] | None = "20260731_1300"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', "
    "'media', 'none')"
)


def upgrade() -> None:
    op.create_table(
        "knowledge_point",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="mastery.knowledge-point.v1",
            nullable=False,
        ),
        sa.Column("namespace", sa.String(length=64), nullable=False),
        sa.Column("knowledge_key", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_knowledge_point_data_scope"),
        sa.CheckConstraint(
            "status IN ('active', 'retired')", name="ck_knowledge_point_status"
        ),
        sa.CheckConstraint(
            "length(trim(namespace)) >= 1 AND length(trim(knowledge_key)) >= 1",
            name="ck_knowledge_point_key",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "namespace",
            "knowledge_key",
            "data_scope",
            "version",
            name="uq_knowledge_point_version",
        ),
    )
    op.create_index(
        "ix_knowledge_point_scope_key",
        "knowledge_point",
        ["data_scope", "namespace", "knowledge_key"],
        unique=False,
    )

    op.create_table(
        "knowledge_point_prerequisite",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("prerequisite_point_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "knowledge_point_id != prerequisite_point_id",
            name="ck_knowledge_point_prerequisite_not_self",
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["prerequisite_point_id"], ["knowledge_point.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "knowledge_point_id",
            "prerequisite_point_id",
            name="uq_knowledge_point_prerequisite",
        ),
    )
    op.create_index(
        "ix_knowledge_point_prerequisite_knowledge_point_id",
        "knowledge_point_prerequisite",
        ["knowledge_point_id"],
        unique=False,
    )
    op.create_index(
        "ix_knowledge_point_prerequisite_prerequisite_point_id",
        "knowledge_point_prerequisite",
        ["prerequisite_point_id"],
        unique=False,
    )

    op.create_table(
        "course_knowledge_point_mapping",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="mastery.mapping.v1",
            nullable=False,
        ),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("mapping_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("mapping_role", sa.String(length=32), server_default="core", nullable=False),
        sa.Column(
            "review_status", sa.String(length=32), server_default="needs_review", nullable=False
        ),
        sa.Column("source_lineage_id", sa.Integer(), nullable=True),
        sa.Column("formal_gate_refs", sa.JSON(none_as_null=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK, name="ck_course_knowledge_point_mapping_scope"
        ),
        sa.CheckConstraint(
            "review_status IN ('approved', 'needs_review', 'rejected')",
            name="ck_course_knowledge_point_mapping_review",
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_lineage_id"], ["artifact_source_lineage.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "course_id",
            "knowledge_point_id",
            "data_scope",
            "mapping_version",
            name="uq_course_knowledge_point_mapping_version",
        ),
    )
    op.create_index(
        "ix_course_knowledge_point_mapping_course_id",
        "course_knowledge_point_mapping",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_course_knowledge_point_mapping_knowledge_point_id",
        "course_knowledge_point_mapping",
        ["knowledge_point_id"],
        unique=False,
    )
    op.create_index(
        "ix_course_knowledge_point_mapping_course_scope",
        "course_knowledge_point_mapping",
        ["course_id", "data_scope"],
        unique=False,
    )
    op.create_index(
        "ix_course_knowledge_point_mapping_source_lineage_id",
        "course_knowledge_point_mapping",
        ["source_lineage_id"],
        unique=False,
    )

    op.create_table(
        "question_knowledge_point_mapping",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="mastery.mapping.v1",
            nullable=False,
        ),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("course_test_item_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("mapping_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("question_sha256", sa.String(length=64), nullable=False),
        sa.Column("reference_answer_sha256", sa.String(length=64), nullable=True),
        sa.Column("scoring_rule_sha256", sa.String(length=64), nullable=True),
        sa.Column("grading_mode", sa.String(length=32), nullable=False),
        sa.Column(
            "review_status", sa.String(length=32), server_default="needs_review", nullable=False
        ),
        sa.Column("source_lineage_id", sa.Integer(), nullable=True),
        sa.Column("formal_gate_refs", sa.JSON(none_as_null=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK, name="ck_question_knowledge_point_mapping_scope"
        ),
        sa.CheckConstraint(
            "review_status IN ('approved', 'needs_review', 'rejected')",
            name="ck_question_knowledge_point_mapping_review",
        ),
        sa.CheckConstraint(
            "grading_mode IN ('automatic_exact', 'option_match', 'human_review', 'unverified')",
            name="ck_question_knowledge_point_mapping_grading",
        ),
        sa.CheckConstraint(
            "weight > 0 AND weight <= 1",
            name="ck_question_knowledge_point_mapping_weight",
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["course_test_item_id"], ["course_test_item.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_lineage_id"], ["artifact_source_lineage.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "course_test_item_id",
            "knowledge_point_id",
            "data_scope",
            "mapping_version",
            name="uq_question_knowledge_point_mapping_version",
        ),
    )
    op.create_index(
        "ix_question_knowledge_point_mapping_course_id",
        "question_knowledge_point_mapping",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_question_knowledge_point_mapping_course_test_item_id",
        "question_knowledge_point_mapping",
        ["course_test_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_question_knowledge_point_mapping_knowledge_point_id",
        "question_knowledge_point_mapping",
        ["knowledge_point_id"],
        unique=False,
    )
    op.create_index(
        "ix_question_knowledge_point_mapping_item_scope",
        "question_knowledge_point_mapping",
        ["course_test_item_id", "data_scope"],
        unique=False,
    )
    op.create_index(
        "ix_question_knowledge_point_mapping_source_lineage_id",
        "question_knowledge_point_mapping",
        ["source_lineage_id"],
        unique=False,
    )

    op.create_table(
        "learning_event_truth",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="mastery.learning-event.v1",
            nullable=False,
        ),
        sa.Column("learning_event_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("event_kind", sa.String(length=32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stable_event_key", sa.String(length=160), nullable=False),
        sa.Column("source_submission_id", sa.Integer(), nullable=True),
        sa.Column("course_test_item_id", sa.Integer(), nullable=True),
        sa.Column("question_sha256", sa.String(length=64), nullable=True),
        sa.Column("reference_answer_sha256", sa.String(length=64), nullable=True),
        sa.Column("scoring_rule_sha256", sa.String(length=64), nullable=True),
        sa.Column("grading_mode", sa.String(length=32), nullable=True),
        sa.Column("is_correct", sa.Boolean(), nullable=True),
        sa.Column(
            "eligibility_contract_version",
            sa.String(length=64),
            server_default="mastery.eligibility.v1",
            nullable=False,
        ),
        sa.Column("qualification_status", sa.String(length=32), nullable=False),
        sa.Column("eligibility_reason_code", sa.String(length=128), nullable=False),
        sa.Column("formal_gate_refs", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("supersedes_truth_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_learning_event_truth_scope"),
        sa.CheckConstraint(
            EXECUTION_MODE_CHECK, name="ck_learning_event_truth_execution_mode"
        ),
        sa.CheckConstraint(
            PROVIDER_ROLE_CHECK, name="ck_learning_event_truth_provider_role"
        ),
        sa.CheckConstraint(
            "event_kind IN ('exposure', 'assessment', 'practice', 'hint', 'retry', 'feedback', 'correction', 'void')",
            name="ck_learning_event_truth_kind",
        ),
        sa.CheckConstraint(
            "qualification_status IN ('eligible', 'observation_only', 'voided')",
            name="ck_learning_event_truth_qualification",
        ),
        sa.ForeignKeyConstraint(
            ["learning_event_id"], ["learning_event.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_submission_id"], ["test_submission.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["course_test_item_id"], ["course_test_item.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_truth_id"], ["learning_event_truth.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("learning_event_id", name="uq_learning_event_truth_event"),
        sa.UniqueConstraint("user_id", "stable_event_key", name="uq_learning_event_truth_key"),
    )
    op.create_index(
        "ix_learning_event_truth_learning_event_id",
        "learning_event_truth",
        ["learning_event_id"],
        unique=False,
    )
    op.create_index(
        "ix_learning_event_truth_user_id", "learning_event_truth", ["user_id"], unique=False
    )
    op.create_index(
        "ix_learning_event_truth_course_id", "learning_event_truth", ["course_id"], unique=False
    )
    op.create_index(
        "ix_learning_event_truth_source_submission_id",
        "learning_event_truth",
        ["source_submission_id"],
        unique=False,
    )
    op.create_index(
        "ix_learning_event_truth_course_test_item_id",
        "learning_event_truth",
        ["course_test_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_learning_event_truth_supersedes_truth_id",
        "learning_event_truth",
        ["supersedes_truth_id"],
        unique=False,
    )
    op.create_index(
        "ix_learning_event_truth_user_course_scope_time",
        "learning_event_truth",
        ["user_id", "course_id", "data_scope", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "learning_event_truth_mapping",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("learning_event_truth_id", sa.Integer(), nullable=False),
        sa.Column("question_mapping_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["learning_event_truth_id"], ["learning_event_truth.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["question_mapping_id"], ["question_knowledge_point_mapping.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "learning_event_truth_id",
            "question_mapping_id",
            name="uq_learning_event_truth_mapping",
        ),
    )
    op.create_index(
        "ix_learning_event_truth_mapping_learning_event_truth_id",
        "learning_event_truth_mapping",
        ["learning_event_truth_id"],
        unique=False,
    )
    op.create_index(
        "ix_learning_event_truth_mapping_question_mapping_id",
        "learning_event_truth_mapping",
        ["question_mapping_id"],
        unique=False,
    )

    op.create_table(
        "mastery_projection_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="mastery.projection.v1",
            nullable=False,
        ),
        sa.Column("run_key", sa.String(length=160), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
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
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_mastery_projection_run_scope"),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_mastery_projection_run_status"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key", name="uq_mastery_projection_run_key"),
    )
    op.create_index(
        "ix_mastery_projection_run_user_id",
        "mastery_projection_run",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_mastery_projection_run_course_id",
        "mastery_projection_run",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_mastery_projection_run_user_course_scope_created",
        "mastery_projection_run",
        ["user_id", "course_id", "data_scope", "created_at"],
        unique=False,
    )

    op.create_table(
        "mastery_snapshot",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("projection_run_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("evidence_level", sa.String(length=32), nullable=False),
        sa.Column("eligible_observation_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("distinct_question_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("distinct_submission_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("weighted_accuracy", sa.Float(), nullable=True),
        sa.Column("latest_evidence_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('unmeasured', 'exposed', 'learning', 'needs_reassessment', 'mastered')",
            name="ck_mastery_snapshot_status",
        ),
        sa.CheckConstraint(
            "weighted_accuracy IS NULL OR (weighted_accuracy >= 0 AND weighted_accuracy <= 1)",
            name="ck_mastery_snapshot_accuracy",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["mastery_projection_run.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_point_id"], ["knowledge_point.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "projection_run_id",
            "knowledge_point_id",
            name="uq_mastery_snapshot_run_point",
        ),
    )
    op.create_index(
        "ix_mastery_snapshot_projection_run_id",
        "mastery_snapshot",
        ["projection_run_id"],
        unique=False,
    )
    op.create_index("ix_mastery_snapshot_user_id", "mastery_snapshot", ["user_id"], unique=False)
    op.create_index("ix_mastery_snapshot_course_id", "mastery_snapshot", ["course_id"], unique=False)
    op.create_index(
        "ix_mastery_snapshot_knowledge_point_id",
        "mastery_snapshot",
        ["knowledge_point_id"],
        unique=False,
    )
    op.create_index(
        "ix_mastery_snapshot_user_course_scope",
        "mastery_snapshot",
        ["user_id", "course_id", "data_scope"],
        unique=False,
    )

    op.create_table(
        "mastery_snapshot_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("mastery_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("learning_event_truth_id", sa.Integer(), nullable=False),
        sa.Column("question_mapping_id", sa.Integer(), nullable=True),
        sa.Column("evidence_role", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["mastery_snapshot_id"], ["mastery_snapshot.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["learning_event_truth_id"], ["learning_event_truth.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["question_mapping_id"], ["question_knowledge_point_mapping.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "mastery_snapshot_id",
            "learning_event_truth_id",
            name="uq_mastery_snapshot_evidence",
        ),
    )
    op.create_index(
        "ix_mastery_snapshot_evidence_mastery_snapshot_id",
        "mastery_snapshot_evidence",
        ["mastery_snapshot_id"],
        unique=False,
    )
    op.create_index(
        "ix_mastery_snapshot_evidence_learning_event_truth_id",
        "mastery_snapshot_evidence",
        ["learning_event_truth_id"],
        unique=False,
    )
    op.create_index(
        "ix_mastery_snapshot_evidence_question_mapping_id",
        "mastery_snapshot_evidence",
        ["question_mapping_id"],
        unique=False,
    )

    if op.get_bind().dialect.name == "sqlite":
        _create_sqlite_scope_integrity_triggers()
        _create_sqlite_immutability_triggers()


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers()
        _drop_sqlite_scope_integrity_triggers()

    op.drop_index(
        "ix_mastery_snapshot_evidence_question_mapping_id",
        table_name="mastery_snapshot_evidence",
    )
    op.drop_index(
        "ix_mastery_snapshot_evidence_learning_event_truth_id",
        table_name="mastery_snapshot_evidence",
    )
    op.drop_index(
        "ix_mastery_snapshot_evidence_mastery_snapshot_id",
        table_name="mastery_snapshot_evidence",
    )
    op.drop_table("mastery_snapshot_evidence")

    op.drop_index("ix_mastery_snapshot_user_course_scope", table_name="mastery_snapshot")
    op.drop_index("ix_mastery_snapshot_knowledge_point_id", table_name="mastery_snapshot")
    op.drop_index("ix_mastery_snapshot_course_id", table_name="mastery_snapshot")
    op.drop_index("ix_mastery_snapshot_user_id", table_name="mastery_snapshot")
    op.drop_index("ix_mastery_snapshot_projection_run_id", table_name="mastery_snapshot")
    op.drop_table("mastery_snapshot")

    op.drop_index(
        "ix_mastery_projection_run_user_course_scope_created",
        table_name="mastery_projection_run",
    )
    op.drop_index("ix_mastery_projection_run_course_id", table_name="mastery_projection_run")
    op.drop_index("ix_mastery_projection_run_user_id", table_name="mastery_projection_run")
    op.drop_table("mastery_projection_run")

    op.drop_index(
        "ix_learning_event_truth_mapping_question_mapping_id",
        table_name="learning_event_truth_mapping",
    )
    op.drop_index(
        "ix_learning_event_truth_mapping_learning_event_truth_id",
        table_name="learning_event_truth_mapping",
    )
    op.drop_table("learning_event_truth_mapping")

    op.drop_index(
        "ix_learning_event_truth_user_course_scope_time", table_name="learning_event_truth"
    )
    op.drop_index("ix_learning_event_truth_supersedes_truth_id", table_name="learning_event_truth")
    op.drop_index("ix_learning_event_truth_course_test_item_id", table_name="learning_event_truth")
    op.drop_index("ix_learning_event_truth_source_submission_id", table_name="learning_event_truth")
    op.drop_index("ix_learning_event_truth_course_id", table_name="learning_event_truth")
    op.drop_index("ix_learning_event_truth_user_id", table_name="learning_event_truth")
    op.drop_index("ix_learning_event_truth_learning_event_id", table_name="learning_event_truth")
    op.drop_table("learning_event_truth")

    op.drop_index(
        "ix_question_knowledge_point_mapping_source_lineage_id",
        table_name="question_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_question_knowledge_point_mapping_item_scope",
        table_name="question_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_question_knowledge_point_mapping_knowledge_point_id",
        table_name="question_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_question_knowledge_point_mapping_course_test_item_id",
        table_name="question_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_question_knowledge_point_mapping_course_id",
        table_name="question_knowledge_point_mapping",
    )
    op.drop_table("question_knowledge_point_mapping")

    op.drop_index(
        "ix_course_knowledge_point_mapping_source_lineage_id",
        table_name="course_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_course_knowledge_point_mapping_course_scope",
        table_name="course_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_course_knowledge_point_mapping_knowledge_point_id",
        table_name="course_knowledge_point_mapping",
    )
    op.drop_index(
        "ix_course_knowledge_point_mapping_course_id",
        table_name="course_knowledge_point_mapping",
    )
    op.drop_table("course_knowledge_point_mapping")

    op.drop_index(
        "ix_knowledge_point_prerequisite_prerequisite_point_id",
        table_name="knowledge_point_prerequisite",
    )
    op.drop_index(
        "ix_knowledge_point_prerequisite_knowledge_point_id",
        table_name="knowledge_point_prerequisite",
    )
    op.drop_table("knowledge_point_prerequisite")

    op.drop_index("ix_knowledge_point_scope_key", table_name="knowledge_point")
    op.drop_table("knowledge_point")


def _create_sqlite_immutability_triggers() -> None:
    for table_name in (
        "learning_event_truth",
        "learning_event_truth_mapping",
        "mastery_projection_run",
        "mastery_snapshot",
        "mastery_snapshot_evidence",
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


def _create_sqlite_scope_integrity_triggers() -> None:
    """Close cross-table identity gaps SQLite cannot express with a CHECK."""

    statements = {
        "trg_course_knowledge_point_mapping_scope_guard": """
            CREATE TRIGGER trg_course_knowledge_point_mapping_scope_guard
            BEFORE INSERT ON course_knowledge_point_mapping
            WHEN NOT EXISTS (
              SELECT 1 FROM knowledge_point point
              WHERE point.id = NEW.knowledge_point_id
                AND point.data_scope = NEW.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'course mastery mapping scope mismatch');
            END
        """,
        "trg_question_knowledge_point_mapping_scope_guard": """
            CREATE TRIGGER trg_question_knowledge_point_mapping_scope_guard
            BEFORE INSERT ON question_knowledge_point_mapping
            WHEN NOT EXISTS (
              SELECT 1
              FROM course_test_item item
              JOIN knowledge_point point ON point.id = NEW.knowledge_point_id
              WHERE item.id = NEW.course_test_item_id
                AND item.course_id = NEW.course_id
                AND point.data_scope = NEW.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'question mastery mapping scope mismatch');
            END
        """,
        "trg_learning_event_truth_scope_guard": """
            CREATE TRIGGER trg_learning_event_truth_scope_guard
            BEFORE INSERT ON learning_event_truth
            WHEN NOT EXISTS (
              SELECT 1 FROM learning_event event
              WHERE event.id = NEW.learning_event_id
                AND event.user_id = NEW.user_id
                AND event.course_id = NEW.course_id
            )
            OR NOT EXISTS (
              SELECT 1 FROM user_course membership
              WHERE membership.user_id = NEW.user_id
                AND membership.course_id = NEW.course_id
            )
            OR (
              NEW.source_submission_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM test_submission submission
                WHERE submission.id = NEW.source_submission_id
                  AND submission.user_id = NEW.user_id
                  AND submission.course_id = NEW.course_id
              )
            )
            OR (
              NEW.course_test_item_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM course_test_item item
                WHERE item.id = NEW.course_test_item_id
                  AND item.course_id = NEW.course_id
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'mastery truth scope mismatch');
            END
        """,
        "trg_learning_event_truth_mapping_scope_guard": """
            CREATE TRIGGER trg_learning_event_truth_mapping_scope_guard
            BEFORE INSERT ON learning_event_truth_mapping
            WHEN NOT EXISTS (
              SELECT 1
              FROM learning_event_truth truth
              JOIN question_knowledge_point_mapping mapping
                ON mapping.id = NEW.question_mapping_id
              JOIN knowledge_point point ON point.id = mapping.knowledge_point_id
              WHERE truth.id = NEW.learning_event_truth_id
                AND mapping.course_id = truth.course_id
                AND mapping.course_test_item_id = truth.course_test_item_id
                AND mapping.data_scope = truth.data_scope
                AND point.data_scope = truth.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'mastery truth mapping scope mismatch');
            END
        """,
        "trg_mastery_snapshot_scope_guard": """
            CREATE TRIGGER trg_mastery_snapshot_scope_guard
            BEFORE INSERT ON mastery_snapshot
            WHEN NOT EXISTS (
              SELECT 1
              FROM mastery_projection_run run
              JOIN knowledge_point point ON point.id = NEW.knowledge_point_id
              WHERE run.id = NEW.projection_run_id
                AND run.user_id = NEW.user_id
                AND run.course_id = NEW.course_id
                AND run.data_scope = NEW.data_scope
                AND point.data_scope = NEW.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'mastery snapshot scope mismatch');
            END
        """,
        "trg_mastery_snapshot_evidence_scope_guard": """
            CREATE TRIGGER trg_mastery_snapshot_evidence_scope_guard
            BEFORE INSERT ON mastery_snapshot_evidence
            WHEN NOT EXISTS (
              SELECT 1
              FROM mastery_snapshot snapshot
              JOIN learning_event_truth truth
                ON truth.id = NEW.learning_event_truth_id
              WHERE snapshot.id = NEW.mastery_snapshot_id
                AND snapshot.user_id = truth.user_id
                AND snapshot.course_id = truth.course_id
                AND snapshot.data_scope = truth.data_scope
            )
            OR (
              NEW.question_mapping_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1
                FROM learning_event_truth truth
                JOIN question_knowledge_point_mapping mapping
                  ON mapping.id = NEW.question_mapping_id
                WHERE truth.id = NEW.learning_event_truth_id
                  AND mapping.course_id = truth.course_id
                  AND mapping.course_test_item_id = truth.course_test_item_id
                  AND mapping.data_scope = truth.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'mastery snapshot evidence scope mismatch');
            END
        """,
    }
    for statement in statements.values():
        op.execute(statement)


def _drop_sqlite_scope_integrity_triggers() -> None:
    for trigger_name in (
        "trg_mastery_snapshot_evidence_scope_guard",
        "trg_mastery_snapshot_scope_guard",
        "trg_learning_event_truth_mapping_scope_guard",
        "trg_learning_event_truth_scope_guard",
        "trg_question_knowledge_point_mapping_scope_guard",
        "trg_course_knowledge_point_mapping_scope_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")


def _drop_sqlite_immutability_triggers() -> None:
    for table_name in (
        "mastery_snapshot_evidence",
        "mastery_snapshot",
        "mastery_projection_run",
        "learning_event_truth_mapping",
        "learning_event_truth",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_delete")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_update")
