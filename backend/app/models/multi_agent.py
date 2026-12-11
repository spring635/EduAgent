"""Stage 11B multi-agent dispute protocol persistence models.

与 docs/designs/stage11-multi-agent-dispute-schema-v1.md §5 及迁移
20260804_1910 对齐：multi_agent_task / proposal / critique / vote / dispute /
arbitration / revision 七表，append-only，稳定 ID 唯一约束，真值四维
（data_scope / execution_mode / provider_role）+ formal_gate_refs 由服务层
以 JSON 载荷保留（表级不新增 gate 列，保持合同层权威）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

MULTI_AGENT_PROTOCOL_CONTRACT_VERSION = "multi-agent.dispute.v1"

_COLLABORATION_STATES = (
    "NOT_STARTED",
    "PROPOSING",
    "CRITIQUING",
    "VOTING",
    "ARBITRATING",
    "REVISION",
    "FINALIZED",
    "UNRESOLVED",
    "CANCELED",
    "FAILED",
)
_PARTICIPANT_ROLES = (
    "diagnosis",
    "retrieval",
    "planning",
    "generation",
    "assessment",
    "review",
    "arbitrator",
    "user",
)
_EXECUTION_MODES = (
    "real_provider",
    "offline_rule",
    "seed",
    "mock",
    "fallback",
    "human_authored",
    "unknown",
)
_PROVIDER_ROLES = ("generation", "embedding", "reranker", "parser", "media", "none")
_DATA_SCOPES = ("formal", "demo", "test")
_RUNTIME_EXECUTION_STATES = (
    "running",
    "checkpointed",
    "cancel_requested",
    "cancelled",
    "failed",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class MultiAgentTask(Base):
    """协作任务：状态机 + round + 预算 + 幂等键。"""

    __tablename__ = "multi_agent_task"
    __table_args__ = (
        UniqueConstraint(
            "generation_task_id",
            "idempotency_key",
            name="uq_multi_agent_task_generation_idempotency",
        ),
        CheckConstraint(
            f"state IN ({_quoted(_COLLABORATION_STATES)})",
            name="ck_multi_agent_task_state",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_task_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_task_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_task_provider_role",
        ),
        Index(
            "ix_multi_agent_task_generation_task",
            "generation_task_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default=MULTI_AGENT_PROTOCOL_CONTRACT_VERSION
    )
    generation_task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    current_round: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    max_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    budget_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    budget_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=18)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MultiAgentRuntimeExecution(Base):
    """Server-owned Stage 4 bridge state; never stores a lease token.

    ``GenerationTask`` remains the single authority for a worker lease.  This
    table records only the epoch observed by a worker, so a process recovery
    must claim a new Stage 4 lease rather than replay a secret from storage.
    """

    __tablename__ = "multi_agent_runtime_execution"
    __table_args__ = (
        UniqueConstraint(
            "multi_agent_task_id",
            name="uq_multi_agent_runtime_execution_task",
        ),
        UniqueConstraint(
            "generation_task_id",
            "checkpoint_stage_code",
            "checkpoint_sequence",
            name="uq_multi_agent_runtime_execution_generation_checkpoint",
        ),
        CheckConstraint(
            f"state IN ({_quoted(_RUNTIME_EXECUTION_STATES)})",
            name="ck_multi_agent_runtime_execution_state",
        ),
        CheckConstraint(
            "checkpoint_sequence >= 1",
            name="ck_multi_agent_runtime_execution_stage_sequence",
        ),
        CheckConstraint(
            "lease_epoch >= 1",
            name="ck_multi_agent_runtime_execution_lease_epoch",
        ),
        CheckConstraint(
            "last_checkpoint_sequence >= 0",
            name="ck_multi_agent_runtime_execution_last_checkpoint_sequence",
        ),
        Index(
            "ix_multi_agent_runtime_execution_generation_state",
            "generation_task_id",
            "state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(String(64), nullable=False)
    multi_agent_task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"),
        nullable=False,
    )
    generation_task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id", ondelete="CASCADE"),
        nullable=False,
    )
    checkpoint_stage_code: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    last_checkpoint_sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    checkpoint_hash: Mapped[str | None] = mapped_column(String(64))
    resume_cursor: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    cancel_reason: Mapped[str | None] = mapped_column(String(128))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class MultiAgentRuntimeCheckpoint(Base):
    """Append-only recovery/audit snapshots for a runtime execution."""

    __tablename__ = "multi_agent_runtime_checkpoint"
    __table_args__ = (
        UniqueConstraint(
            "execution_id",
            "sequence",
            name="uq_multi_agent_runtime_checkpoint_sequence",
        ),
        CheckConstraint(
            "sequence >= 1",
            name="ck_multi_agent_runtime_checkpoint_sequence",
        ),
        CheckConstraint(
            "lease_epoch >= 1",
            name="ck_multi_agent_runtime_checkpoint_lease_epoch",
        ),
        CheckConstraint(
            "current_round >= 0",
            name="ck_multi_agent_runtime_checkpoint_round",
        ),
        CheckConstraint(
            "budget_used >= 0 AND budget_limit >= 0 AND budget_used <= budget_limit",
            name="ck_multi_agent_runtime_checkpoint_budget",
        ),
        Index(
            "ix_multi_agent_runtime_checkpoint_generation_execution",
            "generation_task_id",
            "execution_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(String(64), nullable=False)
    execution_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_runtime_execution.id", ondelete="CASCADE"),
        nullable=False,
    )
    generation_task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    protocol_state: Mapped[str] = mapped_column(String(32), nullable=False)
    current_round: Mapped[int] = mapped_column(Integer, nullable=False)
    budget_used: Mapped[int] = mapped_column(Integer, nullable=False)
    budget_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MultiAgentProposal(Base):
    """append-only 独立参与者提案（proposal.v1）。"""

    __tablename__ = "multi_agent_proposal"
    __table_args__ = (
        UniqueConstraint("task_id", "proposal_id", name="uq_multi_agent_proposal_id"),
        CheckConstraint(
            f"role IN ({_quoted(_PARTICIPANT_ROLES)})",
            name="ck_multi_agent_proposal_role",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_proposal_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_proposal_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_proposal_provider_role",
        ),
        CheckConstraint(
            "round >= 1 AND round <= 3",
            name="ck_multi_agent_proposal_round",
        ),
        Index("ix_multi_agent_proposal_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="proposal.v1"
    )
    proposal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    participant_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    claim_summary: Mapped[str] = mapped_column(String(512), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    knowledge_insufficient: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MultiAgentCritique(Base):
    """append-only 反驳（critique.v1）。"""

    __tablename__ = "multi_agent_critique"
    __table_args__ = (
        UniqueConstraint("task_id", "critique_id", name="uq_multi_agent_critique_id"),
        CheckConstraint(
            f"critic_role IN ({_quoted(_PARTICIPANT_ROLES)})",
            name="ck_multi_agent_critique_role",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_critique_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_critique_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_critique_provider_role",
        ),
        CheckConstraint(
            "round >= 1 AND round <= 3",
            name="ck_multi_agent_critique_round",
        ),
        Index("ix_multi_agent_critique_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="critique.v1"
    )
    critique_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    target_proposal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    critic_role: Mapped[str] = mapped_column(String(32), nullable=False)
    participant_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    stance: Mapped[str] = mapped_column(String(16), nullable=False)
    targeted_assertions: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    basis_evidence: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )


class MultiAgentVote(Base):
    """append-only 投票（vote.v1）。"""

    __tablename__ = "multi_agent_vote"
    __table_args__ = (
        UniqueConstraint("task_id", "vote_id", name="uq_multi_agent_vote_id"),
        CheckConstraint(
            f"voter_role IN ({_quoted(_PARTICIPANT_ROLES)})",
            name="ck_multi_agent_vote_role",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_vote_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_vote_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_vote_provider_role",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_multi_agent_vote_confidence",
        ),
        CheckConstraint(
            "round >= 1 AND round <= 3",
            name="ck_multi_agent_vote_round",
        ),
        Index("ix_multi_agent_vote_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="vote.v1"
    )
    vote_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    dispute_id: Mapped[str | None] = mapped_column(String(64))
    voter_role: Mapped[str] = mapped_column(String(32), nullable=False)
    participant_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    position: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )


class MultiAgentDispute(Base):
    """append-only 争议（dispute.v1）。"""

    __tablename__ = "multi_agent_dispute"
    __table_args__ = (
        UniqueConstraint("task_id", "dispute_id", name="uq_multi_agent_dispute_id"),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high')",
            name="ck_multi_agent_dispute_severity",
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'unresolved', 'escalated')",
            name="ck_multi_agent_dispute_status",
        ),
        Index("ix_multi_agent_dispute_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="dispute.v1"
    )
    dispute_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    topic: Mapped[str] = mapped_column(String(512), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    participants: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    opinions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MultiAgentArbitration(Base):
    """append-only 仲裁（arbitration.v1）。"""

    __tablename__ = "multi_agent_arbitration"
    __table_args__ = (
        UniqueConstraint(
            "task_id", "arbitration_id", name="uq_multi_agent_arbitration_id"
        ),
        CheckConstraint(
            "verdict IN ('accept', 'revise', 'regenerate', 'hold', 'unresolved')",
            name="ck_multi_agent_arbitration_verdict",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_arbitration_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_arbitration_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_arbitration_provider_role",
        ),
        CheckConstraint(
            "round >= 1 AND round <= 3",
            name="ck_multi_agent_arbitration_round",
        ),
        Index("ix_multi_agent_arbitration_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="arbitration.v1"
    )
    arbitration_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    consumed_proposal_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    consumed_critique_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    consumed_vote_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    input_complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rule_basis: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    can_start_learning: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )


class MultiAgentRevision(Base):
    """append-only revision lineage（revision.v1）。"""

    __tablename__ = "multi_agent_revision"
    __table_args__ = (
        UniqueConstraint("task_id", "revision_id", name="uq_multi_agent_revision_id"),
        CheckConstraint(
            "kind IN ('accept', 'modify', 'regenerate', 'publish', 'reject')",
            name="ck_multi_agent_revision_kind",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(_DATA_SCOPES)})",
            name="ck_multi_agent_revision_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(_EXECUTION_MODES)})",
            name="ck_multi_agent_revision_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(_PROVIDER_ROLES)})",
            name="ck_multi_agent_revision_provider_role",
        ),
        CheckConstraint(
            "round >= 1 AND round <= 3",
            name="ck_multi_agent_revision_round",
        ),
        Index("ix_multi_agent_revision_task_round", "task_id", "round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="revision.v1"
    )
    revision_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    parent_revision_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    changed_target: Mapped[str] = mapped_column(String(512), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_intervention: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline_rule"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none"
    )
