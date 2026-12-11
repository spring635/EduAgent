"""Stage 11B 模拟验证：mock 替身多角色独立调用 trace 可审计性。

覆盖（docs/designs/stage11-multi-agent-dispute-schema-v1.md §6）：
- simulate_collaboration：6 角色独立 Proposal（独立 participant_call_id）、
  Critique、Vote、仲裁收口，全部 offline_rule（mock 替身）标识；
- trace 可审计：快照含全部产物，call_id 全局唯一；
- 用户干预轮次：REVISION lineage 生成后进入下一轮重新提案；
- 无真实 Provider：所有产物 execution_mode=offline_rule，不冒充真实多 Agent。

运行：python -m pytest tests/test_multi_agent_trace_simulation.py -q
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.models.generation import GenerationTask
from app.models.multi_agent import MultiAgentProposal
from app.models.user import UserAccount
from app.services import multi_agent_service as svc


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=Session, future=True)
    with session_factory() as session:
        session.add(
            UserAccount(
                id=1,
                username="multi-agent-trace-owner",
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


def test_simulated_independent_calls_produce_auditable_trace(db: Session) -> None:
    task = svc.simulate_collaboration(db, generation_task_id=1)
    assert task.state == "UNRESOLVED"

    snapshot = svc.collaboration_snapshot(db, task.id)
    proposals = snapshot["proposals"]
    critiques = snapshot["critiques"]
    votes = snapshot["votes"]
    assert len(proposals) == 6
    # 审查 #5 修复：每个 proposal 都有 critique 覆盖（评审错位轮转），
    # 数量与 proposals 一致（此前只覆盖 5 个，proposal[0] 无 critique）
    assert len(critiques) == 6
    assert len(votes) == 6
    assert snapshot["state"] == "UNRESOLVED"

    # participant_call_id 全局唯一（独立调用身份）
    call_ids = [p["proposal_id"] for p in proposals]  # 占位防误用
    rows = db.scalars(select(MultiAgentProposal)).all()
    call_id_set = {row.participant_call_id for row in rows}
    assert len(call_id_set) == len(rows)

    # 全部为 mock 替身标识，不冒充真实 Provider
    for row in rows:
        assert row.execution_mode == "offline_rule"
        assert row.provider_role == "none"


def test_simulated_user_intervention_creates_revision_lineage(db: Session) -> None:
    task = svc.simulate_collaboration(
        db, generation_task_id=2, user_intervention_round=1
    )
    assert task.state == "UNRESOLVED"
    snapshot = svc.collaboration_snapshot(db, task.id)
    revisions = snapshot["revisions"]
    assert len(revisions) == 1
    assert revisions[0]["user_intervention"] is True
    assert revisions[0]["kind"] == "regenerate"
    # 第二轮产物存在（REVISION -> PROPOSING 恢复）
    assert len(snapshot["proposals"]) == 12  # 两轮 × 6 角色


def test_simulated_trace_cannot_be_mistaken_for_multi_agent_independent(db: Session) -> None:
    """mock 替身 execution_mode 为 offline_rule：11A 口径下 collaboration_mode
    标识由上层决定（mock），不得标为 multi_agent_independent。"""
    task = svc.simulate_collaboration(db, generation_task_id=3)
    snapshot = svc.collaboration_snapshot(db, task.id)
    for proposal in snapshot["proposals"]:
        assert proposal["execution_mode"] == "offline_rule"
