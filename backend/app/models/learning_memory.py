"""Append-only, consent-gated evidence memory for Stage 8.

The tables in this module intentionally store *references and safe semantic
codes*, never learner answers, tutor messages, prompts, or other source
body.  ``LearningEvent`` and ``LearningEventTruth`` remain the L1 product
record; L2/L3 facts merely retain the minimum provenance needed to explain a
derived personalization decision.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.knowledge import DATA_SCOPES


LEARNING_MEMORY_CONTRACT_VERSION = "memory.evidence.v1"
MEMORY_CONSENT_CONTRACT_VERSION = "memory.consent.v1"
MEMORY_PROJECTION_CONTRACT_VERSION = "memory.projection.v1"

MEMORY_CONSENT_PURPOSES = (
    "scene_learning_memory",
    "cross_scene_personalization",
)
MEMORY_CONSENT_DECISIONS = ("granted", "withdrawn")
MEMORY_FACT_LAYERS = ("L2", "L3")
MEMORY_PROVENANCE_TYPES = (
    "observed",
    "rule_derived",
    "llm_inferred",
    "user_confirmed",
)
MEMORY_TOMBSTONE_REASONS = (
    "withdrawn_by_user",
    "superseded_by_user",
    "consent_withdrawn",
    "forget_all",
    "source_deleted",
    "source_anonymized",
    "source_invalidated",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class MemoryConsentEvent(Base):
    """One immutable, explicit consent decision for a user and data scope."""

    __tablename__ = "memory_consent_event"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "data_scope",
            "purpose",
            "stable_event_key",
            name="uq_memory_consent_event_key",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_memory_consent_event_scope",
        ),
        CheckConstraint(
            f"purpose IN ({_quoted(MEMORY_CONSENT_PURPOSES)})",
            name="ck_memory_consent_event_purpose",
        ),
        CheckConstraint(
            f"decision IN ({_quoted(MEMORY_CONSENT_DECISIONS)})",
            name="ck_memory_consent_event_decision",
        ),
        CheckConstraint(
            "length(trim(stable_event_key)) BETWEEN 1 AND 160",
            name="ck_memory_consent_event_key",
        ),
        Index(
            "ix_memory_consent_event_user_scope_purpose_time",
            "user_id",
            "data_scope",
            "purpose",
            "occurred_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MEMORY_CONSENT_CONTRACT_VERSION,
        server_default=MEMORY_CONSENT_CONTRACT_VERSION,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    stable_event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemoryFact(Base):
    """An immutable L2/L3 semantic fact with a bounded retention window."""

    __tablename__ = "memory_fact"
    __table_args__ = (
        UniqueConstraint("user_id", "stable_fact_key", name="uq_memory_fact_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_memory_fact_scope",
        ),
        CheckConstraint(
            f"layer IN ({_quoted(MEMORY_FACT_LAYERS)})",
            name="ck_memory_fact_layer",
        ),
        CheckConstraint(
            f"provenance_type IN ({_quoted(MEMORY_PROVENANCE_TYPES)})",
            name="ck_memory_fact_provenance",
        ),
        CheckConstraint(
            "(layer = 'L2' AND course_id IS NOT NULL) OR "
            "(layer = 'L3' AND course_id IS NULL)",
            name="ck_memory_fact_layer_course",
        ),
        CheckConstraint(
            "NOT (data_scope = 'formal' AND provenance_type = 'llm_inferred')",
            name="ck_memory_fact_formal_no_llm",
        ),
        CheckConstraint(
            "length(trim(fact_key)) BETWEEN 1 AND 128",
            name="ck_memory_fact_fact_key",
        ),
        CheckConstraint(
            "length(trim(value_code)) BETWEEN 1 AND 160",
            name="ck_memory_fact_value_code",
        ),
        CheckConstraint(
            "length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)",
            name="ck_memory_fact_input_hash",
        ),
        CheckConstraint("expires_at > observed_at", name="ck_memory_fact_retention"),
        Index(
            "ix_memory_fact_user_scope_course_layer_time",
            "user_id",
            "data_scope",
            "course_id",
            "layer",
            "observed_at",
        ),
        Index("ix_memory_fact_supersedes", "supersedes_fact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=LEARNING_MEMORY_CONTRACT_VERSION,
        server_default=LEARNING_MEMORY_CONTRACT_VERSION,
    )
    stable_fact_key: Mapped[str] = mapped_column(String(160), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    layer: Mapped[str] = mapped_column(String(8), nullable=False)
    scene_kind: Mapped[str | None] = mapped_column(String(64))
    fact_key: Mapped[str] = mapped_column(String(128), nullable=False)
    value_code: Mapped[str] = mapped_column(String(160), nullable=False)
    provenance_type: Mapped[str] = mapped_column(String(32), nullable=False)
    consent_event_id: Mapped[int] = mapped_column(
        ForeignKey("memory_consent_event.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    supersedes_fact_id: Mapped[int | None] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="RESTRICT"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemoryFactEvidence(Base):
    """Safe provenance edges from L2/L3 facts to their L1/L2 evidence."""

    __tablename__ = "memory_fact_evidence"
    __table_args__ = (
        UniqueConstraint(
            "memory_fact_id",
            "source_kind",
            "learning_event_id",
            "learning_event_truth_id",
            "parent_memory_fact_id",
            name="uq_memory_fact_evidence_source",
        ),
        CheckConstraint(
            "source_kind IN ('learning_event', 'learning_event_truth', 'memory_fact')",
            name="ck_memory_fact_evidence_kind",
        ),
        CheckConstraint(
            "((learning_event_id IS NOT NULL) + "
            "(learning_event_truth_id IS NOT NULL) + "
            "(parent_memory_fact_id IS NOT NULL)) = 1",
            name="ck_memory_fact_evidence_single_source",
        ),
        CheckConstraint(
            "(source_kind = 'learning_event' AND learning_event_id IS NOT NULL) OR "
            "(source_kind = 'learning_event_truth' AND learning_event_truth_id IS NOT NULL) OR "
            "(source_kind = 'memory_fact' AND parent_memory_fact_id IS NOT NULL)",
            name="ck_memory_fact_evidence_kind_source",
        ),
        Index("ix_memory_fact_evidence_fact", "memory_fact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    memory_fact_id: Mapped[int] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_role: Mapped[str] = mapped_column(String(32), nullable=False)
    learning_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_event.id", ondelete="RESTRICT"), index=True
    )
    learning_event_truth_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_event_truth.id", ondelete="RESTRICT"), index=True
    )
    parent_memory_fact_id: Mapped[int | None] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="RESTRICT"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemoryFactTombstone(Base):
    """An append-only invalidation, never a destructive fact deletion."""

    __tablename__ = "memory_fact_tombstone"
    __table_args__ = (
        UniqueConstraint("user_id", "stable_event_key", name="uq_memory_tombstone_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_memory_tombstone_scope",
        ),
        CheckConstraint(
            f"reason_code IN ({_quoted(MEMORY_TOMBSTONE_REASONS)})",
            name="ck_memory_tombstone_reason",
        ),
        CheckConstraint(
            "target_fact_id IS NOT NULL OR source_learning_event_truth_id IS NOT NULL",
            name="ck_memory_tombstone_target",
        ),
        Index(
            "ix_memory_tombstone_user_scope_time",
            "user_id",
            "data_scope",
            "occurred_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    target_fact_id: Mapped[int | None] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="RESTRICT"), index=True
    )
    source_learning_event_truth_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_event_truth.id", ondelete="RESTRICT"), index=True
    )
    reason_code: Mapped[str] = mapped_column(String(32), nullable=False)
    stable_event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemoryFactConflict(Base):
    """A durable record that two same-priority values cannot be auto-resolved."""

    __tablename__ = "memory_fact_conflict"
    __table_args__ = (
        UniqueConstraint("left_fact_id", "right_fact_id", name="uq_memory_fact_conflict"),
        CheckConstraint(
            "left_fact_id < right_fact_id", name="ck_memory_fact_conflict_order"
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_memory_fact_conflict_scope",
        ),
        Index(
            "ix_memory_fact_conflict_user_scope_key",
            "user_id",
            "data_scope",
            "fact_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    layer: Mapped[str] = mapped_column(String(8), nullable=False)
    fact_key: Mapped[str] = mapped_column(String(128), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    left_fact_id: Mapped[int] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    right_fact_id: Mapped[int] = mapped_column(
        ForeignKey("memory_fact.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    stable_event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemoryProjectionRun(Base):
    """Immutable audit record for one deterministic active-memory rebuild."""

    __tablename__ = "memory_projection_run"
    __table_args__ = (
        UniqueConstraint("run_key", name="uq_memory_projection_run_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_memory_projection_run_scope",
        ),
        CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_memory_projection_run_status"
        ),
        CheckConstraint(
            "length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)",
            name="ck_memory_projection_run_hash",
        ),
        Index(
            "ix_memory_projection_run_user_scope_time",
            "user_id",
            "data_scope",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=MEMORY_PROJECTION_CONTRACT_VERSION,
        server_default=MEMORY_PROJECTION_CONTRACT_VERSION,
    )
    run_key: Mapped[str] = mapped_column(String(160), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), index=True
    )
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    output_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    failure_reason_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _reject_memory_mutation(_mapper: Any, _connection: Any, _target: Any) -> None:
    raise RuntimeError("learning memory evidence rows are append-only")


for _memory_model in (
    MemoryConsentEvent,
    MemoryFact,
    MemoryFactEvidence,
    MemoryFactTombstone,
    MemoryFactConflict,
    MemoryProjectionRun,
):
    event.listen(_memory_model, "before_update", _reject_memory_mutation)
    event.listen(_memory_model, "before_delete", _reject_memory_mutation)
