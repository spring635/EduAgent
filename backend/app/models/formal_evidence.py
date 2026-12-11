"""Server-owned formal acceptance evidence ledger.

The rows in this module are terminal evidence envelopes, not mutable task
state and not client supplied claims.  A run is written only after it reaches
its sealed outcome; a gate artifact can then bind one exact subject to that
sealed run.  Database triggers installed by migration 1610 complement the ORM
hooks below so direct SQL cannot silently rewrite formal evidence either.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


FORMAL_EVIDENCE_CONTRACT_VERSION = "eduagent.formal-evidence.v1"
FORMAL_RUN_KINDS = (
    "provider_diagnostic",
    "provider_acceptance",
    "v2_holdout",
    "local_tts",
    "deployment",
    "knowledge_release",
)
FORMAL_RUN_STATUSES = ("SEALED_PASS", "SEALED_FAIL", "INVALIDATED")
FORMAL_GATE_SUBJECT_TYPES = (
    "typed_content_block",
    "knowledge_release",
    "learning_event_truth",
)
FORMAL_PROVIDER_SESSION_RUN_KINDS = (
    "provider_diagnostic",
    "provider_acceptance",
)
FORMAL_SESSION_TERMINAL_STATUSES = ("COMPLETED", "FAILED", "EXPIRED")
FORMAL_PREFLIGHT_AUTHORIZATION_STATUSES = ("AUTHORIZED",)
FORMAL_PERSONAS = (
    "beginner",
    "backend_developer",
    "knowledge_operator",
)
FORMAL_EVALUATION_DIMENSIONS = (
    "retrieval",
    "content",
    "learning",
    "multi_agent",
    "reliability",
    "cost",
    "experience",
    "deploy",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class FormalAcceptanceRun(Base):
    """Immutable terminal outcome of one authorized formal acceptance run."""

    __tablename__ = "formal_acceptance_run"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_formal_acceptance_run_run_id"),
        UniqueConstraint("session_id", name="uq_formal_acceptance_run_session_id"),
        CheckConstraint(
            f"run_kind IN ({_quoted(FORMAL_RUN_KINDS)})",
            name="ck_formal_acceptance_run_kind",
        ),
        CheckConstraint(
            f"status IN ({_quoted(FORMAL_RUN_STATUSES)})",
            name="ck_formal_acceptance_run_status",
        ),
        CheckConstraint(
            "data_scope = 'formal'",
            name="ck_formal_acceptance_run_scope",
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_acceptance_run_candidate_sha",
        ),
        CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_acceptance_run_runner_sha",
        ),
        CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_acceptance_run_contract_sha",
        ),
        CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_acceptance_run_config_sha",
        ),
        CheckConstraint(
            "length(report_sha256) = 64 AND report_sha256 = lower(report_sha256)",
            name="ck_formal_acceptance_run_report_sha",
        ),
        CheckConstraint(
            "length(trim(run_id)) BETWEEN 1 AND 128",
            name="ck_formal_acceptance_run_id",
        ),
        CheckConstraint(
            "length(trim(candidate_branch)) BETWEEN 1 AND 255",
            name="ck_formal_acceptance_run_branch",
        ),
        CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128",
            name="ck_formal_acceptance_run_session",
        ),
        CheckConstraint(
            "budget_limit_cny_micros >= 0 AND actual_cost_cny_micros >= 0 "
            "AND actual_cost_cny_micros <= budget_limit_cny_micros",
            name="ck_formal_acceptance_run_budget",
        ),
        CheckConstraint(
            "logical_dispatches >= 0 AND physical_dispatches >= logical_dispatches",
            name="ck_formal_acceptance_run_dispatches",
        ),
        CheckConstraint(
            "(run_kind IN ('provider_diagnostic', 'provider_acceptance', 'v2_holdout') "
            "AND execution_mode = 'real_provider' AND provider_role = 'generation') "
            "OR (run_kind = 'local_tts' AND execution_mode = 'local_tts' "
            "AND provider_role = 'media') "
            "OR (run_kind IN ('deployment', 'knowledge_release') "
            "AND execution_mode = 'human_authored' AND provider_role = 'none')",
            name="ck_formal_acceptance_run_truth_quadrant",
        ),
        Index(
            "ix_formal_acceptance_run_candidate_kind",
            "candidate_sha",
            "run_kind",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # Provider diagnostic/acceptance runs are linked by migration 1615 to the
    # durable reservation which existed before the first external dispatch.
    # Non-provider run kinds deliberately leave this null.
    provider_session_reservation_id: Mapped[int | None] = mapped_column(
        ForeignKey("formal_session_reservation.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=FORMAL_EVIDENCE_CONTRACT_VERSION,
        server_default=FORMAL_EVIDENCE_CONTRACT_VERSION,
    )
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    candidate_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    runner_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    budget_limit_cny_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_cost_cny_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    logical_dispatches: Mapped[int] = mapped_column(Integer, nullable=False)
    physical_dispatches: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    sealed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FormalPreflightAuthorization(Base):
    """Immutable zero-dispatch authority required before Provider reservation.

    This is intentionally a hash-only record.  It attests that the controlled
    coordinator checked a clean frozen candidate and that the server re-derived
    the prepared three-persona targets immediately before a live reservation.
    It contains no prompt, Provider credential, capability ticket, or content.
    """

    __tablename__ = "formal_preflight_authorization"
    __table_args__ = (
        UniqueConstraint(
            "authorization_id", name="uq_formal_preflight_authorization_id"
        ),
        UniqueConstraint(
            "session_id", name="uq_formal_preflight_authorization_session"
        ),
        UniqueConstraint(
            "run_id", name="uq_formal_preflight_authorization_run"
        ),
        CheckConstraint(
            "run_kind = 'provider_acceptance'",
            name="ck_formal_preflight_authorization_run_kind",
        ),
        CheckConstraint(
            "status IN ('AUTHORIZED')",
            name="ck_formal_preflight_authorization_status",
        ),
        CheckConstraint(
            "data_scope = 'formal'",
            name="ck_formal_preflight_authorization_scope",
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_preflight_authorization_candidate_sha",
        ),
        CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_preflight_authorization_runner_sha",
        ),
        CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_preflight_authorization_contract_sha",
        ),
        CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_preflight_authorization_config_sha",
        ),
        CheckConstraint(
            "length(manifest_sha256) = 64 AND manifest_sha256 = lower(manifest_sha256)",
            name="ck_formal_preflight_authorization_manifest_sha",
        ),
        CheckConstraint(
            "length(preflight_sha256) = 64 AND preflight_sha256 = lower(preflight_sha256)",
            name="ck_formal_preflight_authorization_preflight_sha",
        ),
        CheckConstraint(
            "length(formal_release_sha256) = 64 AND formal_release_sha256 = lower(formal_release_sha256)",
            name="ck_formal_preflight_authorization_release_sha",
        ),
        CheckConstraint(
            "length(formal_binding_sha256) = 64 AND formal_binding_sha256 = lower(formal_binding_sha256)",
            name="ck_formal_preflight_authorization_binding_sha",
        ),
        CheckConstraint(
            "length(clean_worktree_sha256) = 64 AND clean_worktree_sha256 = lower(clean_worktree_sha256)",
            name="ck_formal_preflight_authorization_clean_sha",
        ),
        CheckConstraint(
            "length(prepared_targets_sha256) = 64 AND prepared_targets_sha256 = lower(prepared_targets_sha256)",
            name="ck_formal_preflight_authorization_targets_sha",
        ),
        CheckConstraint(
            "length(trim(authorization_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_id",
        ),
        CheckConstraint(
            "length(trim(run_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_run_id",
        ),
        CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_session_id",
        ),
        CheckConstraint(
            "budget_limit_cny_micros >= 0",
            name="ck_formal_preflight_authorization_budget",
        ),
        CheckConstraint(
            "logical_dispatch_limit >= 0 AND physical_dispatch_limit >= logical_dispatch_limit",
            name="ck_formal_preflight_authorization_dispatch_limits",
        ),
        Index(
            "ix_formal_preflight_authorization_candidate_session",
            "candidate_sha",
            "session_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=FORMAL_EVIDENCE_CONTRACT_VERSION,
        server_default=FORMAL_EVIDENCE_CONTRACT_VERSION,
    )
    authorization_id: Mapped[str] = mapped_column(String(128), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    candidate_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    runner_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    budget_limit_cny_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    logical_dispatch_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    physical_dispatch_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    preflight_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    formal_release_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    formal_binding_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    clean_worktree_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    prepared_targets_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="AUTHORIZED", server_default="AUTHORIZED"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FormalSessionReservation(Base):
    """Immutable pre-dispatch reservation for one formal Provider session.

    This table contains only opaque identifiers, hashes, counters, and a
    bounded capability lifetime.  It intentionally has no prompt, output,
    Provider key, or execution ticket column.  A separate immutable terminal
    row records consumption, so a reservation can never be reopened.
    """

    __tablename__ = "formal_session_reservation"
    __table_args__ = (
        UniqueConstraint("reservation_id", name="uq_formal_session_reservation_id"),
        UniqueConstraint("session_id", name="uq_formal_session_reservation_session"),
        UniqueConstraint("run_id", name="uq_formal_session_reservation_run"),
        UniqueConstraint(
            "preflight_authorization_id",
            name="uq_formal_session_reservation_preflight_authorization",
        ),
        CheckConstraint(
            f"run_kind IN ({_quoted(FORMAL_PROVIDER_SESSION_RUN_KINDS)})",
            name="ck_formal_session_reservation_run_kind",
        ),
        CheckConstraint("data_scope = 'formal'", name="ck_formal_session_reservation_scope"),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_session_reservation_candidate_sha",
        ),
        CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_session_reservation_runner_sha",
        ),
        CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_session_reservation_contract_sha",
        ),
        CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_session_reservation_config_sha",
        ),
        CheckConstraint(
            "length(trim(reservation_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_id",
        ),
        CheckConstraint(
            "length(trim(run_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_run_id",
        ),
        CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_session_id",
        ),
        CheckConstraint(
            "budget_limit_cny_micros >= 0",
            name="ck_formal_session_reservation_budget",
        ),
        CheckConstraint(
            "logical_dispatch_limit >= 0 AND physical_dispatch_limit >= logical_dispatch_limit",
            name="ck_formal_session_reservation_dispatch_limits",
        ),
        Index(
            "ix_formal_session_reservation_candidate_session_kind",
            "candidate_sha",
            "session_id",
            "run_kind",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    preflight_authorization_id: Mapped[int | None] = mapped_column(
        ForeignKey("formal_preflight_authorization.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=FORMAL_EVIDENCE_CONTRACT_VERSION,
        server_default=FORMAL_EVIDENCE_CONTRACT_VERSION,
    )
    reservation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    candidate_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    runner_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    budget_limit_cny_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    logical_dispatch_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    physical_dispatch_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FormalSessionReservationTerminal(Base):
    """One immutable terminal outcome for a Provider session reservation."""

    __tablename__ = "formal_session_reservation_terminal"
    __table_args__ = (
        UniqueConstraint(
            "reservation_id", name="uq_formal_session_reservation_terminal_reservation"
        ),
        UniqueConstraint(
            "formal_acceptance_run_id", name="uq_formal_session_reservation_terminal_run"
        ),
        CheckConstraint(
            f"status IN ({_quoted(FORMAL_SESSION_TERMINAL_STATUSES)})",
            name="ck_formal_session_reservation_terminal_status",
        ),
        CheckConstraint(
            "length(trim(reason_code)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_terminal_reason",
        ),
        CheckConstraint(
            "(status = 'COMPLETED' AND formal_acceptance_run_id IS NOT NULL) "
            "OR (status IN ('FAILED', 'EXPIRED') AND formal_acceptance_run_id IS NULL)",
            name="ck_formal_session_reservation_terminal_run_shape",
        ),
        CheckConstraint(
            "actual_cost_cny_micros >= 0",
            name="ck_formal_session_reservation_terminal_cost",
        ),
        CheckConstraint(
            "logical_dispatches >= 0 AND physical_dispatches >= logical_dispatches",
            name="ck_formal_session_reservation_terminal_dispatches",
        ),
        CheckConstraint(
            "report_sha256 IS NULL OR "
            "(length(report_sha256) = 64 AND report_sha256 = lower(report_sha256))",
            name="ck_formal_session_reservation_terminal_report_sha",
        ),
        CheckConstraint(
            "trace_sha256 IS NULL OR "
            "(length(trace_sha256) = 64 AND trace_sha256 = lower(trace_sha256))",
            name="ck_formal_session_reservation_terminal_trace_sha",
        ),
        CheckConstraint(
            "(status = 'COMPLETED' AND report_sha256 IS NOT NULL) "
            "OR (status IN ('FAILED', 'EXPIRED') AND report_sha256 IS NULL)",
            name="ck_formal_session_reservation_terminal_report_shape",
        ),
        Index(
            "ix_formal_session_reservation_terminal_status",
            "status",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("formal_session_reservation.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    formal_acceptance_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("formal_acceptance_run.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    actual_cost_cny_micros: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    logical_dispatches: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    physical_dispatches: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    report_sha256: Mapped[str | None] = mapped_column(String(64))
    trace_sha256: Mapped[str | None] = mapped_column(String(64))
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FormalSessionTaskBinding(Base):
    """Server-derived target binding required before formal Provider dispatch.

    The row is intentionally narrower than a generation request: it binds
    durable database identities and hashes only.  A client JSON payload cannot
    substitute a task, persona, course, candidate, or knowledge authority.
    """

    __tablename__ = "formal_session_task_binding"
    __table_args__ = (
        UniqueConstraint(
            "reservation_id",
            "persona",
            name="uq_formal_session_task_binding_reservation_persona",
        ),
        UniqueConstraint(
            "reservation_id",
            "bundle_id",
            "persona",
            name="uq_formal_session_task_binding_bundle_persona",
        ),
        UniqueConstraint(
            "reservation_id",
            "learner_profile_id",
            name="uq_formal_session_task_binding_reservation_profile",
        ),
        UniqueConstraint(
            "reservation_id",
            "course_id",
            name="uq_formal_session_task_binding_reservation_course",
        ),
        UniqueConstraint(
            "generation_task_id", name="uq_formal_session_task_binding_generation_task"
        ),
        CheckConstraint("data_scope = 'formal'", name="ck_formal_session_task_binding_scope"),
        CheckConstraint(
            f"persona IN ({_quoted(FORMAL_PERSONAS)})",
            name="ck_formal_session_task_binding_persona",
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_session_task_binding_candidate_sha",
        ),
        CheckConstraint(
            "length(trim(bundle_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_task_binding_bundle_id",
        ),
        CheckConstraint(
            "length(binding_sha256) = 64 AND binding_sha256 = lower(binding_sha256)",
            name="ck_formal_session_task_binding_hash",
        ),
        CheckConstraint(
            "initial_task_status = 'created'",
            name="ck_formal_session_task_binding_initial_status",
        ),
        CheckConstraint(
            "initial_provider_request_count = 0 AND initial_model_repair_count = 0",
            name="ck_formal_session_task_binding_initial_counters",
        ),
        Index(
            "ix_formal_session_task_binding_course_candidate",
            "course_id",
            "candidate_sha",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("formal_session_reservation.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # A bundle identifier is generated only by the controlled three-persona
    # binder.  The bundle assertion requires all three rows to share it, so
    # three independently committed single-row calls can never authorize a
    # formal Provider dispatch.
    bundle_id: Mapped[str] = mapped_column(String(128), nullable=False)
    persona: Mapped[str] = mapped_column(String(64), nullable=False)
    generation_task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    learner_profile_id: Mapped[int] = mapped_column(
        ForeignKey("learner_profile.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    course_knowledge_binding_id: Mapped[int] = mapped_column(
        ForeignKey("course_knowledge_binding.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    # The initial state is frozen with the binding.  A pre-dispatch resolver
    # requires the live task to remain exactly at this zero-dispatch state;
    # post-seal promotion can still inspect these values without trusting task
    # JSON or mutable counters as the original authorization evidence.
    initial_task_status: Mapped[str] = mapped_column(String(64), nullable=False)
    initial_provider_request_count: Mapped[int] = mapped_column(Integer, nullable=False)
    initial_model_repair_count: Mapped[int] = mapped_column(Integer, nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    binding_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FormalGateArtifact(Base):
    """Immutable, exact formal gate proof for one formal subject revision."""

    __tablename__ = "formal_gate_artifact"
    __table_args__ = (
        UniqueConstraint("artifact_hash", name="uq_formal_gate_artifact_hash"),
        UniqueConstraint(
            "formal_acceptance_run_id",
            "gate",
            "subject_identity_sha256",
            name="uq_formal_gate_artifact_subject_gate",
        ),
        CheckConstraint("status = 'PASS'", name="ck_formal_gate_artifact_status"),
        CheckConstraint(
            "data_scope = 'formal'", name="ck_formal_gate_artifact_scope"
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_gate_artifact_candidate_sha",
        ),
        CheckConstraint(
            "length(artifact_hash) = 64 AND artifact_hash = lower(artifact_hash)",
            name="ck_formal_gate_artifact_hash",
        ),
        CheckConstraint(
            "length(subject_identity_sha256) = 64 "
            "AND subject_identity_sha256 = lower(subject_identity_sha256)",
            name="ck_formal_gate_artifact_subject_sha",
        ),
        CheckConstraint(
            f"subject_type IN ({_quoted(FORMAL_GATE_SUBJECT_TYPES)})",
            name="ck_formal_gate_artifact_subject_type",
        ),
        CheckConstraint(
            "(subject_type = 'typed_content_block' "
            "AND course_id IS NOT NULL AND block_id IS NOT NULL "
            "AND block_revision_hash IS NOT NULL) "
            "OR (subject_type = 'knowledge_release' "
            "AND block_id IS NULL AND block_revision_hash IS NULL) "
            "OR (subject_type = 'learning_event_truth' "
            "AND course_id IS NOT NULL AND block_id IS NULL "
            "AND block_revision_hash IS NULL)",
            name="ck_formal_gate_artifact_subject_shape",
        ),
        CheckConstraint(
            "block_revision_hash IS NULL OR "
            "(length(block_revision_hash) = 64 "
            "AND block_revision_hash = lower(block_revision_hash))",
            name="ck_formal_gate_artifact_block_sha",
        ),
        CheckConstraint(
            "(subject_type IN ('typed_content_block', 'learning_event_truth') "
            "AND execution_mode = 'real_provider' AND provider_role = 'generation') "
            "OR (subject_type = 'knowledge_release' "
            "AND execution_mode = 'human_authored' AND provider_role = 'none')",
            name="ck_formal_gate_artifact_truth_quadrant",
        ),
        Index(
            "ix_formal_gate_artifact_block",
            "course_id",
            "block_id",
            "block_revision_hash",
            "gate",
        ),
        Index(
            "ix_formal_gate_artifact_candidate_subject",
            "candidate_sha",
            "subject_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    formal_acceptance_run_id: Mapped[int] = mapped_column(
        ForeignKey("formal_acceptance_run.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gate: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PASS", server_default="PASS"
    )
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), index=True
    )
    block_id: Mapped[str | None] = mapped_column(String(128))
    block_revision_hash: Mapped[str | None] = mapped_column(String(64))
    artifact_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_identity_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    subject_identity_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sealed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvaluationTrustAnchor(Base):
    """Immutable v2 private-holdout manifest and custodian verification key."""

    __tablename__ = "evaluation_trust_anchor"
    __table_args__ = (
        UniqueConstraint("anchor_id", name="uq_evaluation_trust_anchor_id"),
        UniqueConstraint(
            "dataset_version_id", name="uq_evaluation_trust_anchor_dataset_version"
        ),
        CheckConstraint(
            "holdout_generation = 'v2'",
            name="ck_evaluation_trust_anchor_generation",
        ),
        CheckConstraint(
            "data_scope = 'formal'", name="ck_evaluation_trust_anchor_scope"
        ),
        CheckConstraint(
            "status = 'ACTIVE'", name="ck_evaluation_trust_anchor_status"
        ),
        CheckConstraint(
            "length(dataset_manifest_sha256) = 64 "
            "AND dataset_manifest_sha256 = lower(dataset_manifest_sha256)",
            name="ck_evaluation_trust_anchor_manifest_sha",
        ),
        CheckConstraint(
            "length(threshold_contract_sha256) = 64 "
            "AND threshold_contract_sha256 = lower(threshold_contract_sha256)",
            name="ck_evaluation_trust_anchor_contract_sha",
        ),
        CheckConstraint(
            "length(allowed_runner_sha256) = 64 "
            "AND allowed_runner_sha256 = lower(allowed_runner_sha256)",
            name="ck_evaluation_trust_anchor_runner_sha",
        ),
        CheckConstraint("case_count >= 1", name="ck_evaluation_trust_anchor_case_count"),
        Index("ix_evaluation_trust_anchor_dataset", "dataset_id", "dataset_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=FORMAL_EVIDENCE_CONTRACT_VERSION,
        server_default=FORMAL_EVIDENCE_CONTRACT_VERSION,
    )
    anchor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    dataset_version_id: Mapped[int] = mapped_column(
        ForeignKey("eval_dataset_version.id", ondelete="RESTRICT"), nullable=False
    )
    dataset_id: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension: Mapped[str] = mapped_column(
        String(32), nullable=False, default="content", server_default="content"
    )
    holdout_generation: Mapped[str] = mapped_column(
        String(16), nullable=False, default="v2", server_default="v2"
    )
    dataset_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    threshold_contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    custodian_key_id: Mapped[str] = mapped_column(String(128), nullable=False)
    custodian_public_key: Mapped[str] = mapped_column(Text, nullable=False)
    allowed_runner_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    allowed_producer_version: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="formal", server_default="formal"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ACTIVE", server_default="ACTIVE"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _reject_formal_evidence_mutation(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("formal evidence rows are append-only")


for _model in (
    FormalAcceptanceRun,
    FormalPreflightAuthorization,
    FormalSessionReservation,
    FormalSessionReservationTerminal,
    FormalSessionTaskBinding,
    FormalGateArtifact,
    EvaluationTrustAnchor,
):
    event.listen(_model, "before_update", _reject_formal_evidence_mutation)
    event.listen(_model, "before_delete", _reject_formal_evidence_mutation)
