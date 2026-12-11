"""The local launcher must use exactly one externally managed worker."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - register all metadata targets
from app.db.base import Base
from app.main import embedded_generation_worker_enabled
from app.models.generation import GenerationTask, LearningGoal
from app.models.user import UserAccount
from app.services import generation_runtime
from scripts import run_generation_worker


def test_external_worker_disables_only_the_api_embedded_worker() -> None:
    assert embedded_generation_worker_enabled(
        SimpleNamespace(generation_worker_enabled=True, generation_worker_external=False)
    ) is True
    assert embedded_generation_worker_enabled(
        SimpleNamespace(generation_worker_enabled=True, generation_worker_external=True)
    ) is False


def test_worker_cli_defaults_its_health_listener_to_loopback() -> None:
    parser = run_generation_worker.build_parser()
    args = parser.parse_args([])

    assert args.health_host == "127.0.0.1"
    assert embedded_generation_worker_enabled(
        SimpleNamespace(generation_worker_enabled=False, generation_worker_external=False)
    ) is False


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    with SessionLocal() as session:
        user = UserAccount(
            username="competition-worker-owner",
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
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _task(db: Session, *, competition: bool) -> GenerationTask:
    goal = db.query(LearningGoal).one()
    options: dict[str, object] = {"generation_mode": "project_fast"}
    if competition:
        options["_competition_demo"] = {
            "contract_version": "eduagent.competition-demo.v1",
            "data_scope": "demo",
            "fixture_family": "competition-rag-synthetic-fixture",
            "fixture_version": "competition-rag-v1",
            "session_id": "competition-local-demo-001",
            "persona": "beginner_student",
            "knowledge_binding": {
                "contract_version": "competition.knowledge-binding.v1",
                "knowledge_base_id": "eduagent-competition-rag-demo",
                "knowledge_base_version": "competition-rag-v1",
                "data_scope": "demo",
                "index_key": "competition-keyword-v1",
                "index_version_id": 1,
                "index_pointer_revision": 1,
                "release_id": 1,
                "release_revision": 1,
                "release_pointer_revision": 1,
            },
        }
    task = GenerationTask(
        user_id=goal.user_id,
        learning_goal_id=goal.id,
        status="created",
        current_stage="target_recognition",
        generation_options=options,
    )
    db.add(task)
    db.flush()
    generation_runtime.initialize_task_runtime(
        db,
        task=task,
        provider_request_limit=20,
        model_repair_limit=0,
    )
    db.commit()
    return task


def test_generic_worker_skips_competition_task_without_mutating_it(db: Session) -> None:
    competition_task = _task(db, competition=True)
    ordinary_task = _task(db, competition=False)

    guard = generation_runtime.claim_generation_task(
        db,
        worker_owner="ordinary-worker",
        lease_seconds=60,
    )

    assert guard is not None
    assert guard.task_id == ordinary_task.id
    db.refresh(competition_task)
    assert competition_task.status == "created"
    assert competition_task.worker_owner is None


def test_only_exact_competition_runner_owner_can_claim_its_bound_task(db: Session) -> None:
    task = _task(db, competition=True)

    assert generation_runtime.claim_generation_task(
        db,
        task_id=task.id,
        worker_owner="ordinary-worker",
        lease_seconds=60,
    ) is None

    guard = generation_runtime.claim_generation_task(
        db,
        task_id=task.id,
        worker_owner="competition-local:competition-local-demo-001:beginner_student",
        lease_seconds=60,
    )

    assert guard is not None
    assert guard.task_id == task.id
