"""Stage 7 immutable learning-evidence and mastery projection models.

The learning event itself remains the append-only product truth established in
Task7.  These rows deliberately separate the information needed to decide
whether an event may influence a mastery conclusion from the learner-visible
projection derived from it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.knowledge import DATA_SCOPES, EXECUTION_MODES, PROVIDER_ROLES


MASTERY_KNOWLEDGE_POINT_CONTRACT_VERSION = "mastery.knowledge-point.v1"
MASTERY_MAPPING_CONTRACT_VERSION = "mastery.mapping.v1"
MASTERY_LEARNING_EVENT_CONTRACT_VERSION = "mastery.learning-event.v1"
MASTERY_ELIGIBILITY_CONTRACT_VERSION = "mastery.eligibility.v1"
MASTERY_PROJECTION_CONTRACT_VERSION = "mastery.projection.v1"

MASTERY_STATUSES = (
    "unmeasured",
    "exposed",
    "learning",
    "needs_reassessment",
    "mastered",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class KnowledgePoint(Base):
    __tablename__ = "knowledge_point"
    __table_args__ = (
        UniqueConstraint(
            "namespace",
            "knowledge_key",
            "data_scope",
            "version",
            name="uq_knowledge_point_version",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_knowledge_point_data_scope",
        ),
        CheckConstraint(
            "status IN ('active', 'retired')",
            name="ck_knowledge_point_status",
        ),
        CheckConstraint(
            "length(trim(namespace)) >= 1 AND length(trim(knowledge_key)) >= 1",
            name="ck_knowledge_point_key",
        ),
        Index(
            "ix_knowledge_point_scope_key",
            "data_scope",
            "namespace",
            "knowledge_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_KNOWLEDGE_POINT_CONTRACT_VERSION,
        server_default=MASTERY_KNOWLEDGE_POINT_CONTRACT_VERSION,
    )
    namespace: Mapped[str] = mapped_column(String(64), nullable=False)
    knowledge_key: Mapped[str] = mapped_column(String(128), nullable=False)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KnowledgePointPrerequisite(Base):
    __tablename__ = "knowledge_point_prerequisite"
    __table_args__ = (
        UniqueConstraint(
            "knowledge_point_id",
            "prerequisite_point_id",
            name="uq_knowledge_point_prerequisite",
        ),
        CheckConstraint(
            "knowledge_point_id != prerequisite_point_id",
            name="ck_knowledge_point_prerequisite_not_self",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="CASCADE"), nullable=False, index=True
    )
    prerequisite_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CourseKnowledgePointMapping(Base):
    __tablename__ = "course_knowledge_point_mapping"
    __table_args__ = (
        UniqueConstraint(
            "course_id",
            "knowledge_point_id",
            "data_scope",
            "mapping_version",
            name="uq_course_knowledge_point_mapping_version",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_course_knowledge_point_mapping_scope",
        ),
        CheckConstraint(
            "review_status IN ('approved', 'needs_review', 'rejected')",
            name="ck_course_knowledge_point_mapping_review",
        ),
        Index(
            "ix_course_knowledge_point_mapping_course_scope",
            "course_id",
            "data_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_MAPPING_CONTRACT_VERSION,
        server_default=MASTERY_MAPPING_CONTRACT_VERSION,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    mapping_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    mapping_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="core", server_default="core"
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="needs_review", server_default="needs_review"
    )
    source_lineage_id: Mapped[int | None] = mapped_column(
        ForeignKey("artifact_source_lineage.id", ondelete="SET NULL"), index=True
    )
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class QuestionKnowledgePointMapping(Base):
    __tablename__ = "question_knowledge_point_mapping"
    __table_args__ = (
        UniqueConstraint(
            "course_test_item_id",
            "knowledge_point_id",
            "data_scope",
            "mapping_version",
            name="uq_question_knowledge_point_mapping_version",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_question_knowledge_point_mapping_scope",
        ),
        CheckConstraint(
            "review_status IN ('approved', 'needs_review', 'rejected')",
            name="ck_question_knowledge_point_mapping_review",
        ),
        CheckConstraint(
            "grading_mode IN ('automatic_exact', 'option_match', 'human_review', 'unverified')",
            name="ck_question_knowledge_point_mapping_grading",
        ),
        CheckConstraint(
            "weight > 0 AND weight <= 1",
            name="ck_question_knowledge_point_mapping_weight",
        ),
        Index(
            "ix_question_knowledge_point_mapping_item_scope",
            "course_test_item_id",
            "data_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_MAPPING_CONTRACT_VERSION,
        server_default=MASTERY_MAPPING_CONTRACT_VERSION,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_test_item_id: Mapped[int] = mapped_column(
        ForeignKey("course_test_item.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    mapping_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1")
    question_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_answer_sha256: Mapped[str | None] = mapped_column(String(64))
    scoring_rule_sha256: Mapped[str | None] = mapped_column(String(64))
    grading_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="needs_review", server_default="needs_review"
    )
    source_lineage_id: Mapped[int | None] = mapped_column(
        ForeignKey("artifact_source_lineage.id", ondelete="SET NULL"), index=True
    )
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LearningEventTruth(Base):
    __tablename__ = "learning_event_truth"
    __table_args__ = (
        UniqueConstraint("learning_event_id", name="uq_learning_event_truth_event"),
        UniqueConstraint("user_id", "stable_event_key", name="uq_learning_event_truth_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_learning_event_truth_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_learning_event_truth_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_learning_event_truth_provider_role",
        ),
        CheckConstraint(
            "event_kind IN ('exposure', 'assessment', 'practice', 'hint', 'retry', 'feedback', 'correction', 'void')",
            name="ck_learning_event_truth_kind",
        ),
        CheckConstraint(
            "qualification_status IN ('eligible', 'observation_only', 'voided')",
            name="ck_learning_event_truth_qualification",
        ),
        Index(
            "ix_learning_event_truth_user_course_scope_time",
            "user_id",
            "course_id",
            "data_scope",
            "occurred_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_LEARNING_EVENT_CONTRACT_VERSION,
        server_default=MASTERY_LEARNING_EVENT_CONTRACT_VERSION,
    )
    learning_event_id: Mapped[int] = mapped_column(
        ForeignKey("learning_event.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stable_event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    source_submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("test_submission.id", ondelete="SET NULL"), index=True
    )
    course_test_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("course_test_item.id", ondelete="SET NULL"), index=True
    )
    question_sha256: Mapped[str | None] = mapped_column(String(64))
    reference_answer_sha256: Mapped[str | None] = mapped_column(String(64))
    scoring_rule_sha256: Mapped[str | None] = mapped_column(String(64))
    grading_mode: Mapped[str | None] = mapped_column(String(32))
    is_correct: Mapped[bool | None] = mapped_column(Boolean)
    eligibility_contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_ELIGIBILITY_CONTRACT_VERSION,
        server_default=MASTERY_ELIGIBILITY_CONTRACT_VERSION,
    )
    qualification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    eligibility_reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    supersedes_truth_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_event_truth.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LearningEventTruthMapping(Base):
    """The frozen set of point mappings used by one assessment event."""

    __tablename__ = "learning_event_truth_mapping"
    __table_args__ = (
        UniqueConstraint(
            "learning_event_truth_id",
            "question_mapping_id",
            name="uq_learning_event_truth_mapping",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    learning_event_truth_id: Mapped[int] = mapped_column(
        ForeignKey("learning_event_truth.id", ondelete="CASCADE"), nullable=False, index=True
    )
    question_mapping_id: Mapped[int] = mapped_column(
        ForeignKey("question_knowledge_point_mapping.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MasteryProjectionRun(Base):
    __tablename__ = "mastery_projection_run"
    __table_args__ = (
        UniqueConstraint("run_key", name="uq_mastery_projection_run_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_mastery_projection_run_scope",
        ),
        CheckConstraint(
            "status IN ('completed', 'failed')",
            name="ck_mastery_projection_run_status",
        ),
        Index(
            "ix_mastery_projection_run_user_course_scope_created",
            "user_id",
            "course_id",
            "data_scope",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MASTERY_PROJECTION_CONTRACT_VERSION,
        server_default=MASTERY_PROJECTION_CONTRACT_VERSION,
    )
    run_key: Mapped[str] = mapped_column(String(160), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    event_cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_reason_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MasterySnapshot(Base):
    __tablename__ = "mastery_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "projection_run_id", "knowledge_point_id", name="uq_mastery_snapshot_run_point"
        ),
        CheckConstraint(
            f"status IN ({_quoted(MASTERY_STATUSES)})",
            name="ck_mastery_snapshot_status",
        ),
        CheckConstraint(
            "weighted_accuracy IS NULL OR (weighted_accuracy >= 0 AND weighted_accuracy <= 1)",
            name="ck_mastery_snapshot_accuracy",
        ),
        Index(
            "ix_mastery_snapshot_user_course_scope",
            "user_id",
            "course_id",
            "data_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    projection_run_id: Mapped[int] = mapped_column(
        ForeignKey("mastery_projection_run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_level: Mapped[str] = mapped_column(String(32), nullable=False)
    eligible_observation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    distinct_question_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    distinct_submission_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    weighted_accuracy: Mapped[float | None] = mapped_column(Float)
    latest_evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MasterySnapshotEvidence(Base):
    __tablename__ = "mastery_snapshot_evidence"
    __table_args__ = (
        UniqueConstraint(
            "mastery_snapshot_id", "learning_event_truth_id", name="uq_mastery_snapshot_evidence"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    mastery_snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("mastery_snapshot.id", ondelete="CASCADE"), nullable=False, index=True
    )
    learning_event_truth_id: Mapped[int] = mapped_column(
        ForeignKey("learning_event_truth.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question_mapping_id: Mapped[int | None] = mapped_column(
        ForeignKey("question_knowledge_point_mapping.id", ondelete="SET NULL"), index=True
    )
    evidence_role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
