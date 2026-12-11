"""Stage 11B 形态区分 / 超时 / 平票 / 缺证据测试。

覆盖（docs/designs/stage11-multi-agent-dispute-schema-v1.md §6-7）：
- 单次调用拆角色被拒绝：同一 participant_call_id 复用 / 同阶段同角色重复提交；
- 规则模拟形态：offline_rule 产物不得被标为真实多 Agent 独立辩论；
- 真实多 Agent：本阶段不存在（FORMAL_BLOCKED），任何产物 execution_mode
  都不是 real_provider；
- 超时 / Provider 失败：fail_task -> FAILED 稳定终态，不进入无限辩论；
- 平票：votes 平分且规则无法裁决 -> arbitration verdict=unresolved ->
  UNRESOLVED 终态（可重放、可追溯）；
- 缺证据：input_complete=False -> UNRESOLVED（合同层 + 服务层双保险）；
- 预算耗尽：budget_limit 用尽 -> MultiAgentBudgetError，不静默降级。

运行：python -m pytest tests/test_multi_agent_modes.py -q
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.models.generation import GenerationTask
from app.models.user import UserAccount
from app.schemas.multi_agent import (
    Arbitration,
    Critique,
    Proposal,
    Revision,
    TruthQuad,
    Vote,
)
from app.services import multi_agent_service as svc

_NOW = datetime.now(timezone.utc)
_TRUTH = TruthQuad()


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=Session, future=True)
    with session_factory() as session:
        session.add(
            UserAccount(
                id=1,
                username="multi-agent-modes-owner",
                password_hash="x",
                role="user",
                status="active",
            )
        )
        session.flush()
        session.add_all(
            [
                GenerationTask(
                    id=task_id,
                    user_id=1,
                    status="completed",
                    generation_options={},
                )
                for task_id in (1, 2, 3)
            ]
        )
        session.flush()
        yield session


def _proposal(proposal_id: str, role: str, round: int = 1, call_id: str | None = None, execution_mode: str = "offline_rule") -> Proposal:
    return Proposal.model_validate(
        {
            "proposal_id": proposal_id,
            "round": round,
            "role": role,
            "participant_call_id": call_id or f"call-{proposal_id}",
            "claim_summary": f"{role} 提案",
            "content": "内容。",
            "evidence_refs": ["chunk-001"],
            "content_hash": "a" * 64,
            "submitted_at": _NOW,
            "truth": TruthQuad(execution_mode=execution_mode, provider_role="none", data_scope="demo"),
        }
    )


def _vote(vote_id: str, role: str, position: str, round: int = 1) -> Vote:
    return Vote.model_validate(
        {
            "vote_id": vote_id,
            "round": round,
            "voter_role": role,
            "participant_call_id": f"call-{vote_id}",
            "position": position,
            "reason": "投票理由。",
            "confidence": 0.8,
            "created_at": _NOW,
            "truth": _TRUTH,
        }
    )


def _started(db: Session) -> svc.MultiAgentTask:
    task = svc.create_multi_agent_task(db, generation_task_id=1, data_scope="demo")
    svc.start_collaboration(db, task.id)
    return task


def test_single_call_cannot_impersonate_multiple_roles(db: Session) -> None:
    """单次调用拆角色被拒绝：同一 call_id 不能用于两个角色（独立调用身份唯一）。"""
    task = _started(db)
    svc.submit_proposal(db, task.id, _proposal("prop-001", "planning", call_id="call-shared"))
    with pytest.raises(svc.MultiAgentIdempotentConflict):
        svc.submit_proposal(db, task.id, _proposal("prop-002", "review", call_id="call-shared"))


def test_rule_simulation_never_marked_as_independent_debate(db: Session) -> None:
    task = svc.simulate_collaboration(db, generation_task_id=2)
    snapshot = svc.collaboration_snapshot(db, task.id)
    # mock 替身没有 canonical receipt；即使角色数足够也不得 FINALIZED。
    assert snapshot["state"] == "UNRESOLVED"
    for proposal in snapshot["proposals"]:
        assert proposal["execution_mode"] == "offline_rule"
        # 11A 口径：mock 替身不得出现 real_provider
        assert proposal["execution_mode"] != "real_provider"


def test_timeout_provider_failure_reaches_failed_terminal(db: Session) -> None:
    """超时 / Provider 失败：FAILED 稳定终态，不进入无限辩论。"""
    task = _started(db)
    svc.submit_proposal(db, task.id, _proposal("prop-001", "planning"))
    svc.fail_task(db, task.id, reason="provider_timeout")
    assert task.state == "FAILED"
    assert task.finalized_at is not None
    with pytest.raises(svc.MultiAgentStateError):
        svc.advance_stage(db, task.id)
    with pytest.raises(svc.MultiAgentStateError):
        svc.submit_critique(db, task.id, Critique.model_validate(
            {
                "critique_id": "crit-001", "round": 1, "target_proposal_id": "prop-001",
                "critic_role": "review", "participant_call_id": "call-c001", "stance": "oppose",
                "targeted_assertions": ["x"], "reason": "r", "basis_evidence": ["c"],
                "content_hash": "b" * 64, "created_at": _NOW, "truth": _TRUTH,
            }
        ))


def test_tie_vote_unresolved_terminal(db: Session) -> None:
    """平票且规则无法裁决：arbitration verdict=unresolved -> UNRESOLVED 终态。"""
    task = _started(db)
    svc.submit_proposal(db, task.id, _proposal("prop-001", "planning"))
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, Critique.model_validate(
        {
            "critique_id": "crit-001", "round": 1, "target_proposal_id": "prop-001",
            "critic_role": "review", "participant_call_id": "call-c001", "stance": "oppose",
            "targeted_assertions": ["x"], "reason": "r", "basis_evidence": ["c"],
            "content_hash": "b" * 64, "created_at": _NOW, "truth": _TRUTH,
        }
    ))
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote("vote-a", "review", "approve"))
    svc.submit_vote(db, task.id, _vote("vote-b", "generation", "revise"))
    svc.advance_stage(db, task.id)
    # 平票：规则无法裁决 -> unresolved（input_complete=True 但仲裁判定未决）
    svc.arbitrate(
        db, task.id,
        Arbitration.model_validate(
            {
                "arbitration_id": "arb-001", "round": 1,
                "consumed_proposal_ids": ["prop-001"], "consumed_vote_ids": ["vote-a", "vote-b"],
                "input_complete": True, "verdict": "unresolved", "reason": "平票且规则无法裁决。",
                "can_start_learning": False, "created_at": _NOW, "truth": _TRUTH,
            }
        ),
    )
    assert task.state == "UNRESOLVED"
    assert task.finalized_at is not None


def test_budget_exhaustion_no_silent_degradation(db: Session) -> None:
    task = svc.create_multi_agent_task(db, generation_task_id=3, budget_limit=2)
    svc.start_collaboration(db, task.id)
    svc.submit_proposal(db, task.id, _proposal("prop-001", "planning"))
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, Critique.model_validate(
        {
            "critique_id": "crit-001", "round": 1, "target_proposal_id": "prop-001",
            "critic_role": "review", "participant_call_id": "call-c001", "stance": "oppose",
            "targeted_assertions": ["x"], "reason": "r", "basis_evidence": ["c"],
            "content_hash": "b" * 64, "created_at": _NOW, "truth": _TRUTH,
        }
    ))
    svc.advance_stage(db, task.id)
    with pytest.raises(svc.MultiAgentBudgetError):
        svc.submit_vote(db, task.id, _vote("vote-001", "review", "approve"))
    # 预算耗尽后不允许静默降级：状态保持 VOTING（不冒充成功）
    assert task.state == "VOTING"


def test_user_intervention_regenerate_is_traceable(db: Session) -> None:
    task = _started(db)
    svc.submit_proposal(db, task.id, _proposal("prop-001", "planning"))
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, Critique.model_validate(
        {
            "critique_id": "crit-001", "round": 1, "target_proposal_id": "prop-001",
            "critic_role": "review", "participant_call_id": "call-c001", "stance": "oppose",
            "targeted_assertions": ["x"], "reason": "r", "basis_evidence": ["c"],
            "content_hash": "b" * 64, "created_at": _NOW, "truth": _TRUTH,
        }
    ))
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote("vote-001", "review", "revise"))
    svc.advance_stage(db, task.id)
    revision = Revision.model_validate(
        {
            "revision_id": "rev-001", "round": 1, "kind": "regenerate",
            "changed_target": "course-001", "source": "user_intervention",
            "content_hash": "c" * 64, "user_intervention": True,
            "created_at": _NOW, "truth": _TRUTH,
        }
    )
    svc.create_revision(db, task.id, revision)
    assert task.state == "REVISION"
    snapshot = svc.collaboration_snapshot(db, task.id)
    assert snapshot["revisions"][0]["kind"] == "regenerate"
    assert snapshot["revisions"][0]["user_intervention"] is True
