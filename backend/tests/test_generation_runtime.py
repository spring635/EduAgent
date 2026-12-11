from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  # register every FK target in Base.metadata
from app.agents import mock_orchestrator
from app.api.v1 import generation as generation_api
from app.core.config import get_settings
from app.core.exceptions import AppException
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, CourseSlide, UserCourse
from app.models.generation import (
    AgentLog,
    GenerationTask,
    GenerationTaskCheckpoint,
    GenerationTaskEvent,
    LearningGoal,
)
from app.models.formal_evidence import (
    FormalPreflightAuthorization,
    FormalSessionReservation,
    FormalSessionReservationTerminal,
    FormalSessionTaskBinding,
)
from app.models.user import UserAccount
from app.services import generation_runtime
from app.services import generation_artifact_service
from app.services import generation_service


UTC = timezone.utc


@pytest.fixture()
def runtime_store(tmp_path):
    database_path = tmp_path / "generation-runtime.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 5},
        future=True,
    )
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        connection.exec_driver_sql("PRAGMA busy_timeout=5000")
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(
        bind=engine,
        class_=Session,
        expire_on_commit=False,
        future=True,
    )
    try:
        yield SessionLocal
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def runtime_api(runtime_store, monkeypatch):
    SessionLocal = runtime_store
    monkeypatch.setenv(
        "SECRET_KEY",
        "test-secret-key-for-generation-runtime-api-32-bytes",
    )
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("VOICE_PROVIDER", "none")
    get_settings.cache_clear()

    def override_get_db():
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(
        generation_api,
        "_dispatch_runtime_task",
        lambda **_kwargs: None,
    )
    try:
        yield TestClient(app), SessionLocal
    finally:
        app.dependency_overrides.pop(get_db, None)
        get_settings.cache_clear()


def _api_login_and_goal(
    client: TestClient,
    *,
    username: str,
) -> tuple[str, int]:
    register = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    assert register.status_code == 200
    login = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    assert login.status_code == 200
    token = login.json()["data"]["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    recognize = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "I want to build a RAG course"},
        headers=auth,
    )
    assert recognize.status_code == 200
    goal_id = recognize.json()["data"]["learning_goal_id"]
    confirm = client.post(
        f"/api/v1/goals/{goal_id}/confirm",
        headers=auth,
    )
    assert confirm.status_code == 200
    return token, goal_id


def _api_generation_payload(
    goal_id: int,
    **overrides: bool,
) -> dict[str, object]:
    options = {
        "need_courseware": True,
        "need_practice_guide": True,
        "need_test_items": True,
        "need_learning_path": True,
        "need_review_report": True,
    }
    options.update(overrides)
    return {
        "learning_goal_id": goal_id,
        "generation_options": options,
    }


def _new_task(
    db: Session,
    *,
    status: str = "created",
    now: datetime,
    deadline_seconds: int = 120,
    provider_request_limit: int = 3,
    model_repair_limit: int = 2,
    initialize_runtime: bool = True,
) -> GenerationTask:
    suffix = uuid4().hex
    user = UserAccount(
        username=f"runtime-{suffix}",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="Build a persistent RAG course",
        topic="RAG",
        confirmed=True,
    )
    db.add(goal)
    db.flush()
    task = GenerationTask(
        user_id=user.id,
        learning_goal_id=goal.id,
        status=status,
        current_stage="target_recognition",
        generation_options={},
    )
    db.add(task)
    db.flush()
    if initialize_runtime:
        generation_runtime.initialize_task_runtime(
            db,
            task=task,
            now=now,
            deadline_seconds=deadline_seconds,
            provider_request_limit=provider_request_limit,
            model_repair_limit=model_repair_limit,
        )
    db.commit()
    db.refresh(task)
    return task


def _new_formal_task(
    db: Session,
    *,
    now: datetime,
) -> GenerationTask:
    """Create the formal-shaped task a generic worker must never own."""

    task = _new_task(db, now=now)
    task.generation_options = {
        "generation_mode": "full",
        "course_variant": "formal",
        "is_preview": False,
        "_task_meta": {
            "execution_mode": "live",
            "profile_source": "diagnosed",
        },
    }
    db.commit()
    db.refresh(task)
    return task


def _competition_knowledge_binding(**overrides: object) -> dict[str, object]:
    binding: dict[str, object] = {
        "contract_version": "competition.knowledge-binding.v1",
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_base_version": "competition-rag-v1",
        "data_scope": "demo",
        "index_key": "competition-keyword-v1",
        "index_version_id": 11,
        "index_pointer_revision": 12,
        "release_id": 13,
        "release_revision": 14,
        "release_pointer_revision": 15,
    }
    binding.update(overrides)
    return binding


def _new_competition_task(
    db: Session,
    *,
    now: datetime,
    knowledge_binding: object,
) -> GenerationTask:
    task = _new_task(db, now=now)
    task.generation_options = {
        "generation_mode": "project_fast",
        "course_variant": "preview",
        "is_preview": True,
        "_competition_demo": {
            "contract_version": "eduagent.competition-demo.v1",
            "data_scope": "demo",
            "fixture_family": "competition-rag-synthetic-fixture",
            "fixture_version": "competition-rag-v1",
            "session_id": "competition-local-20260813-runtime-binding",
            "persona": "beginner_student",
            "knowledge_binding": knowledge_binding,
        },
    }
    db.commit()
    db.refresh(task)
    return task


