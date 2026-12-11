"""Stage 11B multi-agent dispute protocol service 测试（持久状态机 + 幂等 + 预算）。

覆盖（docs/designs/stage11-multi-agent-dispute-schema-v1.md §4-5）：
- 创建任务幂等（同 idempotency_key 返回已存在）；
- 状态机完整流转：NOT_STARTED -> PROPOSING -> CRITIQUING -> VOTING ->
  ARBITRATING -> FINALIZED；
- 非法状态转换拒绝；终态不可逆；
- 每角色每轮最多 1 次独立调用；
- 轮数 / 预算硬上限；
- 稳定 ID 幂等（重复提交返回已存在记录）；
- Critique 只能针对本任务 Proposal；
- 仲裁缺证据 -> UNRESOLVED；消费未知输入拒绝；
- 用户干预 revision -> REVISION -> PROPOSING（lineage append-only）；
- 取消 / 失败稳定终态；
- 模拟多角色独立调用 trace（mock 替身，无真实 Provider）。

运行：python -m pytest tests/test_multi_agent_service.py -q
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.models.generation import GenerationTask
from app.models.knowledge import CanonicalChunk, DocumentVersion, KnowledgeDocument
from app.models.user import UserAccount
from app.schemas.multi_agent import (
    Arbitration,
    Critique,
    Dispute,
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
        # MultiAgentTask has a real GenerationTask FK in production.  Seed
        # completed parents so service tests exercise the same ownership/runtime
        # boundary instead of relying on SQLite's disabled FK pragma.
        session.add(
            UserAccount(
                id=1,
                username="multi-agent-owner",
                password_hash="x",
                role="user",
                status="active",
            )
        )
        session.flush()
        session.add_all(
            [
                GenerationTask(
                    id=1,
                    user_id=1,
                    status="completed",
                    generation_options={},
                ),
                GenerationTask(
                    id=2,
                    user_id=1,
                    status="completed",
                    generation_options={},
                ),
            ]
        )
        session.flush()
        yield session


def _proposal(proposal_id: str = "prop-001", role: str = "planning", round: int = 1, **overrides) -> Proposal:
    return Proposal.model_validate(
        {
            "proposal_id": proposal_id,
            "round": round,
            "role": role,
            "participant_call_id": f"call-{proposal_id}",
            "claim_summary": "规划结构完整",
            "content": "三模块结构。",
            "evidence_refs": ["chunk-001"],
            "content_hash": "a" * 64,
            "submitted_at": _NOW,
            "truth": _TRUTH,
            **overrides,
        }
    )


def _critique(critique_id: str = "crit-001", target: str = "prop-001", role: str = "review", round: int = 1, **overrides) -> Critique:
    return Critique.model_validate(
        {
            "critique_id": critique_id,
            "round": round,
            "target_proposal_id": target,
            "critic_role": role,
            "participant_call_id": f"call-{critique_id}",
            "stance": "oppose",
            "targeted_assertions": ["结构完整"],
            "reason": "覆盖不足。",
            "basis_evidence": ["chunk-002"],
            "content_hash": "b" * 64,
            "created_at": _NOW,
            "truth": _TRUTH,
            **overrides,
        }
    )


def _vote(vote_id: str = "vote-001", role: str = "review", round: int = 1, **overrides) -> Vote:
    return Vote.model_validate(
        {
            "vote_id": vote_id,
            "round": round,
            "voter_role": role,
            "participant_call_id": f"call-{vote_id}",
            "position": "approve",  # 质量门：合法通过路径须有 approve 票（审查 #5）
            "reason": "结论一致。",
            "confidence": 0.8,
            "created_at": _NOW,
            "truth": _TRUTH,
            **overrides,
        }
    )


def _arbitration(arbitration_id: str = "arb-001", round: int = 1, input_complete: bool = True, verdict: str = "accept", **overrides) -> Arbitration:
    return Arbitration.model_validate(
        {
            "arbitration_id": arbitration_id,
            "round": round,
            "consumed_proposal_ids": ["prop-001"],
            "consumed_critique_ids": ["crit-001"],
            "consumed_vote_ids": ["vote-001"],
            "input_complete": input_complete,
            "verdict": verdict,
            "reason": "结论一致。",
            "can_start_learning": input_complete and verdict == "accept",
            "created_at": _NOW,
            "truth": _TRUTH,
            **overrides,
        }
    )


def _revision(revision_id: str = "rev-001", round: int = 1, **overrides) -> Revision:
    return Revision.model_validate(
        {
            "revision_id": revision_id,
            "round": round,
            "kind": "modify",
            "changed_target": "course-001",
            "source": "user_intervention",
            "content_hash": "c" * 64,
            "user_intervention": True,
            "created_at": _NOW,
            "truth": _TRUTH,
            **overrides,
        }
    )


def _dispute(dispute_id: str = "dispute-001", round: int = 1, **overrides) -> Dispute:
    return Dispute.model_validate(
        {
            "dispute_id": dispute_id,
            "round": round,
            "topic": "证据冲突",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {"planning": "支持", "review": "需要核验"},
            "evidence": ["canonical_chunk:1"],
            "status": "open",
            "created_at": _NOW,
            **overrides,
        }
    )


def _create_and_start(db: Session, **task_overrides) -> svc.MultiAgentTask:
    task = svc.create_multi_agent_task(
        db, generation_task_id=1, data_scope="demo", **task_overrides
    )
    return svc.start_collaboration(db, task.id)


def _seed_verified_demo_chunk(db: Session) -> CanonicalChunk:
    """Persist a real same-scope canonical receipt for the positive gate path."""
    document = KnowledgeDocument(
        knowledge_base_id="multi-agent-demo-kb",
        document_key="multi-agent-demo",
        source_path="multi-agent-demo.md",
        source_format="markdown",
        data_scope="demo",
        status="active",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="source-v1",
        source_version="source-v1",
        source_sha256="c" * 64,
        source_snapshot=b"# RAG\n",
        source_size_bytes=6,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown-v1",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    chunk = CanonicalChunk(
        document_version_id=version.id,
        knowledge_base_id="multi-agent-demo-kb",
        knowledge_base_version="v1",
        data_scope="demo",
        chunk_id="knowledge://multi-agent-demo/chunk-1",
        chunk_version="a" * 64,
        identity_version="canonical-chunk-id.v1",
        source_path="multi-agent-demo.md",
        source_version="source-v1",
        parser_version="markdown-v1",
        chunk_contract_version="chunk.v1",
        sequence_no=1,
        heading_path=["RAG"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 1},
        content="可验证的 RAG 证据。",
        excerpt="可验证的 RAG 证据。",
        content_sha256="b" * 64,
        metadata_payload={},
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def test_create_task_idempotent(db: Session) -> None:
    task1 = svc.create_multi_agent_task(
        db, generation_task_id=1, idempotency_key="k1"
    )
    task2 = svc.create_multi_agent_task(
        db, generation_task_id=1, idempotency_key="k1"
    )
    assert task1.id == task2.id
    assert task1.state == "NOT_STARTED"


def test_multi_agent_task_requires_completed_linked_generation_task(db: Session) -> None:
    """当前没有 leased multi-agent executor 时，不能与运行中的 Stage4 任务并发。"""
    parent = db.get(GenerationTask, 1)
    assert parent is not None
    parent.status = "running"
    db.flush()

    with pytest.raises(svc.MultiAgentStateError, match="completed"):
        svc.create_multi_agent_task(db, generation_task_id=parent.id)

    with pytest.raises(svc.MultiAgentProtocolError, match="generation task not found"):
        svc.create_multi_agent_task(db, generation_task_id=999)


def test_linked_generation_cancellation_fences_active_collaboration(db: Session) -> None:
    task = svc.create_multi_agent_task(db, generation_task_id=1)
    parent = db.get(GenerationTask, 1)
    assert parent is not None
    parent.status = "cancelled"
    db.flush()

    with pytest.raises(svc.MultiAgentStateError, match="cancelled"):
        svc.start_collaboration(db, task.id)


def test_full_state_flow_without_canonical_evidence_is_unresolved(db: Session) -> None:
    task = _create_and_start(db)
    assert task.state == "PROPOSING" and task.current_round == 1

    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    assert task.state == "CRITIQUING"
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)
    svc.arbitrate(db, task.id, _arbitration())

    assert task.state == "UNRESOLVED"


def test_arbitration_requires_independent_quorum_even_with_canonical_evidence(
    db: Session,
) -> None:
    """一条有证据的提案/反驳/赞成票也不能伪装成多智能体 FINALIZED。"""
    task = _create_and_start(db)
    chunk = _seed_verified_demo_chunk(db)
    evidence_ref = f"canonical_chunk:{chunk.id}"
    svc.submit_proposal(
        db,
        task.id,
        _proposal(evidence_refs=[evidence_ref]),
    )
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)

    row = svc.arbitrate(db, task.id, _arbitration())

    assert row.verdict == "unresolved"
    assert row.can_start_learning is False
    assert "finalization quorum" in row.reason
    assert task.state == "UNRESOLVED"


def test_arbitration_finalizes_only_after_independent_quorum_and_evidence(
    db: Session,
) -> None:
    """正向路径也必须明确证明为两名独立参与者与两票赞成。"""
    task = _create_and_start(db)
    chunk = _seed_verified_demo_chunk(db)
    evidence_ref = f"canonical_chunk:{chunk.id}"
    svc.submit_proposal(
        db,
        task.id,
        _proposal(proposal_id="prop-plan", role="planning", evidence_refs=[evidence_ref]),
    )
    svc.submit_proposal(
        db,
        task.id,
        _proposal(proposal_id="prop-review", role="review", evidence_refs=[evidence_ref]),
    )
    svc.advance_stage(db, task.id)
    svc.submit_critique(
        db,
        task.id,
        _critique(critique_id="crit-plan", target="prop-plan", role="review"),
    )
    svc.submit_critique(
        db,
        task.id,
        _critique(critique_id="crit-review", target="prop-review", role="planning"),
    )
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote(vote_id="vote-plan", role="planning"))
    svc.submit_vote(db, task.id, _vote(vote_id="vote-review", role="review"))
    svc.advance_stage(db, task.id)

    row = svc.arbitrate(
        db,
        task.id,
        _arbitration(
            arbitration_id="arb-quorum",
            consumed_proposal_ids=["prop-plan", "prop-review"],
            consumed_critique_ids=["crit-plan", "crit-review"],
            consumed_vote_ids=["vote-plan", "vote-review"],
        ),
    )

    assert row.verdict == "accept"
    assert row.can_start_learning is True
    assert task.state == "FINALIZED"


def test_arbitration_hold_never_finalizes_or_opens_learning(db: Session) -> None:
    """hold 是显式停止决定，不能因 input_complete 被误判为 FINALIZED。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)

    row = svc.arbitrate(
        db,
        task.id,
        _arbitration(
            verdict="hold",
            can_start_learning=True,
            consumed_critique_ids=["crit-001"],
        ),
    )
    assert row.can_start_learning is False
    assert task.state != "FINALIZED"


