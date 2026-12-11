"""Stage 11B multi-agent dispute protocol service（持久状态机 + 幂等 + 预算硬上限）。

设计依据：docs/designs/stage11-multi-agent-dispute-schema-v1.md §4-5。

范围边界：
- 本服务是**离线可验证**的状态机与记账层：接收已校验的协议产物（schemas/multi_agent.py）
  并持久化，执行状态转换、轮数/预算硬上限、幂等去重；
- 本服务**不发起任何真实 Provider 调用**（真实多 Agent 调用保持 FORMAL_BLOCKED）；
- 模拟验证通过 mock 替身（tests 中 fake 角色调用）证明 trace 可审计。

核心约束：
- 状态机：NOT_STARTED -> PROPOSING -> CRITIQUING -> VOTING -> ARBITRATING
  -> FINALIZED / UNRESOLVED / REVISION（-> PROPOSING）；任意阶段可 CANCELED/FAILED；
- 终态不可逆；预算耗尽/取消/Provider 失败有稳定终态；
- 每角色每轮最多 1 次独立调用（participant_call_id 唯一 + 服务层记账）；
- 总轮数 <= MAX_COLLABORATION_ROUNDS；预算 budget_used <= budget_limit；
- 幂等：同 proposal_id/critique_id/vote_id/revision_id 返回已存在记录；
- 仲裁只消费已验证输入：input_complete=False 保持 unresolved，且不能覆盖
  canonical 来源、质量门或知识不足状态。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.generation import GenerationTask
from app.models.multi_agent import (
    MultiAgentArbitration,
    MultiAgentCritique,
    MultiAgentDispute,
    MultiAgentProposal,
    MultiAgentRevision,
    MultiAgentRuntimeCheckpoint,
    MultiAgentRuntimeExecution,
    MultiAgentTask,
    MultiAgentVote,
)
from app.services.canonical_hash_service import canonical_sha256 as canonical_json_sha256
from app.schemas.multi_agent import (
    MAX_ARBITRATION_REPAIR_ATTEMPTS,
    MAX_CALLS_PER_ROLE_PER_ROUND,
    MAX_COLLABORATION_ROUNDS,
    Arbitration,
    Critique,
    Dispute,
    Proposal,
    Revision,
    TruthQuad,
    Vote,
)

if TYPE_CHECKING:
    from app.services.generation_runtime import GenerationRuntimeGuard

DEFAULT_BUDGET_LIMIT = 18 * MAX_COLLABORATION_ROUNDS  # 每轮 18 次产物 × 最大 3 轮
MIN_FINALIZATION_PARTICIPANTS = 2
_OFFLINE_PARENT_READY_STATUS = "completed"
_RUNTIME_CHECKPOINT_CONTRACT_VERSION = "multi-agent.runtime-bridge.v1"
_RUNTIME_EXECUTION_CONTRACT_VERSION = "multi-agent.runtime-execution.v1"
_RUNTIME_EXECUTION_CHECKPOINT_CONTRACT_VERSION = (
    "multi-agent.runtime-checkpoint.v1"
)
_RUNTIME_EXECUTION_TERMINAL_STATES = frozenset(
    {"checkpointed", "cancelled", "failed"}
)

# 合法状态转换表（source -> allowed targets）
_STATE_TRANSITIONS: dict[str, frozenset[str]] = {
    "NOT_STARTED": frozenset({"PROPOSING", "CANCELED", "FAILED"}),
    "PROPOSING": frozenset({"CRITIQUING", "REVISION", "CANCELED", "FAILED"}),
    "CRITIQUING": frozenset({"VOTING", "REVISION", "CANCELED", "FAILED"}),
    "VOTING": frozenset({"ARBITRATING", "REVISION", "CANCELED", "FAILED"}),
    "ARBITRATING": frozenset(
        {"FINALIZED", "UNRESOLVED", "REVISION", "CANCELED", "FAILED"}
    ),
    "REVISION": frozenset({"PROPOSING", "CANCELED", "FAILED"}),
    "FINALIZED": frozenset(),
    "UNRESOLVED": frozenset(),
    "CANCELED": frozenset(),
    "FAILED": frozenset(),
}

_TERMINAL_STATES = frozenset({"FINALIZED", "UNRESOLVED", "CANCELED", "FAILED"})

_ROLE_BUDGET_COST = 1


class MultiAgentProtocolError(Exception):
    """协议层错误（状态非法 / 预算耗尽 / 轮数超限 / 幂等冲突）。"""


class MultiAgentStateError(MultiAgentProtocolError):
    """非法状态转换。"""


class MultiAgentBudgetError(MultiAgentProtocolError):
    """预算或轮数硬上限。"""


class MultiAgentIdempotentConflict(MultiAgentProtocolError):
    """稳定 ID 重复（应返回已存在记录而非冲突；此处仅为内部记账保护）。"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _require_active(task: MultiAgentTask) -> None:
    if task.state in _TERMINAL_STATES:
        raise MultiAgentStateError(f"task already terminal: {task.state}")


def _require_completed_generation_task(
    db: Session,
    *,
    generation_task_id: int,
) -> GenerationTask:
    """Fail closed until a leased multi-agent executor exists.

    Stage 11B currently persists/replays *offline* collaboration artifacts; it
    does not own a Stage 4 worker lease, checkpoint sequence, or Provider
    budget reservation.  Allowing it to mutate a ``created``/``running``
    GenerationTask would therefore race the real worker without a fence.  The
    only safe public path is a completed parent task (the API's demo trace is
    post-generation).  The separate server-owned runtime bridge below is the
    only exception, and it must present an actual ``GenerationRuntimeGuard``.
    """
    generation_task = db.get(GenerationTask, generation_task_id)
    if generation_task is None:
        raise MultiAgentProtocolError("generation task not found")
    status = str(generation_task.status or "").strip().lower()
    if status != _OFFLINE_PARENT_READY_STATUS:
        raise MultiAgentStateError(
            "linked generation task must be completed before offline "
            f"collaboration; current status={status or 'unknown'}"
        )
    return generation_task


