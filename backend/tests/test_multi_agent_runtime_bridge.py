"""Stage 11 -> Stage 4 runtime bridge regression tests.

The HTTP-facing demo API deliberately remains post-generation and therefore
requires a completed parent.  These tests exercise the separate server-owned
worker path: a running generation task must be protected by its real Stage 4
lease before the multi-agent protocol can write, and its final trace must be
sealed into the ordinary decision checkpoint.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - register all FK targets
from app.db.base import Base
from app.models.generation import GenerationTask, GenerationTaskCheckpoint, LearningGoal
from app.models.multi_agent import (
    MultiAgentRuntimeCheckpoint,
    MultiAgentRuntimeExecution,
    MultiAgentTask,
)
from app.models.user import UserAccount
from app.services import generation_runtime
from app.services import multi_agent_service as svc


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    with SessionLocal() as session:
        user = UserAccount(
            username="multi-agent-runtime-owner",
            password_hash="x",
            role="user",
            status="active",
        )
        session.add(user)
        session.flush()
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Build a RAG learning path",
            confirmed=True,
        )
        session.add(goal)
        session.flush()
        task = GenerationTask(
            user_id=user.id,
            learning_goal_id=goal.id,
            status="created",
            current_stage="target_recognition",
            generation_options={},
        )
        session.add(task)
        session.flush()
        generation_runtime.initialize_task_runtime(
            session,
            task=task,
            deadline_seconds=600,
            provider_request_limit=3,
            model_repair_limit=2,
        )
        session.commit()
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _claim(db: Session) -> generation_runtime.GenerationRuntimeGuard:
    guard = generation_runtime.claim_generation_task(
        db,
        task_id=1,
        worker_owner="stage11-runtime-test-worker",
        lease_seconds=60,
    )
    assert guard is not None
    return guard


def _decision_context() -> dict[str, object]:
    return {
        "target_recognition": {"status": "ok"},
        "diagnosis": {"status": "ok"},
        "retrieval": {"status": "ok"},
        "planning": {"status": "ok"},
        "course_generation": {"status": "ok"},
        "practice_test": {"status": "ok"},
        "review": {"status": "ok"},
        "decision": {"status": "unresolved"},
    }


def _seed_review_checkpoint(
    db: Session,
    *,
    guard: generation_runtime.GenerationRuntimeGuard,
) -> dict[str, object]:
    context: dict[str, object] = {}
    for sequence, stage_code in enumerate(
        generation_runtime.GENERATION_STAGE_CODES[:-1], start=1
    ):
        context[stage_code] = {"status": "ok", "sequence": sequence}
        generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code=stage_code,
            sequence=sequence,
            context=context,
            evidence_trace=None,
        )
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.current_stage = "decision"
    db.commit()
    return {**context, "decision": {"status": "unresolved"}}


def test_runtime_guarded_simulation_seals_trace_in_decision_checkpoint(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)

    task = svc.simulate_collaboration(
        db,
        generation_task_id=guard.task_id,
        runtime_guard=guard,
        checkpoint_context=context,
    )
    db.commit()

    checkpoint = db.scalar(
        select(GenerationTaskCheckpoint).where(
            GenerationTaskCheckpoint.task_id == guard.task_id,
            GenerationTaskCheckpoint.stage_code == "decision",
        )
    )
    parent = db.get(GenerationTask, guard.task_id)
    assert checkpoint is not None
    assert checkpoint.sequence == len(generation_runtime.GENERATION_STAGE_CODES)
    assert isinstance(checkpoint.context_payload, Mapping)
    bridge = checkpoint.context_payload["_multi_agent_runtime"]
    assert bridge["multi_agent_task_id"] == task.id
    assert bridge["state"] == "UNRESOLVED"
    assert bridge["runtime_budget"]["provider_request_count"] == 0
    assert parent is not None and parent.status == "running"


def test_runtime_execution_is_append_only_and_never_persists_lease_token(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)

    task = svc.simulate_collaboration(
        db,
        generation_task_id=guard.task_id,
        runtime_guard=guard,
        checkpoint_context=context,
    )
    db.commit()

    execution = db.scalar(
        select(MultiAgentRuntimeExecution).where(
            MultiAgentRuntimeExecution.multi_agent_task_id == task.id
        )
    )
    assert execution is not None
    checkpoints = list(
        db.scalars(
            select(MultiAgentRuntimeCheckpoint)
            .where(MultiAgentRuntimeCheckpoint.execution_id == execution.id)
            .order_by(MultiAgentRuntimeCheckpoint.sequence)
        )
    )
    assert execution.generation_task_id == guard.task_id
    assert execution.lease_epoch == guard.lease_epoch
    assert execution.state == "checkpointed"
    assert execution.checkpoint_sequence == len(generation_runtime.GENERATION_STAGE_CODES)
    assert execution.last_checkpoint_sequence == 2
    assert [row.sequence for row in checkpoints] == [1, 2]
    assert all(len(row.content_hash) == 64 for row in checkpoints)
    assert "lease_token" not in str(execution.resume_cursor)
    assert all("lease_token" not in str(row.payload) for row in checkpoints)


def test_runtime_cancellation_request_is_persistent_and_append_only(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)
    task = svc.create_multi_agent_task(
        db,
        generation_task_id=guard.task_id,
        runtime_guard=guard,
    )
    execution = svc.begin_runtime_execution(
        db,
        task_id=task.id,
        runtime_guard=guard,
        checkpoint_context=context,
    )
    db.commit()

    requested = svc.request_runtime_cancellation(
        db,
        task_id=task.id,
        reason="operator_requested_cancel",
    )
    db.commit()
    checkpoints = list(
        db.scalars(
            select(MultiAgentRuntimeCheckpoint)
            .where(MultiAgentRuntimeCheckpoint.execution_id == execution.id)
            .order_by(MultiAgentRuntimeCheckpoint.sequence)
        )
    )

    assert requested.state == "cancel_requested"
    assert requested.cancel_reason == "operator_requested_cancel"
    assert requested.cancel_requested_at is not None
    assert [row.sequence for row in checkpoints] == [1, 2]
    assert checkpoints[-1].protocol_state == "cancel_requested"


def test_reclaimed_worker_applies_persisted_cancellation_under_new_fence(
    db: Session,
) -> None:
    first_guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=first_guard)
    task = svc.create_multi_agent_task(
        db,
        generation_task_id=first_guard.task_id,
        runtime_guard=first_guard,
    )
    execution = svc.begin_runtime_execution(
        db,
        task_id=task.id,
        runtime_guard=first_guard,
        checkpoint_context=context,
    )
    db.commit()
    svc.request_runtime_cancellation(db, task_id=task.id)
    parent = db.get(GenerationTask, first_guard.task_id)
    assert parent is not None
    parent.lease_expires_at = generation_runtime.utc_now() - timedelta(seconds=1)
    db.commit()

    cancelled_task = svc.run_leased_offline_simulation(
        db,
        generation_task_id=first_guard.task_id,
        worker_owner="stage11-runtime-cancel-recovery-worker",
        checkpoint_context=context,
    )
    db.commit()
    db.refresh(parent)
    db.refresh(execution)

    assert cancelled_task.state == "CANCELED"
    assert parent.status == "cancelled"
    assert execution.state == "cancelled"
    assert execution.lease_epoch == first_guard.lease_epoch + 1


def test_server_owned_bridge_reclaims_expired_lease_before_simulating(
    db: Session,
) -> None:
    first_guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=first_guard)
    parent = db.get(GenerationTask, first_guard.task_id)
    assert parent is not None
    parent.lease_expires_at = generation_runtime.utc_now() - timedelta(seconds=1)
    db.commit()

    task = svc.run_leased_offline_simulation(
        db,
        generation_task_id=first_guard.task_id,
        worker_owner="stage11-runtime-recovery-worker",
        checkpoint_context=context,
    )
    db.commit()
    db.refresh(parent)

    assert task.state == "UNRESOLVED"
    assert parent.status == "running"
    assert parent.lease_epoch == first_guard.lease_epoch + 1
    assert parent.recovery_count == 1


def test_runtime_guarded_simulation_rejects_forged_lease_before_writing(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)
    forged = generation_runtime.GenerationRuntimeGuard(
        task_id=guard.task_id,
        worker_owner=guard.worker_owner,
        lease_epoch=guard.lease_epoch,
        lease_token="forged-lease-token",
    )

    with pytest.raises(svc.MultiAgentStateError, match="generation_runtime_fenced"):
        svc.simulate_collaboration(
            db,
            generation_task_id=guard.task_id,
            runtime_guard=forged,
            checkpoint_context=context,
        )

    db.rollback()
    assert db.scalar(select(MultiAgentTask.id)) is None
    assert db.scalar(
        select(GenerationTaskCheckpoint.id).where(
            GenerationTaskCheckpoint.task_id == guard.task_id,
            GenerationTaskCheckpoint.stage_code == "decision",
        )
    ) is None


def test_runtime_guarded_simulation_rejects_parent_cancellation_before_writing(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.status = "cancelled"
    parent.worker_owner = None
    parent.lease_token = None
    parent.lease_expires_at = None
    db.commit()

    with pytest.raises(svc.MultiAgentStateError, match="generation_runtime_fenced"):
        svc.simulate_collaboration(
            db,
            generation_task_id=guard.task_id,
            runtime_guard=guard,
            checkpoint_context=context,
        )

    db.rollback()
    assert db.scalar(select(MultiAgentTask.id)) is None


def test_runtime_guarded_simulation_obeys_parent_deadline_budget(
    db: Session,
) -> None:
    guard = _claim(db)
    context = _seed_review_checkpoint(db, guard=guard)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.deadline_at = generation_runtime.utc_now() - timedelta(seconds=1)
    db.commit()

    with pytest.raises(svc.MultiAgentStateError, match="runtime_budget_exceeded"):
        svc.simulate_collaboration(
            db,
            generation_task_id=guard.task_id,
            runtime_guard=guard,
            checkpoint_context=context,
        )

    db.rollback()
    assert db.scalar(select(MultiAgentTask.id)) is None