def _bind_formal_three_persona_bundle(
    db: Session,
    *,
    tasks: dict[str, GenerationTask],
    now: datetime,
    terminal: bool = False,
) -> FormalSessionReservation:
    """Persist the minimum server-ledger shape for runtime isolation tests.

    This fixture intentionally verifies only the runtime's read-only admission
    boundary.  Full course/release authority is separately exercised by the
    formal generation/evidence suites before Provider dispatch.
    """

    assert set(tasks) == {
        "beginner",
        "backend_developer",
        "knowledge_operator",
    }
    suffix = uuid4().hex
    candidate_sha = "a" * 40
    hashes = {
        "runner_sha256": "1" * 64,
        "contract_sha256": "2" * 64,
        "config_sha256": "3" * 64,
    }
    common = {
        "candidate_sha": candidate_sha,
        "candidate_branch": "codex/formal-delivery-preprod",
        "session_id": f"formal-runtime-session-{suffix}",
        "run_id": f"formal-runtime-run-{suffix}",
        **hashes,
        "budget_limit_cny_micros": 80_000_000,
        "logical_dispatch_limit": 160,
        "physical_dispatch_limit": 160,
        "data_scope": "formal",
        "expires_at": now + timedelta(minutes=5),
    }
    authorization = FormalPreflightAuthorization(
        authorization_id=f"formal-runtime-auth-{suffix}",
        run_kind="provider_acceptance",
        manifest_sha256="4" * 64,
        preflight_sha256="5" * 64,
        formal_release_sha256="6" * 64,
        formal_binding_sha256="7" * 64,
        clean_worktree_sha256="8" * 64,
        prepared_targets_sha256="9" * 64,
        status="AUTHORIZED",
        **common,
    )
    db.add(authorization)
    db.flush()
    reservation = FormalSessionReservation(
        reservation_id=f"formal-runtime-reservation-{suffix}",
        run_kind="provider_acceptance",
        preflight_authorization_id=authorization.id,
        **common,
    )
    db.add(reservation)
    db.flush()
    bundle_id = f"formal-runtime-bundle-{suffix}"
    for offset, persona in enumerate(sorted(tasks), start=1):
        task = tasks[persona]
        db.add(
            FormalSessionTaskBinding(
                reservation_id=reservation.id,
                bundle_id=bundle_id,
                persona=persona,
                generation_task_id=task.id,
                # The runtime admission check never dereferences these
                # authority FKs; formal gateway tests cover their full
                # server-derived resolution separately.
                learner_profile_id=10_000 + offset,
                course_id=20_000 + offset,
                course_knowledge_binding_id=30_000 + offset,
                candidate_sha=candidate_sha,
                initial_task_status="created",
                initial_provider_request_count=0,
                initial_model_repair_count=0,
                data_scope="formal",
                binding_sha256="f" * 64,
            )
        )
    if terminal:
        db.add(
            FormalSessionReservationTerminal(
                reservation_id=reservation.id,
                status="FAILED",
                reason_code="test_terminal",
                actual_cost_cny_micros=0,
                logical_dispatches=0,
                physical_dispatches=0,
            )
        )
    db.commit()
    db.refresh(reservation)
    return reservation


def _claim(
    SessionLocal: sessionmaker[Session],
    *,
    owner: str,
    now: datetime,
    lease_seconds: int = 10,
    task_id: int | None = None,
) -> generation_runtime.GenerationRuntimeGuard | None:
    with SessionLocal() as db:
        return generation_runtime.claim_generation_task(
            db,
            worker_owner=owner,
            lease_seconds=lease_seconds,
            now=now,
            task_id=task_id,
        )


def test_two_workers_atomically_claim_one_task(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=now).id

    barrier = Barrier(2)

    def compete(owner: str):
        barrier.wait(timeout=5)
        return _claim(SessionLocal, owner=owner, now=now)

    with ThreadPoolExecutor(max_workers=2) as pool:
        guards = list(pool.map(compete, ("worker-a", "worker-b")))

    winners = [guard for guard in guards if guard is not None]
    assert len(winners) == 1
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        events = db.scalars(
            select(GenerationTaskEvent)
            .where(GenerationTaskEvent.task_id == task_id)
            .order_by(GenerationTaskEvent.id)
        ).all()
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == winners[0].worker_owner
        assert task.lease_epoch == 1
        assert [event.event_type for event in events].count("task_claimed") == 1