def test_arbitration_requires_consumed_critique_for_every_consumed_proposal(
    db: Session,
) -> None:
    """存在 critique 但仲裁未消费它，仍不能作为可学习结论。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)

    row = svc.arbitrate(db, task.id, _arbitration(consumed_critique_ids=[]))
    assert row.verdict == "unresolved"
    assert row.can_start_learning is False
    assert "consumes no critiques" in row.reason


def test_arbitration_rejects_noncanonical_evidence_reference(db: Session) -> None:
    """任意字符串 evidence_refs 不是 canonical chunk 支撑，不能 FINALIZED。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(evidence_refs=["chunk-001"]))
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)

    row = svc.arbitrate(db, task.id, _arbitration())
    assert row.verdict == "unresolved"
    assert "canonical" in row.reason
    assert task.state == "UNRESOLVED"


def test_simulation_uses_task_scoped_stable_ids(db: Session) -> None:
    """第二个任务不能复用第一个任务的 stable IDs 或产物。"""
    first = svc.simulate_collaboration(db, generation_task_id=1)
    second = svc.simulate_collaboration(db, generation_task_id=2)

    first_snapshot = svc.collaboration_snapshot(db, first.id)
    second_snapshot = svc.collaboration_snapshot(db, second.id)
    assert first.id != second.id
    assert second_snapshot["proposals"]
    assert {item["proposal_id"] for item in first_snapshot["proposals"]}.isdisjoint(
        {item["proposal_id"] for item in second_snapshot["proposals"]}
    )