def _assert_generation_task_ready(
    db: Session,
    *,
    generation_task_id: int,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> GenerationTask:
    """Authorize a write against either the offline or the leased runtime path.

    The public demo path deliberately has no worker lease, so it remains limited
    to a completed parent task.  A server-owned worker may instead provide the
    exact Stage 4 guard it acquired; the conditional no-op write inside
    ``assert_runtime_guard`` makes the fencing predicate part of this same
    transaction.  A client never supplies this guard through HTTP.
    """
    if runtime_guard is None:
        return _require_completed_generation_task(
            db, generation_task_id=generation_task_id
        )
    if int(runtime_guard.task_id) != int(generation_task_id):
        raise MultiAgentStateError("generation_runtime_guard_task_mismatch")
    from app.services.generation_runtime import (
        GenerationRuntimeError,
        assert_runtime_guard,
    )

    try:
        return assert_runtime_guard(db, guard=runtime_guard)
    except GenerationRuntimeError as exc:
        # Keep the Stage 4 safe reason code visible to the protocol caller
        # without leaking a lease token or worker identity.
        raise MultiAgentStateError(str(exc)) from exc


def _assert_linked_generation_task_ready(
    db: Session,
    task: MultiAgentTask,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> GenerationTask:
    return _assert_generation_task_ready(
        db,
        generation_task_id=task.generation_task_id,
        runtime_guard=runtime_guard,
    )


def _check_round_and_budget(
    task: MultiAgentTask,
    *,
    target_round: int,
    budget_cost: int = _ROLE_BUDGET_COST,
) -> None:
    if target_round > task.max_rounds:
        raise MultiAgentBudgetError(
            f"round {target_round} exceeds max_rounds {task.max_rounds}"
        )
    if task.budget_used + budget_cost > task.budget_limit:
        raise MultiAgentBudgetError(
            f"budget exhausted: {task.budget_used}/{task.budget_limit}"
        )


def _assert_truth_matches_task(task: MultiAgentTask, truth: TruthQuad) -> None:
    """Protocol artifacts inherit immutable task truth; callers cannot relabel them."""
    mismatches = [
        field
        for field in ("data_scope", "execution_mode", "provider_role")
        if getattr(truth, field) != getattr(task, field)
    ]
    if mismatches:
        detail = ", ".join(
            f"{field}={getattr(truth, field)!r} (task={getattr(task, field)!r})"
            for field in mismatches
        )
        raise MultiAgentProtocolError(
            "artifact truth must be derived from its task, not supplied by caller: " + detail
        )


def _idempotent_row_for_round(
    row: Any,
    *,
    incoming_round: int,
    artifact_kind: str,
) -> Any:
    """Return a genuine replay, but reject a stable ID reused across rounds."""
    if int(row.round) != int(incoming_round):
        raise MultiAgentIdempotentConflict(
            f"{artifact_kind} stable ID already belongs to a different round"
        )
    return row


def _transition(
    db: Session,
    task: MultiAgentTask,
    *,
    target: str,
) -> MultiAgentTask:
    allowed = _STATE_TRANSITIONS.get(task.state, frozenset())
    if target not in allowed:
        raise MultiAgentStateError(
            f"invalid transition {task.state} -> {target}"
        )
    task.state = target
    task.updated_at = utc_now()
    if target in _TERMINAL_STATES:
        task.finalized_at = utc_now()
    db.flush()
    return task


def create_multi_agent_task(
    db: Session,
    *,
    generation_task_id: int,
    data_scope: str = "demo",
    execution_mode: str = "offline_rule",
    provider_role: str = "none",
    idempotency_key: str | None = None,
    budget_limit: int = DEFAULT_BUDGET_LIMIT,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentTask:
    """创建协作任务（幂等：同 idempotency_key 返回已存在任务）。"""
    if idempotency_key:
        existing = db.scalar(
            select(MultiAgentTask).where(
                MultiAgentTask.generation_task_id == generation_task_id,
                MultiAgentTask.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return existing
    _assert_generation_task_ready(
        db,
        generation_task_id=generation_task_id,
        runtime_guard=runtime_guard,
    )
    task = MultiAgentTask(
        contract_version="multi-agent.dispute.v1",
        generation_task_id=generation_task_id,
        state="NOT_STARTED",
        current_round=0,
        idempotency_key=idempotency_key,
        max_rounds=MAX_COLLABORATION_ROUNDS,
        budget_used=0,
        budget_limit=budget_limit,
        data_scope=data_scope,
        execution_mode=execution_mode,
        provider_role=provider_role,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    db.add(task)
    db.flush()
    return task


def start_collaboration(
    db: Session,
    task_id: int,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentTask:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    if task.state == "PROPOSING" and task.current_round >= 1:
        return task  # 已开始（幂等）
    if task.state == "NOT_STARTED":
        task.current_round = 1
    return _transition(db, task, target="PROPOSING")


def submit_proposal(
    db: Session,
    task_id: int,
    proposal: Proposal,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentProposal:
    """提交独立提案（幂等：同 proposal_id 返回已存在；每角色每轮 1 次）。"""
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentProposal).where(
            MultiAgentProposal.task_id == task.id,
            MultiAgentProposal.proposal_id == proposal.proposal_id
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=proposal.round,
            artifact_kind="proposal",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    _assert_truth_matches_task(task, proposal.truth)
    if task.state not in ("PROPOSING", "REVISION"):
        raise MultiAgentStateError(
            f"proposal not allowed in state {task.state}"
        )
    if task.current_round != proposal.round:
        raise MultiAgentStateError(
            f"proposal round {proposal.round} != current round {task.current_round}"
        )
    _check_round_and_budget(task, target_round=proposal.round)
    _ensure_call_id_unique(db, task_id=task.id, call_id=proposal.participant_call_id)
    _ensure_role_slot(db, task_id=task.id, round=proposal.round, role=proposal.role, kind="proposal")
    row = MultiAgentProposal(
        contract_version="proposal.v1",
        proposal_id=proposal.proposal_id,
        task_id=task.id,
        round=proposal.round,
        role=proposal.role,
        participant_call_id=proposal.participant_call_id,
        claim_summary=proposal.claim_summary,
        content=proposal.content,
        evidence_refs=list(proposal.evidence_refs),
        knowledge_insufficient=proposal.knowledge_insufficient,
        content_hash=proposal.content_hash,
        submitted_at=proposal.submitted_at,
        data_scope=proposal.truth.data_scope,
        execution_mode=proposal.truth.execution_mode,
        provider_role=proposal.truth.provider_role,
    )
    db.add(row)
    task.budget_used += _ROLE_BUDGET_COST
    task.updated_at = utc_now()
    db.flush()
    return row


def submit_critique(
    db: Session,
    task_id: int,
    critique: Critique,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentCritique:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentCritique).where(
            MultiAgentCritique.task_id == task.id,
            MultiAgentCritique.critique_id == critique.critique_id
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=critique.round,
            artifact_kind="critique",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    _assert_truth_matches_task(task, critique.truth)
    if task.state != "CRITIQUING":
        raise MultiAgentStateError(
            f"critique not allowed in state {task.state}"
        )
    if task.current_round != critique.round:
        raise MultiAgentStateError(
            f"critique round {critique.round} != current round {task.current_round}"
        )
    # Critique 只能针对本任务内已提交的 Proposal
    target = db.scalar(
        select(MultiAgentProposal).where(
            MultiAgentProposal.task_id == task.id,
            MultiAgentProposal.proposal_id == critique.target_proposal_id,
        )
    )
    if target is None:
        raise MultiAgentProtocolError(
            f"critique targets unknown proposal {critique.target_proposal_id}"
        )
    if target.round != critique.round:
        raise MultiAgentProtocolError(
            "critique target proposal must belong to the same task round"
        )
    if target.role == critique.critic_role:
        raise MultiAgentProtocolError(
            "critique must come from a different participant role than its proposal"
        )
    _check_round_and_budget(task, target_round=critique.round)
    _ensure_call_id_unique(db, task_id=task.id, call_id=critique.participant_call_id)
    _ensure_role_slot(db, task_id=task.id, round=critique.round, role=critique.critic_role, kind="critique")
    row = MultiAgentCritique(
        contract_version="critique.v1",
        critique_id=critique.critique_id,
        task_id=task.id,
        round=critique.round,
        target_proposal_id=critique.target_proposal_id,
        critic_role=critique.critic_role,
        participant_call_id=critique.participant_call_id,
        stance=critique.stance,
        targeted_assertions=list(critique.targeted_assertions),
        reason=critique.reason,
        basis_evidence=list(critique.basis_evidence),
        content_hash=critique.content_hash,
        data_scope=critique.truth.data_scope,
        execution_mode=critique.truth.execution_mode,
        provider_role=critique.truth.provider_role,
    )
    db.add(row)
    task.budget_used += _ROLE_BUDGET_COST
    task.updated_at = utc_now()
    db.flush()
    return row


def submit_vote(
    db: Session,
    task_id: int,
    vote: Vote,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentVote:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentVote).where(
            MultiAgentVote.task_id == task.id,
            MultiAgentVote.vote_id == vote.vote_id,
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=vote.round,
            artifact_kind="vote",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    _assert_truth_matches_task(task, vote.truth)
    if task.state != "VOTING":
        raise MultiAgentStateError(f"vote not allowed in state {task.state}")
    if task.current_round != vote.round:
        raise MultiAgentStateError(
            f"vote round {vote.round} != current round {task.current_round}"
        )
    if vote.dispute_id is not None:
        dispute = db.scalar(
            select(MultiAgentDispute).where(
                MultiAgentDispute.task_id == task.id,
                MultiAgentDispute.dispute_id == vote.dispute_id,
                MultiAgentDispute.round == vote.round,
            )
        )
        if dispute is None:
            raise MultiAgentProtocolError(
                "vote dispute_id must reference a dispute in the current task round"
            )
    _check_round_and_budget(task, target_round=vote.round)
    _ensure_call_id_unique(db, task_id=task.id, call_id=vote.participant_call_id)
    _ensure_role_slot(db, task_id=task.id, round=vote.round, role=vote.voter_role, kind="vote")
    row = MultiAgentVote(
        contract_version="vote.v1",
        vote_id=vote.vote_id,
        task_id=task.id,
        round=vote.round,
        dispute_id=vote.dispute_id,
        voter_role=vote.voter_role,
        participant_call_id=vote.participant_call_id,
        position=vote.position,
        reason=vote.reason,
        confidence=vote.confidence,
        evidence_refs=list(vote.evidence_refs),
        data_scope=vote.truth.data_scope,
        execution_mode=vote.truth.execution_mode,
        provider_role=vote.truth.provider_role,
    )
    db.add(row)
    task.budget_used += _ROLE_BUDGET_COST
    task.updated_at = utc_now()
    db.flush()
    return row


def submit_dispute(
    db: Session,
    task_id: int,
    dispute: Dispute,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentDispute:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentDispute).where(
            MultiAgentDispute.task_id == task.id,
            MultiAgentDispute.dispute_id == dispute.dispute_id
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=dispute.round,
            artifact_kind="dispute",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    if task.state not in ("CRITIQUING", "VOTING", "ARBITRATING"):
        raise MultiAgentStateError(
            f"dispute not allowed in state {task.state}"
        )
    if task.current_round != dispute.round:
        raise MultiAgentStateError(
            f"dispute round {dispute.round} != current round {task.current_round}"
        )
    row = MultiAgentDispute(
        contract_version="dispute.v1",
        dispute_id=dispute.dispute_id,
        task_id=task.id,
        round=dispute.round,
        topic=dispute.topic,
        severity=dispute.severity,
        participants=list(dispute.participants),
        opinions=dict(dispute.opinions),
        evidence=list(dispute.evidence),
        status=dispute.status,
    )
    db.add(row)
    db.flush()
    return row


def arbitrate(
    db: Session,
    task_id: int,
    arbitration: Arbitration,
    *,
    repair_attempt: int = 0,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentArbitration:
    """仲裁：只消费已验证输入，缺证据保持 unresolved（合同层已强制）。

    - consumed_proposal_ids / consumed_vote_ids 必须存在且属于本任务；
    - repair_attempt 超过 MAX_ARBITRATION_REPAIR_ATTEMPTS 时拒绝重算；
    - 不覆盖 canonical 来源 / 质量门 / 知识不足（由上层 fail-closed 判定）。
    """
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentArbitration).where(
            MultiAgentArbitration.task_id == task.id,
            MultiAgentArbitration.arbitration_id == arbitration.arbitration_id
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=arbitration.round,
            artifact_kind="arbitration",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    _assert_truth_matches_task(task, arbitration.truth)
    if task.state != "ARBITRATING":
        raise MultiAgentStateError(
            f"arbitration not allowed in state {task.state}"
        )
    if repair_attempt > MAX_ARBITRATION_REPAIR_ATTEMPTS:
        raise MultiAgentBudgetError("arbitration repair attempts exhausted")
    _check_round_and_budget(task, target_round=arbitration.round)
    if task.current_round != arbitration.round:
        raise MultiAgentStateError(
            f"arbitration round {arbitration.round} != current round {task.current_round}"
        )
    _validate_consumed(db, task.id, arbitration)
    # 审查 #5（P0）修复：仲裁 fail-closed 门禁——证据链不完整时强制降级，
    # 即使调用方声明 accept / can_start_learning=True 也不放行。
    gate_blockers = _arbitration_gate_blockers(db, task.id, arbitration)
    if gate_blockers:
        arbitration = arbitration.model_copy(
            update={
                "verdict": "unresolved",
                "can_start_learning": False,
                "reason": "; ".join(gate_blockers),
                "rule_basis": list(arbitration.rule_basis) + ["fail_closed:gate"],
            }
        )
    elif arbitration.verdict != "accept" or not arbitration.input_complete:
        # `hold`/`revise`/`regenerate` are governance decisions, never an
        # implicit learning unlock merely because their input is complete.
        arbitration = arbitration.model_copy(
            update={"can_start_learning": False}
        )
    elif not arbitration.can_start_learning:
        arbitration = arbitration.model_copy(
            update={
                "verdict": "unresolved",
                "can_start_learning": False,
                "reason": arbitration.reason + "; accept lacks learning eligibility",
                "rule_basis": list(arbitration.rule_basis) + ["fail_closed:eligibility"],
            }
        )
    row = MultiAgentArbitration(
        contract_version="arbitration.v1",
        arbitration_id=arbitration.arbitration_id,
        task_id=task.id,
        round=arbitration.round,
        consumed_proposal_ids=list(arbitration.consumed_proposal_ids),
        consumed_critique_ids=list(arbitration.consumed_critique_ids),
        consumed_vote_ids=list(arbitration.consumed_vote_ids),
        input_complete=arbitration.input_complete,
        verdict=arbitration.verdict,
        reason=arbitration.reason,
        rule_basis=list(arbitration.rule_basis),
        can_start_learning=arbitration.can_start_learning,
        data_scope=arbitration.truth.data_scope,
        execution_mode=arbitration.truth.execution_mode,
        provider_role=arbitration.truth.provider_role,
    )
    db.add(row)
    task.budget_used += _ROLE_BUDGET_COST
    task.updated_at = utc_now()
    db.flush()
    if (
        arbitration.input_complete
        and arbitration.verdict == "accept"
        and arbitration.can_start_learning
    ):
        _transition(db, task, target="FINALIZED")
    elif arbitration.verdict in {"revise", "regenerate"}:
        _transition(db, task, target="REVISION")
    else:
        _transition(db, task, target="UNRESOLVED")
    return row


def create_revision(
    db: Session,
    task_id: int,
    revision: Revision,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentRevision:
    """用户干预 / Agent 修订 → 新 revision（append-only lineage），不修改正在执行的调用。"""
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    existing = db.scalar(
        select(MultiAgentRevision).where(
            MultiAgentRevision.task_id == task.id,
            MultiAgentRevision.revision_id == revision.revision_id
        )
    )
    if existing is not None:
        return _idempotent_row_for_round(
            existing,
            incoming_round=revision.round,
            artifact_kind="revision",
        )
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    _assert_truth_matches_task(task, revision.truth)
    row = MultiAgentRevision(
        contract_version="revision.v1",
        revision_id=revision.revision_id,
        task_id=task.id,
        parent_revision_ids=list(revision.parent_revision_ids),
        round=revision.round,
        kind=revision.kind,
        changed_target=revision.changed_target,
        source=revision.source,
        content_hash=revision.content_hash,
        user_intervention=revision.user_intervention,
        data_scope=revision.truth.data_scope,
        execution_mode=revision.truth.execution_mode,
        provider_role=revision.truth.provider_role,
    )
    db.add(row)
    task.updated_at = utc_now()
    db.flush()
    if task.state in ("VOTING", "ARBITRATING", "CRITIQUING", "PROPOSING"):
        _transition(db, task, target="REVISION")
    return row


def advance_stage(
    db: Session,
    task_id: int,
    *,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentTask:
    """推进到下一阶段：PROPOSING -> CRITIQUING -> VOTING -> ARBITRATING。

    ARBITRATING 为收口阶段，由 arbitrate() 决定 FINALIZED/UNRESOLVED/REVISION；
    终态与 NOT_STARTED 不能 advance。
    """
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    next_state = {
        "PROPOSING": "CRITIQUING",
        "CRITIQUING": "VOTING",
        "VOTING": "ARBITRATING",
    }.get(task.state)
    if next_state is None:
        raise MultiAgentStateError(f"cannot advance from state {task.state}")
    return _transition(db, task, target=next_state)


def cancel_task(
    db: Session,
    task_id: int,
    *,
    reason: str = "cancelled",
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentTask:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    return _transition(db, task, target="CANCELED")


def fail_task(
    db: Session,
    task_id: int,
    *,
    reason: str = "failed",
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> MultiAgentTask:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    _require_active(task)
    _assert_linked_generation_task_ready(db, task, runtime_guard=runtime_guard)
    return _transition(db, task, target="FAILED")


def _ensure_call_id_unique(
    db: Session,
    *,
    task_id: int,
    call_id: str,
) -> None:
    """同一任务内 participant_call_id 全局唯一（独立调用身份不可复用/拆角色）。"""
    for table, column in (
        (MultiAgentProposal, MultiAgentProposal.participant_call_id),
        (MultiAgentCritique, MultiAgentCritique.participant_call_id),
        (MultiAgentVote, MultiAgentVote.participant_call_id),
    ):
        existing = db.scalar(
            select(table.id).where(
                table.task_id == task_id,
                column == call_id,
            )
        )
        if existing is not None:
            raise MultiAgentIdempotentConflict(
                f"participant_call_id {call_id} already used in this task"
            )


def _ensure_role_slot(
    db: Session,
    *,
    task_id: int,
    round: int,
    role: str,
    kind: str,
) -> None:
    """每阶段（proposal/critique/vote）内每角色每轮最多 1 次独立产物。

    跨阶段总调用数由预算（budget_used/budget_limit）硬上限约束。
    """
    if kind == "proposal":
        table = MultiAgentProposal
        role_column = MultiAgentProposal.role
    elif kind == "critique":
        table = MultiAgentCritique
        role_column = MultiAgentCritique.critic_role
    else:
        table = MultiAgentVote
        role_column = MultiAgentVote.voter_role
    existing = db.scalar(
        select(table.id).where(
            table.task_id == task_id,
            table.round == round,
            role_column == role,
        )
    )
    if existing is not None:
        raise MultiAgentBudgetError(
            f"role {role} already submitted {kind} in round {round}"
        )


def _validate_consumed(
    db: Session,
    task_id: int,
    arbitration: Arbitration,
) -> None:
    for proposal_id in arbitration.consumed_proposal_ids:
        if (
            db.scalar(
                select(MultiAgentProposal.id).where(
                    MultiAgentProposal.task_id == task_id,
                    MultiAgentProposal.proposal_id == proposal_id,
                    MultiAgentProposal.round == arbitration.round,
                )
            )
            is None
        ):
            raise MultiAgentProtocolError(
                f"arbitration consumes unknown proposal {proposal_id}"
            )
    for critique_id in arbitration.consumed_critique_ids:
        if (
            db.scalar(
                select(MultiAgentCritique.id).where(
                    MultiAgentCritique.task_id == task_id,
                    MultiAgentCritique.critique_id == critique_id,
                    MultiAgentCritique.round == arbitration.round,
                )
            )
            is None
        ):
            raise MultiAgentProtocolError(
                f"arbitration consumes unknown critique {critique_id}"
            )
    for vote_id in arbitration.consumed_vote_ids:
        if (
            db.scalar(
                select(MultiAgentVote.id).where(
                    MultiAgentVote.task_id == task_id,
                    MultiAgentVote.vote_id == vote_id,
                    MultiAgentVote.round == arbitration.round,
                )
            )
            is None
        ):
            raise MultiAgentProtocolError(
                f"arbitration consumes unknown vote {vote_id}"
            )


def _arbitration_gate_blockers(
    db: Session,
    task_id: int,
    arbitration: Arbitration,
) -> list[str]:
    """仲裁 fail-closed 门禁（审查 #5 P0 修复）。

    即使调用方声明 verdict=accept / can_start_learning=True，只要证据链不完整
    就强制降级：
    - 任一 consumed proposal 标记 knowledge_insufficient → 不得通过；
    - 任一 consumed proposal 无证据引用（无来源）→ 不得通过；
    - 任一 consumed proposal 无任何 critique 覆盖 → 不得通过；
    - 一人一提案/一票不能伪装为多智能体最终结论；
    - 无法形成独立参与者与严格多数的 approve quorum → 不得通过。
    返回空列表表示门禁通过。
    """
    blockers: list[str] = []
    if not arbitration.consumed_proposal_ids:
        return ["arbitration consumes no proposals"]
    if not arbitration.consumed_critique_ids:
        blockers.append("arbitration consumes no critiques")
    consumed_proposals = list(
        db.scalars(
            select(MultiAgentProposal).where(
                MultiAgentProposal.task_id == task_id,
                MultiAgentProposal.round == arbitration.round,
                MultiAgentProposal.proposal_id.in_(arbitration.consumed_proposal_ids),
            )
        )
    )
    consumed_critiques = list(
        db.scalars(
            select(MultiAgentCritique).where(
                MultiAgentCritique.task_id == task_id,
                MultiAgentCritique.round == arbitration.round,
                MultiAgentCritique.critique_id.in_(arbitration.consumed_critique_ids),
            )
        )
    )
    proposal_by_id = {proposal.proposal_id: proposal for proposal in consumed_proposals}
    if len(proposal_by_id) < MIN_FINALIZATION_PARTICIPANTS:
        blockers.append(
            "finalization quorum requires at least two independent proposals"
        )
    if (
        len({proposal.role for proposal in consumed_proposals})
        < MIN_FINALIZATION_PARTICIPANTS
    ):
        blockers.append(
            "finalization quorum requires at least two independent proposal roles"
        )
    for proposal_id in arbitration.consumed_proposal_ids:
        proposal = proposal_by_id.get(proposal_id)
        if proposal is None:
            blockers.append(f"unknown proposal {proposal_id}")
            continue
        if proposal.knowledge_insufficient:
            blockers.append(f"proposal {proposal_id} is knowledge_insufficient")
        if not proposal.evidence_refs:
            blockers.append(f"proposal {proposal_id} has no evidence refs")
        elif not _has_verified_canonical_evidence(
            db, proposal.evidence_refs, data_scope=proposal.data_scope
        ):
            blockers.append(
                f"proposal {proposal_id} has no verified canonical chunk evidence"
            )
        proposal_critiques = [
            critique
            for critique in consumed_critiques
            if critique.target_proposal_id == proposal_id
        ]
        if not proposal_critiques:
            blockers.append(
                f"proposal {proposal_id} has no consumed critique coverage"
            )
        elif any(
            critique.critic_role == proposal.role for critique in proposal_critiques
        ):
            blockers.append(
                f"proposal {proposal_id} has self-critique instead of independent coverage"
            )
    consumed_votes = list(
        db.scalars(
            select(MultiAgentVote).where(
                MultiAgentVote.task_id == task_id,
                MultiAgentVote.round == arbitration.round,
                MultiAgentVote.vote_id.in_(arbitration.consumed_vote_ids),
            )
        )
    )
    participating_votes = [
        vote for vote in consumed_votes if vote.position != "abstain"
    ]
    if len(participating_votes) < MIN_FINALIZATION_PARTICIPANTS:
        blockers.append(
            "finalization quorum requires at least two non-abstaining votes"
        )
    if (
        len({vote.voter_role for vote in participating_votes})
        < MIN_FINALIZATION_PARTICIPANTS
    ):
        blockers.append(
            "finalization quorum requires at least two independent voter roles"
        )
    approve_count = sum(
        1 for vote in participating_votes if vote.position == "approve"
    )
    if approve_count == 0:
        blockers.append("no approving vote (quality gate not passed)")
    elif approve_count * 2 <= len(participating_votes):
        blockers.append("approval quorum not reached")
    return blockers


def _has_verified_canonical_evidence(
    db: Session,
    evidence_refs: list[Any],
    *,
    data_scope: str,
) -> bool:
    """Resolve explicit ``canonical_chunk:<id>`` receipts fail-closed.

    Free-form labels such as ``chunk-001`` are presentation text, not lineage.
    An eligible arbitration needs at least one persisted, verified canonical
    chunk in the same data scope.  Course-to-KB binding is enforced by the
    higher-level runtime once that persistent relation is available; this
    guard intentionally refuses to infer one from a label.
    """
    from app.models.knowledge import CanonicalChunk

    for ref in evidence_refs:
        if not isinstance(ref, str) or not ref.startswith("canonical_chunk:"):
            continue
        raw_id = ref.removeprefix("canonical_chunk:")
        if not raw_id.isdecimal() or int(raw_id) < 1:
            continue
        chunk = db.get(CanonicalChunk, int(raw_id))
        if (
            chunk is not None
            and chunk.data_scope == data_scope
            and chunk.verification_status == "verified"
        ):
            return True
    return False


def collaboration_snapshot(
    db: Session,
    task_id: int,
) -> dict[str, Any]:
    """协作过程只读快照（UI/API 用；内部字段脱敏由 API 层处理）。"""
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    return {
        "task_id": task.id,
        "contract_version": task.contract_version,
        "state": task.state,
        "current_round": task.current_round,
        "max_rounds": task.max_rounds,
        "budget_used": task.budget_used,
        "budget_limit": task.budget_limit,
        "data_scope": task.data_scope,
        "execution_mode": task.execution_mode,
        "provider_role": task.provider_role,
        "finalized_at": task.finalized_at.isoformat() if task.finalized_at else None,
        "proposals": [
            {
                "proposal_id": row.proposal_id,
                "round": row.round,
                "role": row.role,
                "claim_summary": row.claim_summary,
                "evidence_refs": list(row.evidence_refs),
                "knowledge_insufficient": row.knowledge_insufficient,
                "execution_mode": row.execution_mode,
                "provider_role": row.provider_role,
            }
            for row in db.scalars(
                select(MultiAgentProposal)
                .where(MultiAgentProposal.task_id == task.id)
                .order_by(MultiAgentProposal.round, MultiAgentProposal.id)
            )
        ],
        "critiques": [
            {
                "critique_id": row.critique_id,
                "round": row.round,
                "target_proposal_id": row.target_proposal_id,
                "critic_role": row.critic_role,
                "stance": row.stance,
                "execution_mode": row.execution_mode,
            }
            for row in db.scalars(
                select(MultiAgentCritique)
                .where(MultiAgentCritique.task_id == task.id)
                .order_by(MultiAgentCritique.round, MultiAgentCritique.id)
            )
        ],
        "votes": [
            {
                "vote_id": row.vote_id,
                "round": row.round,
                "voter_role": row.voter_role,
                "position": row.position,
                "confidence": row.confidence,
            }
            for row in db.scalars(
                select(MultiAgentVote)
                .where(MultiAgentVote.task_id == task.id)
                .order_by(MultiAgentVote.round, MultiAgentVote.id)
            )
        ],
        "disputes": [
            {
                "dispute_id": row.dispute_id,
                "round": row.round,
                "topic": row.topic,
                "severity": row.severity,
                "status": row.status,
            }
            for row in db.scalars(
                select(MultiAgentDispute)
                .where(MultiAgentDispute.task_id == task.id)
                .order_by(MultiAgentDispute.round, MultiAgentDispute.id)
            )
        ],
        "arbitration": None,
        "revisions": [
            {
                "revision_id": row.revision_id,
                "round": row.round,
                "kind": row.kind,
                "changed_target": row.changed_target,
                "user_intervention": row.user_intervention,
            }
            for row in db.scalars(
                select(MultiAgentRevision)
                .where(MultiAgentRevision.task_id == task.id)
                .order_by(MultiAgentRevision.round, MultiAgentRevision.id)
            )
        ],
    }


def _validate_runtime_checkpoint_boundary(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    checkpoint_context: Mapping[str, Any],
) -> tuple[GenerationTask, str, int]:
    """Validate the one safe bridge point in the normal Stage 4 pipeline."""
    from app.services.generation_runtime import (
        GENERATION_STAGE_CODES,
        load_latest_checkpoint,
    )

    parent = _assert_linked_generation_task_ready(
        db,
        task,
        runtime_guard=runtime_guard,
    )
    expected_stage = GENERATION_STAGE_CODES[-1]
    previous_stage = GENERATION_STAGE_CODES[-2]
    if not set(GENERATION_STAGE_CODES).issubset(checkpoint_context):
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_context_incomplete"
        )
    if str(parent.current_stage or "") != expected_stage:
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_requires_decision_stage"
        )
    latest = load_latest_checkpoint(
        db,
        task_id=parent.id,
        stage_codes=GENERATION_STAGE_CODES,
    )
    if (
        latest is None
        or latest.sequence != len(GENERATION_STAGE_CODES) - 1
        or latest.stage_code != previous_stage
    ):
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_requires_review_checkpoint"
        )
    return parent, expected_stage, len(GENERATION_STAGE_CODES)


def _append_runtime_execution_checkpoint(
    db: Session,
    *,
    execution: MultiAgentRuntimeExecution,
    task: MultiAgentTask,
    parent: GenerationTask,
    event: str,
) -> MultiAgentRuntimeCheckpoint:
    """Append an immutable audit/recovery record without lease credentials."""
    sequence = int(execution.last_checkpoint_sequence or 0) + 1
    snapshot = collaboration_snapshot(db, task.id)
    context_hash = str((execution.resume_cursor or {}).get("generation_context_hash") or "")
    payload = {
        "contract_version": _RUNTIME_EXECUTION_CHECKPOINT_CONTRACT_VERSION,
        "event": event,
        "execution_id": execution.id,
        "multi_agent_task_id": task.id,
        "generation_task_id": parent.id,
        "checkpoint_stage_code": execution.checkpoint_stage_code,
        "checkpoint_sequence": int(execution.checkpoint_sequence),
        "lease_epoch": int(execution.lease_epoch),
        "protocol_state": execution.state,
        "generation_context_hash": context_hash,
        "runtime_budget": {
            "provider_request_count": int(parent.provider_request_count or 0),
            "provider_request_limit": parent.provider_request_limit,
            "model_repair_count": int(parent.model_repair_count or 0),
            "model_repair_limit": parent.model_repair_limit,
            "multi_agent_budget_used": int(task.budget_used or 0),
            "multi_agent_budget_limit": int(task.budget_limit or 0),
        },
        "trace": snapshot,
    }
    content_hash = canonical_json_sha256(payload)
    row = MultiAgentRuntimeCheckpoint(
        contract_version=_RUNTIME_EXECUTION_CHECKPOINT_CONTRACT_VERSION,
        execution_id=execution.id,
        generation_task_id=parent.id,
        sequence=sequence,
        lease_epoch=int(execution.lease_epoch),
        protocol_state=execution.state,
        current_round=int(task.current_round or 0),
        budget_used=int(task.budget_used or 0),
        budget_limit=int(task.budget_limit or 0),
        payload=payload,
        content_hash=content_hash,
    )
    db.add(row)
    cursor = dict(execution.resume_cursor or {})
    cursor.update(
        {
            "protocol_state": task.state,
            "current_round": int(task.current_round or 0),
            "budget_used": int(task.budget_used or 0),
            "last_event": event,
        }
    )
    execution.last_checkpoint_sequence = sequence
    execution.checkpoint_hash = content_hash
    execution.resume_cursor = cursor
    execution.updated_at = utc_now()
    db.flush()
    return row


def _assert_runtime_execution_writable(
    db: Session,
    *,
    execution: MultiAgentRuntimeExecution,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
) -> GenerationTask:
    parent = _assert_linked_generation_task_ready(
        db,
        task,
        runtime_guard=runtime_guard,
    )
    if execution.multi_agent_task_id != task.id or execution.generation_task_id != parent.id:
        raise MultiAgentStateError("multi_agent_runtime_execution_binding_mismatch")
    if int(execution.lease_epoch) != int(runtime_guard.lease_epoch):
        raise MultiAgentStateError("multi_agent_runtime_execution_epoch_mismatch")
    if execution.state == "cancel_requested":
        raise MultiAgentStateError("multi_agent_runtime_cancel_requested")
    if execution.state in _RUNTIME_EXECUTION_TERMINAL_STATES:
        raise MultiAgentStateError("multi_agent_runtime_execution_terminal")
    return parent


def begin_runtime_execution(
    db: Session,
    *,
    task_id: int,
    runtime_guard: GenerationRuntimeGuard,
    checkpoint_context: Mapping[str, Any],
) -> MultiAgentRuntimeExecution:
    """Create or safely reclaim the durable bridge execution record.

    The lease token stays solely on ``GenerationTask``.  If a worker recovers
    after expiry, it first obtains a new Stage 4 guard and then records only
    the new epoch here.
    """
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    parent, stage_code, stage_sequence = _validate_runtime_checkpoint_boundary(
        db,
        task=task,
        runtime_guard=runtime_guard,
        checkpoint_context=checkpoint_context,
    )
    context_hash = canonical_json_sha256(dict(checkpoint_context))
    execution = db.scalar(
        select(MultiAgentRuntimeExecution).where(
            MultiAgentRuntimeExecution.multi_agent_task_id == task.id
        )
    )
    if execution is None:
        execution = MultiAgentRuntimeExecution(
            contract_version=_RUNTIME_EXECUTION_CONTRACT_VERSION,
            multi_agent_task_id=task.id,
            generation_task_id=parent.id,
            checkpoint_stage_code=stage_code,
            checkpoint_sequence=stage_sequence,
            lease_epoch=int(runtime_guard.lease_epoch),
            state="running",
            resume_cursor={"generation_context_hash": context_hash},
        )
        db.add(execution)
        db.flush()
        _append_runtime_execution_checkpoint(
            db,
            execution=execution,
            task=task,
            parent=parent,
            event="runtime_started",
        )
        return execution

    if (
        execution.generation_task_id != parent.id
        or execution.checkpoint_stage_code != stage_code
        or int(execution.checkpoint_sequence) != stage_sequence
    ):
        raise MultiAgentStateError("multi_agent_runtime_execution_binding_mismatch")
    if int(execution.lease_epoch) > int(runtime_guard.lease_epoch):
        raise MultiAgentStateError("multi_agent_runtime_execution_epoch_regression")
    if execution.state in {"cancelled", "failed"}:
        raise MultiAgentStateError("multi_agent_runtime_execution_terminal")
    if execution.state == "checkpointed":
        return execution
    if int(execution.lease_epoch) < int(runtime_guard.lease_epoch):
        execution.lease_epoch = int(runtime_guard.lease_epoch)
        execution.updated_at = utc_now()
        cursor = dict(execution.resume_cursor or {})
        cursor["generation_context_hash"] = context_hash
        execution.resume_cursor = cursor
        _append_runtime_execution_checkpoint(
            db,
            execution=execution,
            task=task,
            parent=parent,
            event=(
                "lease_reclaimed_cancel_requested"
                if execution.state == "cancel_requested"
                else "lease_reclaimed"
            ),
        )
    return execution


def request_runtime_cancellation(
    db: Session,
    *,
    task_id: int,
    reason: str = "cancel_requested",
) -> MultiAgentRuntimeExecution:
    """Persist a cancellation intent; only a leased worker may terminalize it."""
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise MultiAgentProtocolError("task not found")
    execution = db.scalar(
        select(MultiAgentRuntimeExecution).where(
            MultiAgentRuntimeExecution.multi_agent_task_id == task.id
        )
    )
    if execution is None:
        raise MultiAgentStateError("multi_agent_runtime_execution_not_found")
    parent = db.get(GenerationTask, execution.generation_task_id)
    if parent is None or parent.id != task.generation_task_id:
        raise MultiAgentStateError("multi_agent_runtime_execution_binding_mismatch")
    if str(parent.status or "").lower() not in {"created", "running"}:
        raise MultiAgentStateError("multi_agent_runtime_parent_not_active")
    normalized_reason = str(reason).strip().lower()
    if not normalized_reason or len(normalized_reason) > 128:
        raise MultiAgentProtocolError("multi_agent_runtime_cancel_reason_invalid")
    if execution.state == "cancel_requested":
        if execution.cancel_reason != normalized_reason:
            raise MultiAgentStateError("multi_agent_runtime_cancel_reason_conflict")
        return execution
    if execution.state in _RUNTIME_EXECUTION_TERMINAL_STATES:
        raise MultiAgentStateError("multi_agent_runtime_execution_terminal")
    execution.state = "cancel_requested"
    execution.cancel_reason = normalized_reason
    execution.cancel_requested_at = utc_now()
    execution.updated_at = utc_now()
    _append_runtime_execution_checkpoint(
        db,
        execution=execution,
        task=task,
        parent=parent,
        event="cancel_requested",
    )
    return execution


def _finalize_requested_runtime_cancellation(
    db: Session,
    *,
    execution: MultiAgentRuntimeExecution,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
) -> MultiAgentTask:
    """Apply a persisted cancellation intent under the newly claimed fence."""
    from app.services.generation_runtime import fenced_terminal_transition

    parent = _assert_linked_generation_task_ready(
        db,
        task,
        runtime_guard=runtime_guard,
    )
    if execution.state != "cancel_requested":
        raise MultiAgentStateError("multi_agent_runtime_cancel_not_requested")
    if int(execution.lease_epoch) != int(runtime_guard.lease_epoch):
        raise MultiAgentStateError("multi_agent_runtime_execution_epoch_mismatch")
    if task.state not in _TERMINAL_STATES:
        _transition(db, task, target="CANCELED")
    elif task.state != "CANCELED":
        raise MultiAgentStateError("multi_agent_runtime_task_terminal_conflict")
    execution.state = "cancelled"
    execution.terminal_at = utc_now()
    execution.updated_at = utc_now()
    _append_runtime_execution_checkpoint(
        db,
        execution=execution,
        task=task,
        parent=parent,
        event="cancelled",
    )
    db.flush()
    db.expire(parent)
    fenced_terminal_transition(
        db,
        guard=runtime_guard,
        to_status="cancelled",
        reason_code="multi_agent_cancel_requested",
        commit=False,
    )
    return task


def checkpoint_runtime_collaboration(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    checkpoint_context: Mapping[str, Any],
    evidence_trace: Mapping[str, Any] | None = None,
):
    """Seal a server-owned offline trace in both runtime and Stage 4 checkpoints."""
    from app.services.generation_runtime import write_stage_checkpoint

    execution = begin_runtime_execution(
        db,
        task_id=task.id,
        runtime_guard=runtime_guard,
        checkpoint_context=checkpoint_context,
    )
    parent = _assert_runtime_execution_writable(
        db,
        execution=execution,
        task=task,
        runtime_guard=runtime_guard,
    )
    context = dict(checkpoint_context)
    snapshot = collaboration_snapshot(db, task.id)
    context["_multi_agent_runtime"] = {
        "contract_version": _RUNTIME_CHECKPOINT_CONTRACT_VERSION,
        "multi_agent_task_id": task.id,
        "runtime_execution_id": execution.id,
        "generation_task_id": parent.id,
        "state": task.state,
        "data_scope": task.data_scope,
        "execution_mode": task.execution_mode,
        "provider_role": task.provider_role,
        "lease_epoch": int(runtime_guard.lease_epoch),
        "runtime_budget": {
            "provider_request_count": int(parent.provider_request_count or 0),
            "provider_request_limit": parent.provider_request_limit,
            "model_repair_count": int(parent.model_repair_count or 0),
            "model_repair_limit": parent.model_repair_limit,
            "multi_agent_budget_used": int(task.budget_used or 0),
            "multi_agent_budget_limit": int(task.budget_limit or 0),
        },
        "trace": snapshot,
    }
    stage_checkpoint = write_stage_checkpoint(
        db,
        guard=runtime_guard,
        stage_code=execution.checkpoint_stage_code,
        sequence=int(execution.checkpoint_sequence),
        context=context,
        evidence_trace=evidence_trace,
    )
    execution.state = "checkpointed"
    execution.terminal_at = utc_now()
    execution.updated_at = utc_now()
    _append_runtime_execution_checkpoint(
        db,
        execution=execution,
        task=task,
        parent=parent,
        event="decision_checkpoint_sealed",
    )
    return stage_checkpoint


def run_leased_offline_simulation(
    db: Session,
    *,
    generation_task_id: int,
    worker_owner: str,
    checkpoint_context: Mapping[str, Any],
    evidence_trace: Mapping[str, Any] | None = None,
    data_scope: str = "demo",
    lease_seconds: int = 60,
    max_recoveries: int = 3,
) -> MultiAgentTask:
    """Acquire/recover a Stage 4 lease and run the offline-only bridge.

    The helper is intentionally server-owned and synchronous.  It records a
    durable execution/checkpoint trail but never stores or returns the lease
    token; real Provider execution remains FORMAL_BLOCKED.
    """
    from app.services.generation_runtime import claim_generation_task

    guard = claim_generation_task(
        db,
        task_id=generation_task_id,
        worker_owner=worker_owner,
        lease_seconds=lease_seconds,
        max_recoveries=max_recoveries,
    )
    if guard is None:
        raise MultiAgentStateError("generation_runtime_lease_unavailable")
    execution = db.scalar(
        select(MultiAgentRuntimeExecution)
        .where(MultiAgentRuntimeExecution.generation_task_id == generation_task_id)
        .order_by(MultiAgentRuntimeExecution.id.desc())
        .limit(1)
    )
    if execution is not None:
        task = db.get(MultiAgentTask, execution.multi_agent_task_id)
        if task is None:
            raise MultiAgentStateError("multi_agent_runtime_execution_task_missing")
        execution = begin_runtime_execution(
            db,
            task_id=task.id,
            runtime_guard=guard,
            checkpoint_context=checkpoint_context,
        )
        if execution.state == "cancel_requested":
            return _finalize_requested_runtime_cancellation(
                db,
                execution=execution,
                task=task,
                runtime_guard=guard,
            )
        if execution.state == "checkpointed":
            return task
        return simulate_collaboration(
            db,
            generation_task_id=generation_task_id,
            data_scope=data_scope,
            execution_mode="offline_rule",
            task_id=task.id,
            runtime_guard=guard,
            checkpoint_context=checkpoint_context,
            checkpoint_evidence_trace=evidence_trace,
        )
    return simulate_collaboration(
        db,
        generation_task_id=generation_task_id,
        data_scope=data_scope,
        execution_mode="offline_rule",
        runtime_guard=guard,
        checkpoint_context=checkpoint_context,
        checkpoint_evidence_trace=evidence_trace,
    )


def simulate_collaboration(
    db: Session,
    *,
    generation_task_id: int,
    data_scope: str = "demo",
    execution_mode: str = "offline_rule",
    roles: tuple[str, ...] = (
        "diagnosis",
        "retrieval",
        "planning",
        "generation",
        "assessment",
        "review",
    ),
    user_intervention_round: int | None = None,
    task_id: int | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
    checkpoint_context: Mapping[str, Any] | None = None,
    checkpoint_evidence_trace: Mapping[str, Any] | None = None,
) -> MultiAgentTask:
    """Mock 替身模拟多角色独立调用（离线验证 trace 可审计；**不发起任何真实调用**）。

    每角色生成独立 Proposal（独立 participant_call_id）、逐角色 Critique、
    Vote，最后仲裁收口；可选在第 N 轮插入用户干预（REVISION lineage）。
    全部产物 execution_mode 标记为 offline_rule（mock 替身），不冒充真实 Provider。
    传入 task_id 时驱动既有任务（先 NOT_STARTED -> PROPOSING），否则新建任务。
    """
    if runtime_guard is not None and checkpoint_context is None:
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_context_required"
        )
    if runtime_guard is None and (
        checkpoint_context is not None or checkpoint_evidence_trace is not None
    ):
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_requires_lease"
        )
    if task_id is not None:
        task = db.get(MultiAgentTask, task_id)
        if task is None:
            raise MultiAgentProtocolError("task not found")
        if task.data_scope not in {"demo", "test"} or task.execution_mode != "offline_rule":
            raise MultiAgentProtocolError(
                "offline simulation is limited to demo/test offline_rule tasks"
            )
        # The existing task is the source of truth, never the function caller.
        data_scope = task.data_scope
        execution_mode = task.execution_mode
        start_collaboration(db, task.id, runtime_guard=runtime_guard)
    else:
        if data_scope not in {"demo", "test"} or execution_mode != "offline_rule":
            raise MultiAgentProtocolError(
                "offline simulation is limited to demo/test offline_rule tasks"
            )
        task = create_multi_agent_task(
            db,
            generation_task_id=generation_task_id,
            data_scope=data_scope,
            execution_mode=execution_mode,
            provider_role="none",
            runtime_guard=runtime_guard,
        )
        start_collaboration(db, task.id, runtime_guard=runtime_guard)

    runtime_execution = None
    if runtime_guard is not None:
        runtime_execution = begin_runtime_execution(
            db,
            task_id=task.id,
            runtime_guard=runtime_guard,
            checkpoint_context=checkpoint_context,
        )
        _assert_runtime_execution_writable(
            db,
            execution=runtime_execution,
            task=task,
            runtime_guard=runtime_guard,
        )

    stable_prefix = f"t{task.id}"

    for round_index in range(1, task.max_rounds + 1):
        if runtime_execution is not None:
            _assert_runtime_execution_writable(
                db,
                execution=runtime_execution,
                task=task,
                runtime_guard=runtime_guard,
            )
        if task.state == "REVISION":
            _transition(db, task, target="PROPOSING")
        if round_index > 1:
            task.current_round = round_index
        proposal_rows: list[MultiAgentProposal] = []
        for index, role in enumerate(roles):
            proposal = Proposal(
                contract_version="proposal.v1",
                proposal_id=f"prop-{stable_prefix}-r{round_index}-{role}",
                round=round_index,
                role=role,
                participant_call_id=f"call-{stable_prefix}-{round_index}-{role}-{index:04d}",
                claim_summary=f"{role} 提案（第 {round_index} 轮）",
                content=f"角色 {role} 基于检索证据形成独立提案内容。",
                evidence_refs=["simulated:no-canonical-evidence"],
                # A mock trace has no canonical retrieval receipt and therefore
                # is intentionally ineligible for FINALIZED learning output.
                knowledge_insufficient=True,
                content_hash=canonical_sha256(f"{role}-{round_index}-proposal"),
                submitted_at=utc_now(),
                truth=TruthQuad(
                    execution_mode=execution_mode,
                    provider_role="none",
                    data_scope=data_scope,
                    formal_gate_refs=[],
                ),
            )
            proposal_rows.append(
                submit_proposal(
                    db,
                    task.id,
                    proposal,
                    runtime_guard=runtime_guard,
                )
            )
        advance_stage(db, task.id, runtime_guard=runtime_guard)

        # 每个 proposal 都被恰好一条 critique 覆盖（评审角色错位轮转，
        # 满足审查 #5 仲裁门禁"proposal 必须有 critique 覆盖"）
        for index, target in enumerate(proposal_rows):
            critic_role = roles[(index + 1) % len(roles)]
            critique = Critique(
                contract_version="critique.v1",
                critique_id=f"crit-{stable_prefix}-r{round_index}-{target.proposal_id}",
                round=round_index,
                target_proposal_id=target.proposal_id,
                critic_role=critic_role,
                participant_call_id=f"call-{stable_prefix}-{round_index}-{critic_role}-crit-{index:04d}",
                stance="partial",
                targeted_assertions=[target.claim_summary],
                reason=f"角色 {critic_role} 对提案 {target.proposal_id} 的断言提出部分异议。",
                basis_evidence=["simulated:no-canonical-evidence"],
                content_hash=canonical_sha256(f"{critic_role}-{round_index}-critique"),
                created_at=utc_now(),
                truth=TruthQuad(
                    execution_mode=execution_mode,
                    provider_role="none",
                    data_scope=data_scope,
                    formal_gate_refs=[],
                ),
            )
            submit_critique(
                db,
                task.id,
                critique,
                runtime_guard=runtime_guard,
            )
        advance_stage(db, task.id, runtime_guard=runtime_guard)

        for index, role in enumerate(roles):
            vote = Vote(
                contract_version="vote.v1",
                vote_id=f"vote-{stable_prefix}-r{round_index}-{role}",
                round=round_index,
                voter_role=role,
                participant_call_id=f"call-{stable_prefix}-{round_index}-{role}-vote-{index:04d}",
                position="warning" if index % 2 else "approve",
                reason=f"角色 {role} 本轮投票。",
                confidence=0.7 + (index % 3) * 0.1,
                created_at=utc_now(),
                truth=TruthQuad(
                    execution_mode=execution_mode,
                    provider_role="none",
                    data_scope=data_scope,
                    formal_gate_refs=[],
                ),
            )
            submit_vote(
                db,
                task.id,
                vote,
                runtime_guard=runtime_guard,
            )
        advance_stage(db, task.id, runtime_guard=runtime_guard)

        if user_intervention_round == round_index:
            revision = Revision(
                contract_version="revision.v1",
                revision_id=f"rev-{stable_prefix}-r{round_index}-user",
                round=round_index,
                kind="regenerate",
                changed_target="course-001",
                source="user_intervention",
                content_hash=canonical_sha256(f"rev-{round_index}"),
                user_intervention=True,
                created_at=utc_now(),
                truth=TruthQuad(
                    execution_mode=execution_mode,
                    provider_role="none",
                    data_scope=data_scope,
                    formal_gate_refs=[],
                ),
            )
            create_revision(
                db,
                task.id,
                revision,
                runtime_guard=runtime_guard,
            )
            continue

        arbitration = Arbitration(
            contract_version="arbitration.v1",
            arbitration_id=f"arb-{stable_prefix}-r{round_index}",
            round=round_index,
            consumed_proposal_ids=[row.proposal_id for row in proposal_rows],
            consumed_critique_ids=[
                f"crit-{stable_prefix}-r{round_index}-{row.proposal_id}"
                for row in proposal_rows
            ],
            consumed_vote_ids=[
                f"vote-{stable_prefix}-r{round_index}-{role}" for role in roles
            ],
            input_complete=True,
            verdict="accept",
            reason=f"第 {round_index} 轮输入完整，仲裁通过。",
            rule_basis=["quality_gate:approved"],
            can_start_learning=False,
            created_at=utc_now(),
            truth=TruthQuad(
                execution_mode=execution_mode,
                provider_role="none",
                data_scope=data_scope,
                formal_gate_refs=[],
            ),
        )
        arbitrate(
            db,
            task.id,
            arbitration,
            runtime_guard=runtime_guard,
        )
        break  # mock trace ends UNRESOLVED because its evidence is unverified

    if runtime_guard is not None:
        checkpoint_runtime_collaboration(
            db,
            task=task,
            runtime_guard=runtime_guard,
            checkpoint_context=checkpoint_context,
            evidence_trace=checkpoint_evidence_trace,
        )
    elif checkpoint_context is not None or checkpoint_evidence_trace is not None:
        raise MultiAgentStateError(
            "multi_agent_runtime_checkpoint_requires_lease"
        )

    return task


def canonical_sha256(material: str) -> str:
    import hashlib

    return hashlib.sha256(material.encode("utf-8")).hexdigest()