def test_only_specialized_competition_owner_can_claim_valid_bound_task(
    runtime_store,
):
    SessionLocal = runtime_store
    now = datetime(2026, 8, 13, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_competition_task(
            db,
            now=now,
            knowledge_binding=_competition_knowledge_binding(),
        ).id

    assert _claim(
        SessionLocal,
        owner="generic-worker",
        now=now,
        task_id=task_id,
    ) is None
    guard = _claim(
        SessionLocal,
        owner=(
            "competition-local:"
            "competition-local-20260813-runtime-binding:beginner_student"
        ),
        now=now,
        task_id=task_id,
    )
    assert guard is not None
    assert guard.task_id == task_id


@pytest.mark.parametrize(
    "knowledge_binding",
    [
        None,
        {},
        _competition_knowledge_binding(index_version_id=0),
        _competition_knowledge_binding(release_revision=True),
    ],
)
@pytest.mark.parametrize(
    "worker_owner",
    [
        "generic-worker",
        (
            "competition-local:"
            "competition-local-20260813-runtime-binding:beginner_student"
        ),
    ],
)
def test_generic_and_specialized_claims_refuse_malformed_competition_binding(
    runtime_store,
    knowledge_binding: object,
    worker_owner: str,
):
    SessionLocal = runtime_store
    now = datetime(2026, 8, 13, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_competition_task(
            db,
            now=now,
            knowledge_binding=knowledge_binding,
        ).id

    assert _claim(
        SessionLocal,
        owner=worker_owner,
        now=now,
        task_id=task_id,
    ) is None
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "created"
        assert task.worker_owner is None
        assert task.safe_failure_code is None


def test_generic_worker_skips_unbound_formal_task_without_claim_or_terminal_mutation(
    runtime_store,
):
    """A formal-looking task cannot become a generic worker failure sink."""

    SessionLocal = runtime_store
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task = _new_formal_task(db, now=now)
        task.status = "running"
        task.worker_owner = "legacy-external-worker"
        task.lease_epoch = 4
        task.lease_token = "legacy-formal-lease"
        task.lease_expires_at = now - timedelta(seconds=1)
        task.heartbeat_at = now - timedelta(seconds=2)
        db.commit()
        task_id = task.id
        before_event_ids = list(
            db.scalars(
                select(GenerationTaskEvent.id).where(
                    GenerationTaskEvent.task_id == task_id
                )
            )
        )

    assert (
        _claim(
            SessionLocal,
            owner="generic-worker",
            now=now,
            task_id=task_id,
        )
        is None
    )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        event_ids = list(
            db.scalars(
                select(GenerationTaskEvent.id).where(
                    GenerationTaskEvent.task_id == task_id
                )
            )
        )
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == "legacy-external-worker"
        assert task.lease_epoch == 4
        assert task.lease_token == "legacy-formal-lease"
        assert task.safe_failure_code is None
        assert event_ids == before_event_ids


def test_generic_worker_skips_incomplete_formal_bundle_and_claims_regular_work(
    runtime_store,
):
    """An incomplete formal bundle must neither be leased nor starve normal work."""

    SessionLocal = runtime_store
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        formal_task = _new_formal_task(db, now=now)
        regular_task = _new_task(db, now=now)
        # A forged single binding must not substitute for the atomic three-persona
        # server bundle.  It is deliberately not backed by a reservation.
        db.add(
            FormalSessionTaskBinding(
                reservation_id=1,
                bundle_id="forged-incomplete-bundle",
                persona="beginner",
                generation_task_id=formal_task.id,
                learner_profile_id=1,
                course_id=1,
                course_knowledge_binding_id=1,
                candidate_sha="a" * 40,
                initial_task_status="created",
                initial_provider_request_count=0,
                initial_model_repair_count=0,
                data_scope="formal",
                binding_sha256="f" * 64,
            )
        )
        db.commit()
        formal_task_id = formal_task.id
        regular_task_id = regular_task.id
        before_formal_event_ids = list(
            db.scalars(
                select(GenerationTaskEvent.id).where(
                    GenerationTaskEvent.task_id == formal_task_id
                )
            )
        )

    guard = _claim(SessionLocal, owner="generic-worker", now=now)
    assert guard is not None
    assert guard.task_id == regular_task_id

    with SessionLocal() as db:
        formal_task = db.get(GenerationTask, formal_task_id)
        formal_event_ids = list(
            db.scalars(
                select(GenerationTaskEvent.id).where(
                    GenerationTaskEvent.task_id == formal_task_id
                )
            )
        )
        assert formal_task is not None
        assert formal_task.status == "created"
        assert formal_task.worker_owner is None
        assert formal_task.safe_failure_code is None
        assert formal_event_ids == before_formal_event_ids


def test_generic_worker_can_claim_personal_full_learning_task(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 8, 15, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task = _new_task(db, now=now)
        task.generation_options = {
            "generation_mode": "full",
            "course_variant": "personal",
            "is_preview": False,
        }
        db.commit()
        task_id = task.id

    guard = _claim(
        SessionLocal,
        owner="generic-personal-learning-worker",
        now=now,
        task_id=task_id,
    )

    assert guard is not None
    assert guard.task_id == task_id
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == "generic-personal-learning-worker"


def test_only_bound_formal_runner_can_claim_active_three_persona_bundle(runtime_store):
    """A valid formal task stays behind its reservation-specific worker identity."""

    SessionLocal = runtime_store
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        tasks = {
            persona: _new_formal_task(db, now=now)
            for persona in (
                "beginner",
                "backend_developer",
                "knowledge_operator",
            )
        }
        reservation = _bind_formal_three_persona_bundle(db, tasks=tasks, now=now)
        task_id = tasks["beginner"].id
        authorized_owner = (
            "formal-provider-acceptance:"
            f"{reservation.session_id}:beginner"
        )

    assert (
        _claim(
            SessionLocal,
            owner="generic-external-worker",
            now=now,
            task_id=task_id,
        )
        is None
    )
    guard = _claim(
        SessionLocal,
        owner=authorized_owner,
        now=now,
        task_id=task_id,
    )
    assert guard is not None
    assert guard.worker_owner == authorized_owner

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == authorized_owner
        assert task.lease_epoch == 1


def test_terminal_formal_reservation_cannot_be_claimed_by_formal_owner(runtime_store):
    """An owner-shaped string cannot revive an already consumed reservation."""

    SessionLocal = runtime_store
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        tasks = {
            persona: _new_formal_task(db, now=now)
            for persona in (
                "beginner",
                "backend_developer",
                "knowledge_operator",
            )
        }
        reservation = _bind_formal_three_persona_bundle(
            db,
            tasks=tasks,
            now=now,
            terminal=True,
        )
        task_id = tasks["knowledge_operator"].id
        authorized_owner = (
            "formal-provider-acceptance:"
            f"{reservation.session_id}:knowledge_operator"
        )

    assert (
        _claim(
            SessionLocal,
            owner=authorized_owner,
            now=now,
            task_id=task_id,
        )
        is None
    )
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "created"
        assert task.worker_owner is None
        assert task.safe_failure_code is None


def test_formal_runtime_claim_race_keeps_one_strict_lease(runtime_store):
    """Two formal runner attempts still rely on the Stage-4 lease fence."""

    SessionLocal = runtime_store
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        tasks = {
            persona: _new_formal_task(db, now=now)
            for persona in (
                "beginner",
                "backend_developer",
                "knowledge_operator",
            )
        }
        reservation = _bind_formal_three_persona_bundle(db, tasks=tasks, now=now)
        task_id = tasks["backend_developer"].id
        owner = (
            "formal-provider-acceptance:"
            f"{reservation.session_id}:backend_developer"
        )

    barrier = Barrier(2)

    def compete():
        barrier.wait(timeout=5)
        return _claim(
            SessionLocal,
            owner=owner,
            now=now,
            task_id=task_id,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        guards = list(pool.map(lambda _unused: compete(), range(2)))

    winners = [guard for guard in guards if guard is not None]
    assert len(winners) == 1
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        events = db.scalars(
            select(GenerationTaskEvent)
            .where(GenerationTaskEvent.task_id == task_id)
            .order_by(GenerationTaskEvent.id)
        ).all()
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == owner
        assert task.lease_epoch == 1
        assert [event.event_type for event in events].count("task_claimed") == 1


def test_generic_worker_execution_defers_formal_task_without_terminal_failure(
    runtime_store,
    monkeypatch,
):
    """A stale/external generic guard must not turn formal rejection into FAILED."""

    SessionLocal = runtime_store
    now = generation_runtime.utc_now()
    with SessionLocal() as db:
        task = _new_formal_task(db, now=now)
        task.status = "running"
        task.worker_owner = "generic-external-worker"
        task.lease_epoch = 1
        task.lease_token = "generic-formal-lease"
        task.lease_expires_at = now + timedelta(minutes=1)
        db.commit()
        task_id = task.id

    import app.core.config as config_module

    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: SimpleNamespace(app_env="production"),
    )
    worker = generation_runtime.GenerationWorker(
        session_factory=SessionLocal,
        lease_seconds=30,
        heartbeat_seconds=30,
        poll_seconds=1,
        max_recoveries=3,
        enabled=True,
    )
    worker._execute_task(
        generation_runtime.GenerationRuntimeGuard(
            task_id=task_id,
            worker_owner="generic-external-worker",
            lease_epoch=1,
            lease_token="generic-formal-lease",
        )
    )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == "generic-external-worker"
        assert task.lease_token == "generic-formal-lease"
        assert task.safe_failure_code is None


def test_concurrent_idempotent_creation_returns_one_task(runtime_store):
    SessionLocal = runtime_store
    with SessionLocal() as db:
        suffix = uuid4().hex
        user = UserAccount(
            username=f"idempotent-{suffix}",
            password_hash="not-used",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Build one RAG course",
            topic="RAG",
            confirmed=True,
        )
        db.add(goal)
        db.commit()
        user_id = user.id
        goal_id = goal.id

    barrier = Barrier(2)
    key = f"generation-{uuid4()}"
    options = {
        "need_courseware": True,
        "need_practice_guide": True,
        "need_test_items": True,
        "need_learning_path": True,
        "need_review_report": True,
    }

    def create_once():
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            return generation_service.create_generation_task(
                db,
                user_id=user_id,
                learning_goal_id=goal_id,
                generation_options=options,
                idempotency_key=key,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create_once(), range(2)))

    assert results[0]["task_id"] == results[1]["task_id"]
    with SessionLocal() as db:
        tasks = db.scalars(
            select(GenerationTask).where(GenerationTask.user_id == user_id)
        ).all()
        events = db.scalars(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == results[0]["task_id"],
                GenerationTaskEvent.event_type == "task_created",
            )
        ).all()
        assert len(tasks) == 1
        assert tasks[0].idempotency_key == key
        assert len(events) == 1

        with pytest.raises(AppException) as raised:
            generation_service.create_generation_task(
                db,
                user_id=user_id,
                learning_goal_id=goal_id,
                generation_options={**options, "need_courseware": False},
                idempotency_key=key,
            )
        assert getattr(raised.value, "code", None) == 409
        assert str(getattr(raised.value, "message", "")) == (
            "generation_idempotency_conflict"
        )


def test_idempotency_header_replays_same_payload_and_rejects_conflict(runtime_api):
    client, SessionLocal = runtime_api
    token, goal_id = _api_login_and_goal(
        client,
        username=f"runtime-api-idempotency-{uuid4().hex}",
    )
    key = str(uuid4())
    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": key,
    }
    payload = _api_generation_payload(goal_id)

    first = client.post(
        "/api/v1/generation/tasks",
        json=payload,
        headers=headers,
    )
    replay = client.post(
        "/api/v1/generation/tasks",
        json=payload,
        headers=headers,
    )
    conflict = client.post(
        "/api/v1/generation/tasks",
        json=_api_generation_payload(goal_id, need_courseware=False),
        headers=headers,
    )

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.json()["data"]["task_id"] == first.json()["data"]["task_id"]
    assert conflict.status_code == 409
    assert conflict.json()["message"] == "generation_idempotency_conflict"
    with SessionLocal() as db:
        task_id = first.json()["data"]["task_id"]
        tasks = db.scalars(
            select(GenerationTask).where(GenerationTask.idempotency_key == key)
        ).all()
        created_events = db.scalars(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_created",
            )
        ).all()
        assert len(tasks) == 1
        assert len(created_events) == 1


