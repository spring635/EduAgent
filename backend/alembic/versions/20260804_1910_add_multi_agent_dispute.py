"""add multi-agent dispute protocol persistence

Revision ID: 20260804_1910
Revises: 20260804_1900
Create Date: 2026-08-04

阶段 11B 多智能体争议决策协议持久化（docs/designs/stage11-multi-agent-dispute-schema-v1.md §5）：
- multi_agent_task：协作任务（生成任务关联、状态机、round、预算、幂等键）；
- multi_agent_proposal / multi_agent_critique / multi_agent_vote：append-only
  独立参与者输出（真值四维 + 独立 participant_call_id）；
- multi_agent_dispute / multi_agent_arbitration / multi_agent_revision：
  append-only 争议/仲裁/revision lineage；
- 仅使用纯 SQLAlchemy 约束（CheckConstraint/UniqueConstraint/Index），
  不含 raw-SQL trigger（PostgreSQL 方言等价性未认证，不新增该风险面）；
- 幂等：proposal/critique/vote 稳定 ID 唯一约束 + task 级幂等键。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260804_1910"
down_revision: str | Sequence[str] | None = "20260804_1900"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored', 'unknown')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', 'media', 'none')"
)
DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
STATE_CHECK = (
    "state IN ('NOT_STARTED', 'PROPOSING', 'CRITIQUING', 'VOTING', "
    "'ARBITRATING', 'REVISION', 'FINALIZED', 'UNRESOLVED', 'CANCELED', 'FAILED')"
)
ROLE_CHECK = (
    "role IN ('diagnosis', 'retrieval', 'planning', 'generation', "
    "'assessment', 'review', 'arbitrator', 'user')"
)
VERDICT_CHECK = (
    "verdict IN ('accept', 'revise', 'regenerate', 'hold', 'unresolved')"
)
REVISION_KIND_CHECK = (
    "kind IN ('accept', 'modify', 'regenerate', 'publish', 'reject')"
)


def upgrade() -> None:
    op.create_table(
        "multi_agent_task",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="multi-agent.dispute.v1",
            nullable=False,
        ),
        sa.Column("generation_task_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("current_round", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("max_rounds", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("budget_used", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("budget_limit", sa.Integer(), server_default=sa.text("18"), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_multi_agent_task_idempotency"),
        sa.ForeignKeyConstraint(["generation_task_id"], ["generation_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(STATE_CHECK, name="ck_multi_agent_task_state"),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_task_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_task_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_task_provider_role"),
    )
    op.create_index(
        "ix_multi_agent_task_generation_task",
        "multi_agent_task",
        ["generation_task_id"],
    )

    op.create_table(
        "multi_agent_proposal",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="proposal.v1", nullable=False),
        sa.Column("proposal_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("participant_call_id", sa.String(length=128), nullable=False),
        sa.Column("claim_summary", sa.String(length=512), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("knowledge_insufficient", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", name="uq_multi_agent_proposal_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(ROLE_CHECK, name="ck_multi_agent_proposal_role"),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_proposal_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_proposal_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_proposal_provider_role"),
        sa.CheckConstraint("round >= 1 AND round <= 3", name="ck_multi_agent_proposal_round"),
    )
    op.create_index("ix_multi_agent_proposal_task_round", "multi_agent_proposal", ["task_id", "round"])

    op.create_table(
        "multi_agent_critique",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="critique.v1", nullable=False),
        sa.Column("critique_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("target_proposal_id", sa.String(length=64), nullable=False),
        sa.Column("critic_role", sa.String(length=32), nullable=False),
        sa.Column("participant_call_id", sa.String(length=128), nullable=False),
        sa.Column("stance", sa.String(length=16), nullable=False),
        sa.Column("targeted_assertions", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("basis_evidence", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("critique_id", name="uq_multi_agent_critique_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "critic_role IN ('diagnosis', 'retrieval', 'planning', 'generation', "
            "'assessment', 'review', 'arbitrator', 'user')",
            name="ck_multi_agent_critique_role",
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_critique_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_critique_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_critique_provider_role"),
        sa.CheckConstraint("round >= 1 AND round <= 3", name="ck_multi_agent_critique_round"),
    )
    op.create_index("ix_multi_agent_critique_task_round", "multi_agent_critique", ["task_id", "round"])

    op.create_table(
        "multi_agent_vote",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="vote.v1", nullable=False),
        sa.Column("vote_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("dispute_id", sa.String(length=64), nullable=True),
        sa.Column("voter_role", sa.String(length=32), nullable=False),
        sa.Column("participant_call_id", sa.String(length=128), nullable=False),
        sa.Column("position", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=512), server_default="", nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("vote_id", name="uq_multi_agent_vote_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "voter_role IN ('diagnosis', 'retrieval', 'planning', 'generation', "
            "'assessment', 'review', 'arbitrator', 'user')",
            name="ck_multi_agent_vote_role",
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_vote_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_vote_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_vote_provider_role"),
        sa.CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_multi_agent_vote_confidence"),
        sa.CheckConstraint("round >= 1 AND round <= 3", name="ck_multi_agent_vote_round"),
    )
    op.create_index("ix_multi_agent_vote_task_round", "multi_agent_vote", ["task_id", "round"])

    op.create_table(
        "multi_agent_dispute",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="dispute.v1", nullable=False),
        sa.Column("dispute_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("topic", sa.String(length=512), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("participants", sa.JSON(), nullable=False),
        sa.Column("opinions", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dispute_id", name="uq_multi_agent_dispute_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "severity IN ('low', 'medium', 'high')",
            name="ck_multi_agent_dispute_severity",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'unresolved', 'escalated')",
            name="ck_multi_agent_dispute_status",
        ),
    )
    op.create_index("ix_multi_agent_dispute_task_round", "multi_agent_dispute", ["task_id", "round"])

    op.create_table(
        "multi_agent_arbitration",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="arbitration.v1", nullable=False),
        sa.Column("arbitration_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("consumed_proposal_ids", sa.JSON(), nullable=False),
        sa.Column("consumed_critique_ids", sa.JSON(), nullable=False),
        sa.Column("consumed_vote_ids", sa.JSON(), nullable=False),
        sa.Column("input_complete", sa.Boolean(), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("rule_basis", sa.JSON(), nullable=False),
        sa.Column("can_start_learning", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("arbitration_id", name="uq_multi_agent_arbitration_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(VERDICT_CHECK, name="ck_multi_agent_arbitration_verdict"),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_arbitration_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_arbitration_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_arbitration_provider_role"),
        sa.CheckConstraint("round >= 1 AND round <= 3", name="ck_multi_agent_arbitration_round"),
    )
    op.create_index("ix_multi_agent_arbitration_task_round", "multi_agent_arbitration", ["task_id", "round"])

    op.create_table(
        "multi_agent_revision",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), server_default="revision.v1", nullable=False),
        sa.Column("revision_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("parent_revision_ids", sa.JSON(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("changed_target", sa.String(length=512), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("user_intervention", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), server_default="offline_rule", nullable=False),
        sa.Column("provider_role", sa.String(length=16), server_default="none", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("revision_id", name="uq_multi_agent_revision_id"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.CheckConstraint(REVISION_KIND_CHECK, name="ck_multi_agent_revision_kind"),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_multi_agent_revision_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_multi_agent_revision_execution_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_multi_agent_revision_provider_role"),
        sa.CheckConstraint("round >= 1 AND round <= 3", name="ck_multi_agent_revision_round"),
    )
    op.create_index("ix_multi_agent_revision_task_round", "multi_agent_revision", ["task_id", "round"])


def downgrade() -> None:
    for table in (
        "multi_agent_revision",
        "multi_agent_arbitration",
        "multi_agent_dispute",
        "multi_agent_vote",
        "multi_agent_critique",
        "multi_agent_proposal",
        "multi_agent_task",
    ):
        op.drop_table(table)