def test_arbitration_fail_closed_on_knowledge_insufficient(db: Session) -> None:
    """审查 #5（P0）：提案 knowledge_insufficient 时即使声明 accept 也强制 unresolved。

    调用方构造 can_start_learning=True / verdict=accept 的仲裁，但 consumed
    proposal 标记 knowledge_insufficient → 门禁强制降级（fail-closed）。
    """
    task = _create_and_start(db)
    svc.submit_proposal(
        db,
        task.id,
        _proposal(
            proposal_id="prop-ki",
            knowledge_insufficient=True,
        ),
    )
    svc.advance_stage(db, task.id)
    svc.submit_critique(
        db, task.id, _critique(critique_id="crit-ki", target="prop-ki")
    )
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote(vote_id="vote-ki"))
    svc.advance_stage(db, task.id)
    arbitration = _arbitration(
        arbitration_id="arb-ki",
        verdict="accept",
        consumed_proposal_ids=["prop-ki"],
        consumed_critique_ids=["crit-ki"],
        consumed_vote_ids=["vote-ki"],
    )
    row = svc.arbitrate(db, task.id, arbitration)
    assert row.verdict == "unresolved"
    assert row.can_start_learning is False
    assert "knowledge_insufficient" in row.reason
    assert task.state == "UNRESOLVED"