def test_task_runtime_api_never_exposes_worker_or_checkpoint_payload(runtime_api):
    client, SessionLocal = runtime_api
    token, goal_id = _api_login_and_goal(
        client,
        username=f"runtime-api-privacy-{uuid4().hex}",
    )
    auth = {"Authorization": f"Bearer {token}"}
    create = client.post(
        "/api/v1/generation/tasks",
        json=_api_generation_payload(goal_id),
        headers=auth,
    )
    assert create.status_code == 200
    task_id = create.json()["data"]["task_id"]
    owner_canary = "PRIVATE_WORKER_OWNER_CANARY"
    token_canary = "PRIVATE_LEASE_TOKEN_CANARY"
    payload_canary = "PRIVATE_CHECKPOINT_PAYLOAD_CANARY"
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        task.worker_owner = owner_canary
        task.lease_token = token_canary
        db.add(
            GenerationTaskCheckpoint(
                task_id=task_id,
                stage_code="target_recognition",
                sequence=1,
                contract_version=generation_runtime.CHECKPOINT_CONTRACT_VERSION,
                context_payload={"private": payload_canary},
                evidence_trace_payload={"private": payload_canary},
                content_hash="a" * 64,
            )
        )
        db.commit()

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}",
        headers=auth,
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["runtime"]["contract_version"] == "generation.runtime.v1"
    assert body["runtime"]["checkpoint"] == {
        "stage_code": "target_recognition",
        "sequence": 1,
        "content_hash": "a" * 64,
        "created_at": body["runtime"]["checkpoint"]["created_at"],
    }
    serialized = response.text
    assert owner_canary not in serialized
    assert token_canary not in serialized
    assert payload_canary not in serialized
    assert "worker_owner" not in serialized
    assert "lease_token" not in serialized
    assert "context_payload" not in serialized
    assert "evidence_trace_payload" not in serialized


def test_events_api_is_paginated_tenant_scoped_and_privacy_safe(runtime_api):
    client, SessionLocal = runtime_api
    first_token, first_goal_id = _api_login_and_goal(
        client,
        username=f"runtime-api-events-a-{uuid4().hex}",
    )
    second_token, _ = _api_login_and_goal(
        client,
        username=f"runtime-api-events-b-{uuid4().hex}",
    )
    first_auth = {"Authorization": f"Bearer {first_token}"}
    create = client.post(
        "/api/v1/generation/tasks",
        json=_api_generation_payload(first_goal_id),
        headers=first_auth,
    )
    assert create.status_code == 200
    task_id = create.json()["data"]["task_id"]
    canary = "PRIVATE_EVENT_METADATA_CANARY"
    with SessionLocal() as db:
        generation_runtime.append_generation_event(
            db,
            task_id=task_id,
            event_type="stage_started",
            stage_code="diagnosis",
            metadata={
                "attempt_count": 1,
                "private_prompt": canary,
            },
        )
        generation_runtime.append_generation_event(
            db,
            task_id=task_id,
            event_type="checkpoint_saved",
            stage_code="diagnosis",
            metadata={"checkpoint_sequence": 1},
        )
        db.commit()

    first_page = client.get(
        f"/api/v1/generation/tasks/{task_id}/events",
        params={"limit": 2},
        headers=first_auth,
    )
    assert first_page.status_code == 200
    first_data = first_page.json()["data"]
    assert [event["event_type"] for event in first_data["events"]] == [
        "task_created",
        "stage_started",
    ]
    assert first_data["events"][1]["metadata"] == {"attempt_count": 1}
    assert first_data["has_more"] is True
    assert canary not in first_page.text

    second_page = client.get(
        f"/api/v1/generation/tasks/{task_id}/events",
        params={
            "after_event_id": first_data["next_after_event_id"],
            "limit": 2,
        },
        headers=first_auth,
    )
    assert second_page.status_code == 200
    assert [
        event["event_type"]
        for event in second_page.json()["data"]["events"]
    ] == ["checkpoint_saved"]
    assert second_page.json()["data"]["has_more"] is False

    forbidden = client.get(
        f"/api/v1/generation/tasks/{task_id}/events",
        headers={"Authorization": f"Bearer {second_token}"},
    )
    assert forbidden.status_code == 404
    assert forbidden.json()["message"] == "generation_task_not_found"


