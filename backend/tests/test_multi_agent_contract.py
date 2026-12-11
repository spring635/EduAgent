"""Stage 11B 多智能体争议决策协议合同测试（proposal.v1 / critique.v1 / vote.v1 /
arbitration.v1 / dispute.v1 / revision.v1）。

覆盖（docs/designs/stage11-multi-agent-dispute-schema-v1.md §3、§7）：
- 正常构造：六类合同全字段合法；
- 未知版本语义：版本不匹配拒绝（contract_version_unknown）；
- 角色约束：arbitrator/user 不能提交 Proposal；
- 证据约束：Proposal evidence_refs 非空；Critique basis_evidence 非空；
- 投票约束：非 abstain 必须带 reason；confidence 范围；
- 仲裁约束：input_complete=False 必须 unresolved；consumed 非空；
- 争议约束：每个参与者必须有意见；
- 轮数上限：round 超 MAX_COLLABORATION_ROUNDS 拒绝；
- 向后兼容：extra="forbid" 未知字段拒绝。

运行：python -m pytest tests/test_multi_agent_contract.py -q
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.multi_agent import (
    MAX_COLLABORATION_ROUNDS,
    Arbitration,
    Critique,
    Dispute,
    Proposal,
    Revision,
    TruthQuad,
    Vote,
)

_NOW = datetime.now(timezone.utc)
_TRUTH = TruthQuad()


def _proposal(**overrides) -> dict:
    payload = {
        "contract_version": "proposal.v1",
        "proposal_id": "prop-001",
        "round": 1,
        "role": "planning",
        "participant_call_id": "call-00000001",
        "claim_summary": "课程结构完整",
        "content": "规划以三模块结构组织。",
        "evidence_refs": ["chunk-001"],
        "knowledge_insufficient": False,
        "content_hash": "a" * 64,
        "submitted_at": _NOW,
        "truth": _TRUTH,
    }
    payload.update(overrides)
    return payload


def _critique(**overrides) -> dict:
    payload = {
        "contract_version": "critique.v1",
        "critique_id": "crit-001",
        "round": 1,
        "target_proposal_id": "prop-001",
        "critic_role": "review",
        "participant_call_id": "call-00000002",
        "stance": "oppose",
        "targeted_assertions": ["结构完整"],
        "reason": "覆盖不足，存在幻觉风险。",
        "basis_evidence": ["chunk-002"],
        "content_hash": "b" * 64,
        "created_at": _NOW,
        "truth": _TRUTH,
    }
    payload.update(overrides)
    return payload


def _vote(**overrides) -> dict:
    payload = {
        "contract_version": "vote.v1",
        "vote_id": "vote-001",
        "round": 1,
        "voter_role": "review",
        "participant_call_id": "call-00000003",
        "position": "warning",
        "reason": "存在中等风险。",
        "confidence": 0.8,
        "evidence_refs": ["chunk-002"],
        "created_at": _NOW,
        "truth": _TRUTH,
    }
    payload.update(overrides)
    return payload


def _arbitration(**overrides) -> dict:
    payload = {
        "contract_version": "arbitration.v1",
        "arbitration_id": "arb-001",
        "round": 1,
        "consumed_proposal_ids": ["prop-001"],
        "consumed_critique_ids": [],
        "consumed_vote_ids": ["vote-001"],
        "input_complete": True,
        "verdict": "accept",
        "reason": "输入完整且结论一致。",
        "rule_basis": ["quality_gate:approved"],
        "can_start_learning": True,
        "created_at": _NOW,
        "truth": _TRUTH,
    }
    payload.update(overrides)
    return payload


def _dispute(**overrides) -> dict:
    payload = {
        "contract_version": "dispute.v1",
        "dispute_id": "dis-001",
        "round": 1,
        "topic": "知识覆盖是否足够",
        "severity": "medium",
        "participants": ["planning", "review"],
        "opinions": {"planning": "覆盖足够。", "review": "覆盖不足。"},
        "evidence": ["chunk-001"],
        "status": "open",
        "created_at": _NOW,
    }
    payload.update(overrides)
    return payload


def _revision(**overrides) -> dict:
    payload = {
        "contract_version": "revision.v1",
        "revision_id": "rev-001",
        "round": 1,
        "kind": "modify",
        "changed_target": "course-001",
        "source": "user_intervention",
        "content_hash": "c" * 64,
        "user_intervention": True,
        "created_at": _NOW,
        "truth": _TRUTH,
    }
    payload.update(overrides)
    return payload


def test_all_six_contracts_construct() -> None:
    assert Proposal.model_validate(_proposal()).contract_version == "proposal.v1"
    assert Critique.model_validate(_critique()).contract_version == "critique.v1"
    assert Vote.model_validate(_vote()).contract_version == "vote.v1"
    assert Arbitration.model_validate(_arbitration()).contract_version == "arbitration.v1"
    assert Dispute.model_validate(_dispute()).contract_version == "dispute.v1"
    assert Revision.model_validate(_revision()).contract_version == "revision.v1"


@pytest.mark.parametrize(
    "factory",
    [_proposal, _critique, _vote, _arbitration, _dispute, _revision],
)
def test_unknown_version_rejected(factory) -> None:
    """未知版本语义：合同 Literal 版本约束整体拒绝（不静默按已知版本处理）。"""
    cls = {
        _proposal: Proposal,
        _critique: Critique,
        _vote: Vote,
        _arbitration: Arbitration,
        _dispute: Dispute,
        _revision: Revision,
    }[factory]
    with pytest.raises(ValidationError):
        cls.model_validate(factory(contract_version="unknown.v9"))


def test_governance_role_cannot_submit_proposal() -> None:
    for role in ("arbitrator", "user"):
        with pytest.raises(ValidationError):
            Proposal.model_validate(_proposal(role=role))


def test_proposal_requires_evidence() -> None:
    with pytest.raises(ValidationError):
        Proposal.model_validate(_proposal(evidence_refs=[]))


def test_critique_requires_basis_evidence() -> None:
    with pytest.raises(ValidationError):
        Critique.model_validate(_critique(basis_evidence=[]))


def test_vote_reason_required_unless_abstain() -> None:
    with pytest.raises(ValidationError):
        Vote.model_validate(_vote(reason=""))
    vote = Vote.model_validate(_vote(position="abstain", reason="", confidence=0.5))
    assert vote.position == "abstain"


def test_vote_confidence_range() -> None:
    with pytest.raises(ValidationError):
        Vote.model_validate(_vote(confidence=1.5))
    with pytest.raises(ValidationError):
        Vote.model_validate(_vote(confidence=-0.1))


def test_arbitration_incomplete_input_must_be_unresolved() -> None:
    with pytest.raises(ValidationError):
        Arbitration.model_validate(_arbitration(input_complete=False, verdict="accept"))
    arb = Arbitration.model_validate(
        _arbitration(input_complete=False, verdict="unresolved", can_start_learning=False)
    )
    assert arb.verdict == "unresolved"


def test_arbitration_requires_consumed_inputs() -> None:
    with pytest.raises(ValidationError):
        Arbitration.model_validate(_arbitration(consumed_proposal_ids=[]))
    with pytest.raises(ValidationError):
        Arbitration.model_validate(_arbitration(consumed_vote_ids=[]))


def test_dispute_every_participant_needs_opinion() -> None:
    with pytest.raises(ValidationError):
        Dispute.model_validate(_dispute(opinions={"planning": "仅一方意见。"}))


def test_round_upper_bound() -> None:
    assert MAX_COLLABORATION_ROUNDS == 3
    with pytest.raises(ValidationError):
        Proposal.model_validate(_proposal(round=4))
    Proposal.model_validate(_proposal(round=3))


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Proposal.model_validate(_proposal(sneaky_field="x"))


def test_revision_lineage_and_user_intervention() -> None:
    rev = Revision.model_validate(
        _revision(parent_revision_ids=["rev-000"], user_intervention=True)
    )
    assert rev.parent_revision_ids == ["rev-000"]
    assert rev.user_intervention is True
    regen = Revision.model_validate(
        _revision(kind="regenerate", source="regenerate", user_intervention=False)
    )
    assert regen.kind == "regenerate"