def test_arbitration_fail_closed_without_critique_coverage(db: Session) -> None:
    """审查 #5（P0）：提案无 critique 覆盖时强制 unresolved（fail-closed）。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(proposal_id="prop-nc"))
    svc.advance_stage(db, task.id)
    # 不提交任何 critique
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote(vote_id="vote-nc"))
    svc.advance_stage(db, task.id)
    arbitration = _arbitration(
        arbitration_id="arb-nc",
        verdict="accept",
        consumed_proposal_ids=["prop-nc"],
        consumed_critique_ids=[],
        consumed_vote_ids=["vote-nc"],
    )
    row = svc.arbitrate(db, task.id, arbitration)
    assert row.verdict == "unresolved"
    assert "critique coverage" in row.reason
    assert task.state == "UNRESOLVED"


def test_arbitration_fail_closed_without_approve_vote(db: Session) -> None:
    """审查 #5（P0）：无 approve 票（质量门未过）时强制 unresolved（fail-closed）。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(proposal_id="prop-nv"))
    svc.advance_stage(db, task.id)
    svc.submit_critique(
        db, task.id, _critique(critique_id="crit-nv", target="prop-nv")
    )
    svc.advance_stage(db, task.id)
    svc.submit_vote(
        db, task.id, _vote(vote_id="vote-nv", position="warning")
    )
    svc.advance_stage(db, task.id)
    arbitration = _arbitration(
        arbitration_id="arb-nv",
        verdict="accept",
        consumed_proposal_ids=["prop-nv"],
        consumed_critique_ids=["crit-nv"],
        consumed_vote_ids=["vote-nv"],
    )
    row = svc.arbitrate(db, task.id, arbitration)
    assert row.verdict == "unresolved"
    assert "no approving vote" in row.reason
    assert task.state == "UNRESOLVED"
    assert task.finalized_at is not None  # UNRESOLVED 也是终态（含时间戳）


def test_invalid_transition_rejected(db: Session) -> None:
    task = _create_and_start(db)
    with pytest.raises(svc.MultiAgentStateError):
        svc._transition(db, task, target="VOTING")  # PROPOSING -> VOTING 非法
    # 终态不可 advance
    svc.cancel_task(db, task.id)
    with pytest.raises(svc.MultiAgentStateError):
        svc.advance_stage(db, task.id)


def test_terminal_state_irreversible(db: Session) -> None:
    task = _create_and_start(db)
    svc.cancel_task(db, task.id)
    assert task.state == "CANCELED"
    with pytest.raises(svc.MultiAgentStateError):
        svc.start_collaboration(db, task.id)
    with pytest.raises(svc.MultiAgentStateError):
        svc.submit_proposal(db, task.id, _proposal())


def test_role_slot_limit_one_call_per_round(db: Session) -> None:
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(role="planning"))
    with pytest.raises(svc.MultiAgentBudgetError):
        svc.submit_proposal(db, task.id, _proposal(proposal_id="prop-002", role="planning"))


def test_budget_hard_limit(db: Session) -> None:
    task = svc.create_multi_agent_task(
        db, generation_task_id=1, budget_limit=1
    )
    svc.start_collaboration(db, task.id)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    with pytest.raises(svc.MultiAgentBudgetError):
        svc.submit_critique(db, task.id, _critique())