def test_resume_api_wakes_expired_task_and_rejects_terminal_state(runtime_api):
    client, SessionLocal = runtime_api
    token, goal_id = _api_login_and_goal(
        client,
        username=f"runtime-api-resume-{uuid4().hex}",
    )
    auth = {"Authorization": f"Bearer {token}"}
    create = client.post(
        "/api/v1/generation/tasks",
        json=_api_generation_payload(goal_id),
        headers=auth,
    )
    assert create.status_code == 200
    task_id = create.json()["data"]["task_id"]
    started_at = generation_runtime.utc_now()
    guard = _claim(
        SessionLocal,
        owner="resume-worker",
        now=started_at,
        lease_seconds=5,
    )
    assert guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        task = db.get(GenerationTask, task_id)
        assert task is not None
        task.lease_expires_at = started_at - timedelta(seconds=1)
        db.commit()

    resumed = client.post(
        f"/api/v1/generation/tasks/{task_id}/resume",
        headers=auth,
    )
    assert resumed.status_code == 200
    resumed_data = resumed.json()["data"]
    assert resumed_data["status"] == "running"
    assert resumed_data["runtime"]["can_resume"] is True
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        resumed_events = db.scalars(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_resumed",
            )
        ).all()
        assert task is not None
        assert task.worker_owner is None
        assert task.lease_token is None
        assert len(resumed_events) == 1

    recovered_guard = _claim(
        SessionLocal,
        owner="resumed-worker",
        now=generation_runtime.utc_now() + timedelta(seconds=1),
        lease_seconds=120,
    )
    assert recovered_guard is not None
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == "resumed-worker"
        assert task.attempt_count == 2
        assert task.recovery_count == 1

    cancelled = client.post(
        f"/api/v1/generation/tasks/{task_id}/cancel",
        headers=auth,
    )
    assert cancelled.status_code == 200
    rejected = client.post(
        f"/api/v1/generation/tasks/{task_id}/resume",
        headers=auth,
    )
    assert rejected.status_code == 409
    assert rejected.json()["message"] == "generation_task_terminal"


def test_heartbeat_renews_only_the_active_lease(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    guard = _claim(
        SessionLocal,
        owner="heartbeat-worker",
        now=started_at,
        lease_seconds=10,
    )
    assert guard is not None

    heartbeat_at = started_at + timedelta(seconds=6)
    with SessionLocal() as db:
        assert generation_runtime.heartbeat_generation_task(
            db,
            guard=guard,
            lease_seconds=10,
            now=heartbeat_at,
        )
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert generation_runtime._aware(task.heartbeat_at) == heartbeat_at
        assert generation_runtime._aware(task.lease_expires_at) == (
            heartbeat_at + timedelta(seconds=10)
        )

    stale_guard = generation_runtime.GenerationRuntimeGuard(
        task_id=guard.task_id,
        worker_owner=guard.worker_owner,
        lease_epoch=guard.lease_epoch - 1,
        lease_token=guard.lease_token,
    )
    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            generation_runtime.heartbeat_generation_task(
                db,
                guard=stale_guard,
                now=heartbeat_at,
            )


def test_unrecoverable_failure_cas_preserves_boundary_heartbeat(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    guard = _claim(
        SessionLocal,
        owner="boundary-heartbeat-worker",
        now=started_at,
        lease_seconds=10,
    )
    assert guard is not None

    with SessionLocal() as db:
        stale_candidate = db.get(GenerationTask, task_id)
        assert stale_candidate is not None
        db.expunge(stale_candidate)

    heartbeat_at = started_at + timedelta(seconds=9)
    with SessionLocal() as db:
        generation_runtime.heartbeat_generation_task(
            db,
            guard=guard,
            lease_seconds=20,
            now=heartbeat_at,
        )

    takeover_observed_at = started_at + timedelta(seconds=11)
    with SessionLocal() as db:
        generation_runtime._fail_unrecoverable_task(
            db,
            task=stale_candidate,
            reason_code="recovery_checkpoint_missing",
            observed_at=takeover_observed_at,
        )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        failed_event = db.scalar(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_failed",
            )
        )
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == guard.worker_owner
        assert task.lease_token == guard.lease_token
        assert generation_runtime._aware(task.lease_expires_at) > (
            takeover_observed_at
        )
        assert failed_event is None


def test_resume_rejects_active_lease_without_clearing_guard(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task = _new_task(db, now=started_at)
        task_id = task.id
        user_id = task.user_id
    guard = _claim(
        SessionLocal,
        owner="active-resume-worker",
        now=started_at,
        lease_seconds=30,
    )
    assert guard is not None

    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeError,
            match="generation_task_lease_active",
        ):
            generation_runtime.resume_task(
                db,
                user_id=user_id,
                task_id=task_id,
                now=started_at + timedelta(seconds=1),
            )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        resumed_event = db.scalar(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_resumed",
            )
        )
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == guard.worker_owner
        assert task.lease_epoch == guard.lease_epoch
        assert task.lease_token == guard.lease_token
        assert resumed_event is None


def test_lease_transfer_fences_every_old_epoch_write(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    old_guard = _claim(
        SessionLocal,
        owner="old-worker",
        now=started_at,
        lease_seconds=5,
    )
    assert old_guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=old_guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        db.commit()

    transferred_at = started_at + timedelta(seconds=6)
    new_guard = _claim(
        SessionLocal,
        owner="new-worker",
        now=transferred_at,
        lease_seconds=20,
    )
    assert new_guard is not None
    assert new_guard.task_id == old_guard.task_id
    assert new_guard.lease_epoch == old_guard.lease_epoch + 1

    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            generation_runtime.write_stage_checkpoint(
                db,
                guard=old_guard,
                stage_code="diagnosis",
                sequence=2,
                context={"diagnosis": {"level": "beginner"}},
                evidence_trace=None,
                now=transferred_at,
            )
        db.rollback()
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            generation_runtime.reserve_runtime_budget(
                db,
                guard=old_guard,
                kind="provider_request",
                now=transferred_at,
            )

    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=new_guard,
            stage_code="diagnosis",
            sequence=2,
            context={
                "target_recognition": {"topic": "RAG"},
                "diagnosis": {"level": "beginner"},
            },
            evidence_trace={"contract_version": "trace.v1"},
            now=transferred_at,
        )
        db.commit()
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.worker_owner == "new-worker"
        assert task.recovery_count == 1
        assert task.attempt_count == 2


