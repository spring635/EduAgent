"""Durable Course→Knowledge and STORM research evidence contracts."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CourseKnowledgeBinding(Base):
    """Versioned, explicitly approved course/scope retrieval authority."""

    __tablename__ = "course_knowledge_binding"
    __table_args__ = (
        UniqueConstraint(
            "course_id",
            "data_scope",
            "binding_version",
            name="uq_course_knowledge_binding_version",
        ),
        Index(
            "uq_course_knowledge_binding_active_scope",
            "course_id",
            "data_scope",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
        CheckConstraint(
            "data_scope IN ('formal', 'demo', 'test')",
            name="ck_course_knowledge_binding_scope",
        ),
        CheckConstraint(
            "status IN ('active', 'retired')",
            name="ck_course_knowledge_binding_status",
        ),
        CheckConstraint(
            "binding_version >= 1",
            name="ck_course_knowledge_binding_version",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    knowledge_base_version: Mapped[str] = mapped_column(String(255), nullable=False)
    index_version_id: Mapped[int] = mapped_column(
        ForeignKey("index_version.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    binding_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    bound_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"), index=True
    )
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StormResearchRun(Base):
    """One persisted STORM attempt with its exact binding and execution truth."""

    __tablename__ = "storm_research_run"
    __table_args__ = (
        UniqueConstraint("run_uuid", name="uq_storm_research_run_uuid"),
        CheckConstraint(
            "data_scope IN ('formal', 'demo', 'test')",
            name="ck_storm_research_run_scope",
        ),
        CheckConstraint(
            "execution_mode IN ('offline_rule', 'local_llm')",
            name="ck_storm_research_run_execution_mode",
        ),
        CheckConstraint(
            "provider_role IN ('none', 'generation')",
            name="ck_storm_research_run_provider_role",
        ),
        CheckConstraint(
            "status IN ('completed', 'failed', 'knowledge_insufficient')",
            name="ck_storm_research_run_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_storm_research_run_attempts"),
        CheckConstraint("provider_calls >= 0", name="ck_storm_research_run_calls"),
        CheckConstraint(
            "estimated_cost_micros >= 0", name="ck_storm_research_run_cost"
        ),
        Index("ix_storm_research_run_course_scope", "course_id", "data_scope", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_uuid: Mapped[str] = mapped_column(String(64), nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    course_knowledge_binding_id: Mapped[int | None] = mapped_column(
        ForeignKey("course_knowledge_binding.id", ondelete="RESTRICT"), index=True
    )
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    topic_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    provider_calls: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    estimated_cost_micros: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    fallback_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    fallback_reason: Mapped[str | None] = mapped_column(String(128))
    knowledge_insufficient: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    artifact_id: Mapped[int | None] = mapped_column(
        ForeignKey("export_artifact.id", ondelete="SET NULL"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StormClaimEvidence(Base):
    """A single claim's canonical chunk verification receipt."""

    __tablename__ = "storm_claim_evidence"
    __table_args__ = (
        UniqueConstraint(
            "storm_run_id",
            "section_index",
            "claim_index",
            "canonical_chunk_id",
            name="uq_storm_claim_evidence_claim_chunk",
        ),
        CheckConstraint("section_index >= 0", name="ck_storm_claim_evidence_section"),
        CheckConstraint("claim_index >= 0", name="ck_storm_claim_evidence_claim"),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified')",
            name="ck_storm_claim_evidence_status",
        ),
        Index("ix_storm_claim_evidence_run", "storm_run_id", "section_index", "claim_index"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    storm_run_id: Mapped[int] = mapped_column(
        ForeignKey("storm_research_run.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    section_index: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_index: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_chunk_id: Mapped[int] = mapped_column(
        ForeignKey("canonical_chunk.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    document_version_id: Mapped[int] = mapped_column(
        ForeignKey("document_version.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    index_version_id: Mapped[int] = mapped_column(
        ForeignKey("index_version.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    verification_status: Mapped[str] = mapped_column(String(16), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