def test_round_upper_bound_rejected(db: Session) -> None:
    task = _create_and_start(db)
    # 合同层 round <= MAX_COLLABORATION_ROUNDS 先兜底
    with pytest.raises(ValidationError):
        _proposal(round=4)
    # 服务层 max_rounds 兜底：将任务 max_rounds 降为 2 后提交 round=3 触发预算错误
    task.max_rounds = 2
    task.current_round = 3
    db.flush()
    with pytest.raises(svc.MultiAgentBudgetError):
        svc.submit_proposal(db, task.id, _proposal(round=3))


def test_stable_id_idempotent(db: Session) -> None:
    task = _create_and_start(db)
    first = svc.submit_proposal(db, task.id, _proposal())
    second = svc.submit_proposal(db, task.id, _proposal())
    assert first.id == second.id


def test_stable_id_cannot_be_reused_for_another_round_in_same_task(
    db: Session,
) -> None:
    """稳定 ID 是 task+round 绑定，不可把第一轮产物重放到下一轮。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(proposal_id="prop-round-bound"))

    with pytest.raises(svc.MultiAgentIdempotentConflict, match="different round"):
        svc.submit_proposal(
            db,
            task.id,
            _proposal(proposal_id="prop-round-bound", round=2),
        )


def test_critique_must_target_task_proposal(db: Session) -> None:
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    with pytest.raises(svc.MultiAgentProtocolError):
        svc.submit_critique(db, task.id, _critique(target="prop-unknown"))


def test_critique_must_come_from_a_different_participant_role(db: Session) -> None:
    """同一角色不能既提出又以独立 Critique 身份审核自己的提案。"""
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal(role="planning"))
    svc.advance_stage(db, task.id)

    with pytest.raises(svc.MultiAgentProtocolError, match="different participant"):
        svc.submit_critique(db, task.id, _critique(role="planning"))


def test_dispute_is_scoped_to_active_task_round_and_protocol_stage(db: Session) -> None:
    """争议不能在 PROPOSING 偷写下一轮或跨越当前协议阶段。"""
    task = _create_and_start(db)
    with pytest.raises(svc.MultiAgentStateError, match="dispute not allowed"):
        svc.submit_dispute(db, task.id, _dispute())

    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    with pytest.raises(svc.MultiAgentStateError, match="current round"):
        svc.submit_dispute(db, task.id, _dispute(round=2))


def test_arbitration_unknown_input_rejected(db: Session) -> None:
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)
    with pytest.raises(svc.MultiAgentProtocolError):
        svc.arbitrate(
            db, task.id,
            _arbitration(consumed_vote_ids=["vote-unknown"]),
        )


def test_arbitration_missing_evidence_unresolved(db: Session) -> None:
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)
    svc.arbitrate(
        db, task.id,
        _arbitration(input_complete=False, verdict="unresolved", can_start_learning=False),
    )
    assert task.state == "UNRESOLVED"


def test_user_intervention_revision_lineage(db: Session) -> None:
    task = _create_and_start(db)
    svc.submit_proposal(db, task.id, _proposal())
    svc.advance_stage(db, task.id)
    svc.submit_critique(db, task.id, _critique())
    svc.advance_stage(db, task.id)
    svc.submit_vote(db, task.id, _vote())
    svc.advance_stage(db, task.id)
    # 用户干预：在仲裁阶段重生成
    svc.create_revision(db, task.id, _revision(parent_revision_ids=[]))
    assert task.state == "REVISION"
    # 下一轮重新提案
    task.current_round = 2
    svc._transition(db, task, target="PROPOSING")
    svc.submit_proposal(db, task.id, _proposal(proposal_id="prop-101", round=2))
    snapshot = svc.collaboration_snapshot(db, task.id)
    assert len(snapshot["revisions"]) == 1
    assert snapshot["revisions"][0]["user_intervention"] is True


def test_fail_task_terminal(db: Session) -> None:
    task = _create_and_start(db)
    svc.fail_task(db, task.id)
    assert task.state == "FAILED"
    with pytest.raises(svc.MultiAgentStateError):
        svc.start_collaboration(db, task.id)


def test_restart_recovery_does_not_duplicate(db: Session) -> None:
    """重启恢复幂等：已提交的 proposal 重新提交返回同一条记录（不重复）。"""
    task = _create_and_start(db)
    first = svc.submit_proposal(db, task.id, _proposal())
    # 模拟服务重启后的恢复路径：同 proposal_id 重放
    recovered = svc.submit_proposal(db, task.id, _proposal())
    assert recovered.id == first.id
    snapshot = svc.collaboration_snapshot(db, task.id)
    assert len(snapshot["proposals"]) == 1