def test_late_stage_result_cannot_write_log_or_checkpoint_after_transfer(
    runtime_store,
    monkeypatch,
):
    SessionLocal = runtime_store
    started_at = generation_runtime.utc_now()
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    old_guard = _claim(
        SessionLocal,
        owner="stage-worker-1",
        now=started_at,
        lease_seconds=5,
    )
    assert old_guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=old_guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        db.commit()

    replacement_guard = None

    def late_handler(*args, **kwargs):
        nonlocal replacement_guard
        replacement_guard = _claim(
            SessionLocal,
            owner="stage-worker-2",
            now=started_at + timedelta(seconds=6),
            lease_seconds=120,
        )
        assert replacement_guard is not None
        return {"level": "beginner"}

    monkeypatch.setattr(
        mock_orchestrator,
        "_stage_handler",
        lambda _name: late_handler,
    )
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        goal = db.get(LearningGoal, task.learning_goal_id)
        assert goal is not None
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            mock_orchestrator._execute_stage(
                db,
                task=task,
                goal=goal,
                stage={
                    "key": "diagnosis",
                    "name": "Diagnosis",
                    "handler": "late_handler",
                    "progress": 20,
                },
                context={"target_recognition": {"topic": "RAG"}},
                runtime_guard=old_guard,
                checkpoint_sequence=2,
            )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        diagnosis_checkpoint = db.scalar(
            select(GenerationTaskCheckpoint).where(
                GenerationTaskCheckpoint.task_id == task_id,
                GenerationTaskCheckpoint.stage_code == "diagnosis",
            )
        )
        diagnosis_logs = db.scalars(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "diagnosis",
            )
        ).all()
        assert replacement_guard is not None
        assert task is not None
        assert task.worker_owner == replacement_guard.worker_owner
        assert task.lease_epoch == replacement_guard.lease_epoch
        assert diagnosis_checkpoint is None
        assert len(diagnosis_logs) == 1
        assert diagnosis_logs[0].status == "running"
        assert diagnosis_logs[0].output_data is None


def test_checkpoint_resume_validates_continuity_and_hash(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=now).id
    guard = _claim(SessionLocal, owner="checkpoint-worker", now=now)
    assert guard is not None
    context = {
        "target_recognition": {
            "topic": "RAG",
            "captured_at": now,
        }
    }
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code="target_recognition",
            sequence=1,
            context=context,
            evidence_trace={"used_chunks": ["rag-intro#1"]},
            now=now,
        )
        db.commit()

    with SessionLocal() as db:
        restored = generation_runtime.load_latest_checkpoint(
            db,
            task_id=task_id,
            stage_codes=["target_recognition", "diagnosis"],
        )
        assert restored is not None
        assert restored.stage_code == "target_recognition"
        assert restored.sequence == 1
        assert restored.context["target_recognition"]["topic"] == "RAG"

        checkpoint = db.scalar(
            select(GenerationTaskCheckpoint).where(
                GenerationTaskCheckpoint.task_id == task_id
            )
        )
        assert checkpoint is not None
        checkpoint.context_payload = {"target_recognition": {"topic": "tampered"}}
        db.commit()

    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeCheckpointError,
            match="generation_checkpoint_hash_mismatch",
        ):
            generation_runtime.load_latest_checkpoint(
                db,
                task_id=task_id,
                stage_codes=["target_recognition", "diagnosis"],
            )


def test_recovery_skips_checkpointed_stage_end_to_end(runtime_store, monkeypatch):
    SessionLocal = runtime_store
    started_at = generation_runtime.utc_now()
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    first_guard = _claim(
        SessionLocal,
        owner="restart-worker-1",
        now=started_at,
        lease_seconds=5,
    )
    assert first_guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=first_guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        db.commit()
    recovered_guard = _claim(
        SessionLocal,
        owner="restart-worker-2",
        now=started_at + timedelta(seconds=6),
        lease_seconds=120,
    )
    assert recovered_guard is not None

    calls = {"target": 0, "diagnosis": 0}

    def target_handler(*args, **kwargs):
        calls["target"] += 1
        return {"topic": "must-not-run"}

    def diagnosis_handler(*args, **kwargs):
        calls["diagnosis"] += 1
        return {"level": "beginner", "source": "rule"}

    stages = [
        {
            "key": "target_recognition",
            "name": "Target",
            "handler": "target_handler",
            "progress": 10,
        },
        {
            "key": "diagnosis",
            "name": "Diagnosis",
            "handler": "diagnosis_handler",
            "progress": 20,
        },
    ]
    monkeypatch.setattr(mock_orchestrator, "STAGES", stages)
    monkeypatch.setattr(
        mock_orchestrator,
        "_stage_handler",
        lambda name: {
            "target_handler": target_handler,
            "diagnosis_handler": diagnosis_handler,
        }[name],
    )

    def minimal_finalizer(
        db: Session,
        *,
        task_id: int,
        build_artifacts,
        source_summary,
        precommit_audit=None,
        runtime_guard=None,
    ):
        del build_artifacts

        def build_course(session: Session, task: GenerationTask) -> Course:
            course = Course(
                user_id=task.user_id,
                title="Recovered RAG course",
                domain="AI",
                topic="RAG",
                status="draft",
            )
            session.add(course)
            return course

        return generation_artifact_service.finalize_generation_transaction(
            db,
            task_id=task_id,
            build_artifacts=build_course,
            source_summary={**source_summary, "output_complete": True},
            precommit_audit=precommit_audit,
            runtime_guard=runtime_guard,
        )

    monkeypatch.setattr(
        mock_orchestrator,
        "finalize_generation_transaction",
        minimal_finalizer,
    )
    with SessionLocal() as db:
        completed = mock_orchestrator.run_mock_generation_task(
            db,
            task_id=task_id,
            runtime_guard=recovered_guard,
        )
        assert completed.status == "completed"

    assert calls == {"target": 0, "diagnosis": 1}
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task_id)
            .order_by(AgentLog.id)
        ).all()
        checkpoints = db.scalars(
            select(GenerationTaskCheckpoint)
            .where(GenerationTaskCheckpoint.task_id == task_id)
            .order_by(GenerationTaskCheckpoint.sequence)
        ).all()
        assert task is not None
        assert task.status == "completed"
        assert task.attempt_count == 2
        assert task.recovery_count == 1
        assert [log.agent_key for log in logs] == ["diagnosis"]
        assert [checkpoint.stage_code for checkpoint in checkpoints] == [
            "target_recognition",
            "diagnosis",
        ]
        assert all(checkpoint.compressed_at is not None for checkpoint in checkpoints)


def test_offline_worker_guard_completes_once_with_all_stage_checkpoints(
    runtime_store,
    monkeypatch,
):
    SessionLocal = runtime_store
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("VOICE_PROVIDER", "none")
    get_settings.cache_clear()
    with SessionLocal() as db:
        suffix = uuid4().hex
        user = UserAccount(
            username=f"runtime-e2e-{suffix}",
            password_hash="not-used",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Learn Python web scraping basics",
            domain="software",
            topic="Python web scraping",
            confirmed=True,
        )
        db.add(goal)
        db.commit()
        created = generation_service.create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal.id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
            },
            idempotency_key=str(uuid4()),
        )
        task_id = created["task_id"]

    guard = _claim(
        SessionLocal,
        owner="offline-e2e-worker",
        now=generation_runtime.utc_now(),
        lease_seconds=120,
    )
    assert guard is not None
    with SessionLocal() as db:
        completed = mock_orchestrator.run_mock_generation_task(
            db,
            task_id=task_id,
            runtime_guard=guard,
        )
        assert completed.status == "completed"

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        checkpoints = db.scalars(
            select(GenerationTaskCheckpoint)
            .where(GenerationTaskCheckpoint.task_id == task_id)
            .order_by(GenerationTaskCheckpoint.sequence)
        ).all()
        checkpoint_events = db.scalars(
            select(GenerationTaskEvent)
            .where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "checkpoint_saved",
            )
            .order_by(GenerationTaskEvent.id)
        ).all()
        courses = db.scalars(
            select(Course).where(Course.generation_task_id == task_id)
        ).all()
        assert task is not None
        assert task.status == "completed"
        assert [checkpoint.stage_code for checkpoint in checkpoints] == list(
            generation_runtime.GENERATION_STAGE_CODES
        )
        assert [checkpoint.sequence for checkpoint in checkpoints] == list(
            range(1, len(generation_runtime.GENERATION_STAGE_CODES) + 1)
        )
        assert all(checkpoint.context_payload is None for checkpoint in checkpoints)
        assert all(
            checkpoint.evidence_trace_payload is None for checkpoint in checkpoints
        )
        assert all(checkpoint.compressed_at is not None for checkpoint in checkpoints)
        assert len(checkpoint_events) == len(generation_runtime.GENERATION_STAGE_CODES)
        assert len(courses) == 1
        assert task.result_course_id == courses[0].id
    get_settings.cache_clear()


def test_failed_task_cleans_up_progressive_early_publish_course(
    runtime_store,
    monkeypatch,
):
    """A task that fails after the progressive first-chapter publish must not
    leave learnable artifacts behind (failed tasks stay artifact-free)."""
    SessionLocal = runtime_store
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("VOICE_PROVIDER", "none")
    get_settings.cache_clear()
    with SessionLocal() as db:
        suffix = uuid4().hex
        user = UserAccount(
            username=f"runtime-fail-cleanup-{suffix}",
            password_hash="not-used",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Learn Python web scraping basics",
            domain="software",
            topic="Python web scraping",
            confirmed=True,
        )
        db.add(goal)
        db.commit()
        created = generation_service.create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal.id,
            generation_options={},
            idempotency_key=str(uuid4()),
        )
        task_id = created["task_id"]

    guard = _claim(
        SessionLocal,
        owner="offline-fail-cleanup-worker",
        now=generation_runtime.utc_now(),
        lease_seconds=120,
    )
    assert guard is not None

    def _boom(*args, **kwargs):
        raise ValueError("practice_test_injected_failure")

    monkeypatch.setattr(mock_orchestrator, "_run_practice_test", _boom)
    with SessionLocal() as db:
        failed = mock_orchestrator.run_mock_generation_task(
            db,
            task_id=task_id,
            runtime_guard=guard,
        )
        assert failed.status == "failed"

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.result_course_id is None
        assert db.scalar(select(func.count()).select_from(Course)) == 0
        assert db.scalar(select(func.count()).select_from(UserCourse)) == 0
        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
    get_settings.cache_clear()


def test_checkpoint_gap_is_not_recoverable(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    guard = _claim(
        SessionLocal,
        owner="gap-worker",
        now=started_at,
        lease_seconds=5,
    )
    assert guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code="diagnosis",
            sequence=2,
            context={"diagnosis": {"level": "beginner"}},
            evidence_trace=None,
            now=started_at,
        )
        db.commit()

    assert (
        _claim(
            SessionLocal,
            owner="recovery-worker",
            now=started_at + timedelta(seconds=6),
        )
        is None
    )
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.safe_failure_code == "recovery_checkpoint_missing"


def test_persisted_budget_survives_lease_transfer(runtime_store):
    SessionLocal = runtime_store
    started_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(
            db,
            now=started_at,
            provider_request_limit=2,
        ).id
    first_guard = _claim(
        SessionLocal,
        owner="budget-worker-1",
        now=started_at,
        lease_seconds=5,
    )
    assert first_guard is not None
    with SessionLocal() as db:
        assert (
            generation_runtime.reserve_runtime_budget(
                db,
                guard=first_guard,
                kind="provider_request",
                now=started_at,
            )
            == 1
        )
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=first_guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        db.commit()

    recovered_at = started_at + timedelta(seconds=6)
    second_guard = _claim(
        SessionLocal,
        owner="budget-worker-2",
        now=recovered_at,
    )
    assert second_guard is not None
    with SessionLocal() as db:
        assert (
            generation_runtime.reserve_runtime_budget(
                db,
                guard=second_guard,
                kind="provider_request",
                now=recovered_at,
            )
            == 2
        )
        with pytest.raises(
            generation_runtime.GenerationRuntimeBudgetExceeded,
            match="provider_requests_budget_exceeded",
        ):
            generation_runtime.reserve_runtime_budget(
                db,
                guard=second_guard,
                kind="provider_request",
                now=recovered_at,
            )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        exhausted = db.scalar(
            select(GenerationTaskEvent)
            .where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "budget_exhausted",
            )
            .order_by(GenerationTaskEvent.id.desc())
        )
        assert task is not None
        assert task.provider_request_count == 2
        assert task.attempt_count == 2
        assert task.recovery_count == 1
        assert exhausted is not None
        assert exhausted.reason_code == "provider_requests_budget_exceeded"


def test_terminal_transition_is_irreversible_and_compresses_checkpoint(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(db, now=now).id
    guard = _claim(SessionLocal, owner="terminal-worker", now=now)
    assert guard is not None
    with SessionLocal() as db:
        checkpoint = generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace={"private_trace": "must-be-compressed"},
            now=now,
        )
        content_hash = checkpoint.content_hash
        db.commit()

    with SessionLocal() as db:
        assert generation_runtime.fenced_terminal_transition(
            db,
            guard=guard,
            to_status="cancelled",
            reason_code="cancelled_by_user",
            now=now + timedelta(seconds=1),
        )
    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            generation_runtime.fenced_terminal_transition(
                db,
                guard=guard,
                to_status="failed",
                reason_code="late_provider_response",
                now=now + timedelta(seconds=2),
            )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        checkpoint = db.scalar(
            select(GenerationTaskCheckpoint).where(
                GenerationTaskCheckpoint.task_id == task_id
            )
        )
        terminal_events = db.scalars(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type.in_(
                    ("task_completed", "task_failed", "task_cancelled")
                ),
            )
        ).all()
        assert task is not None
        assert task.status == "cancelled"
        assert task.safe_failure_code == "cancelled_by_user"
        assert task.worker_owner is None
        assert checkpoint is not None
        assert checkpoint.content_hash == content_hash
        assert checkpoint.context_payload is None
        assert checkpoint.evidence_trace_payload is None
        assert checkpoint.compressed_at is not None
        assert [event.event_type for event in terminal_events] == ["task_cancelled"]


def test_late_worker_cannot_finalize_after_lease_transfer(runtime_store):
    SessionLocal = runtime_store
    started_at = generation_runtime.utc_now()
    with SessionLocal() as db:
        task_id = _new_task(db, now=started_at).id
    old_guard = _claim(
        SessionLocal,
        owner="late-worker",
        now=started_at,
        lease_seconds=5,
    )
    assert old_guard is not None
    with SessionLocal() as db:
        generation_runtime.write_stage_checkpoint(
            db,
            guard=old_guard,
            stage_code="target_recognition",
            sequence=1,
            context={"target_recognition": {"topic": "RAG"}},
            evidence_trace=None,
            now=started_at + timedelta(seconds=1),
        )
        db.commit()
    new_guard = _claim(
        SessionLocal,
        owner="replacement-worker",
        now=started_at + timedelta(seconds=6),
        lease_seconds=120,
    )
    assert new_guard is not None

    def build_course(db: Session, task: GenerationTask) -> Course:
        course = Course(
            user_id=task.user_id,
            title="Exactly once RAG course",
            domain="AI",
            topic="RAG",
            status="draft",
        )
        db.add(course)
        return course

    with SessionLocal() as db:
        with pytest.raises(
            generation_runtime.GenerationRuntimeFenceError,
            match="generation_runtime_fenced",
        ):
            generation_artifact_service.finalize_generation_transaction(
                db,
                task_id=task_id,
                build_artifacts=build_course,
                source_summary={
                    "contract_version": "1.0",
                    "content_source": "rule_fallback",
                    "output_complete": True,
                },
                runtime_guard=old_guard,
            )

    with SessionLocal() as db:
        assert db.scalar(select(Course.id)) is None
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.worker_owner == "replacement-worker"

    with SessionLocal() as db:
        course = generation_artifact_service.finalize_generation_transaction(
            db,
            task_id=task_id,
            build_artifacts=build_course,
            source_summary={
                "contract_version": "1.0",
                "content_source": "rule_fallback",
                "output_complete": True,
            },
            runtime_guard=new_guard,
        )
        course_id = course.id

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        courses = db.scalars(
            select(Course).where(Course.generation_task_id == task_id)
        ).all()
        completed_events = db.scalars(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_completed",
            )
        ).all()
        assert task is not None
        assert task.status == "completed"
        assert task.result_course_id == course_id
        assert len(courses) == 1
        assert len(completed_events) == 1


def test_expired_deadline_fails_before_any_worker_claim(runtime_store):
    SessionLocal = runtime_store
    created_at = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task_id = _new_task(
            db,
            now=created_at,
            deadline_seconds=1,
        ).id

    assert (
        _claim(
            SessionLocal,
            owner="too-late-worker",
            now=created_at + timedelta(seconds=2),
        )
        is None
    )
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        event = db.scalar(
            select(GenerationTaskEvent).where(
                GenerationTaskEvent.task_id == task_id,
                GenerationTaskEvent.event_type == "task_failed",
            )
        )
        assert task is not None
        assert task.status == "failed"
        assert task.safe_failure_code == "runtime_budget_exceeded"
        assert event is not None
        assert event.reason_code == "runtime_budget_exceeded"


def test_legacy_running_task_without_lease_fails_closed(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task = _new_task(
            db,
            status="running",
            now=now,
            initialize_runtime=False,
        )
        task_id = task.id
        assert task.runtime_contract_version is None
        assert task.lease_expires_at is None

    assert _claim(SessionLocal, owner="migration-worker", now=now) is None
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.safe_failure_code == "recovery_checkpoint_missing"
        assert task.terminal_at is not None


def test_event_cursor_is_tenant_scoped_and_privacy_safe(runtime_store):
    SessionLocal = runtime_store
    now = datetime(2026, 7, 30, 8, 0, tzinfo=UTC)
    with SessionLocal() as db:
        task = _new_task(db, now=now)
        task_id = task.id
        user_id = task.user_id
        other_task = _new_task(db, now=now)
        other_user_id = other_task.user_id
        generation_runtime.append_generation_event(
            db,
            task_id=task_id,
            event_type="stage_started",
            stage_code="diagnosis",
            reason_code="safe_reason",
            metadata={
                "attempt_count": 1,
                "private_prompt": "EVENT_PRIVATE_CANARY",
                "provider_request_count": -1,
            },
        )
        generation_runtime.append_generation_event(
            db,
            task_id=task_id,
            event_type="checkpoint_saved",
            stage_code="diagnosis",
            metadata={"checkpoint_sequence": 1},
        )
        db.commit()

    with SessionLocal() as db:
        first_page = generation_runtime.list_public_events(
            db,
            user_id=user_id,
            task_id=task_id,
            limit=2,
        )
        assert first_page["has_more"] is True
        assert len(first_page["events"]) == 2
        assert "EVENT_PRIVATE_CANARY" not in str(first_page)
        stage_event = first_page["events"][-1]
        assert stage_event["metadata"] == {"attempt_count": 1}

        second_page = generation_runtime.list_public_events(
            db,
            user_id=user_id,
            task_id=task_id,
            after_event_id=first_page["next_after_event_id"],
            limit=2,
        )
        assert [event["event_type"] for event in second_page["events"]] == [
            "checkpoint_saved"
        ]
        assert second_page["has_more"] is False

        with pytest.raises(LookupError, match="generation_task_not_found"):
            generation_runtime.list_public_events(
                db,
                user_id=other_user_id,
                task_id=task_id,
            )
