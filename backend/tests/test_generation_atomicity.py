import hashlib
from importlib import import_module
from queue import Queue
from threading import Event, Thread

import pytest
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import (
    AgentLog,
    GenerationTask,
    GenerationTaskEvent,
    LearningGoal,
    ReviewReport,
)
from app.models.user import UserAccount
from app.schemas.personalized_rag import RagQualityGateResult


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, class_=Session, future=True)


def _task(db: Session, *, status: str = "created") -> GenerationTask:
    user = UserAccount(
        username=f"atomic-{status}",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="Build a RAG knowledge-base Q&A demo",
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
    db.commit()
    db.refresh(task)
    return task


def test_legal_generation_status_transitions_are_fixed():
    service = import_module("app.services.generation_artifact_service")

    assert service.LEGAL_GENERATION_TRANSITIONS == {
        "created": {"running", "cancelled"},
        "running": {"completed", "failed", "cancelled"},
        "completed": set(),
        "failed": set(),
        "cancelled": set(),
    }


def test_conditional_transition_cannot_overwrite_a_terminal_state():
    service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            assert service.conditional_transition_task(
                db,
                task_id=task.id,
                from_statuses={"created"},
                to_status="cancelled",
            ) is True
            assert service.conditional_transition_task(
                db,
                task_id=task.id,
                from_statuses={"created", "running"},
                to_status="completed",
            ) is False
            db.refresh(task)
            assert task.status == "cancelled"
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalization_persists_course_source_and_completed_in_one_transaction():
    service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")

            def build_course(session: Session, running_task: GenerationTask) -> Course:
                course = Course(
                    user_id=running_task.user_id,
                    title="Atomic RAG course",
                    domain="AI",
                    topic="RAG",
                    status="draft",
                )
                session.add(course)
                return course

            course = service.finalize_generation_transaction(
                db,
                task_id=task.id,
                build_artifacts=build_course,
                source_summary={
                    "contract_version": "1.0",
                    "content_source": "real_llm",
                    "output_complete": True,
                },
            )
            task_id = task.id
            course_id = course.id

        with SessionLocal() as verify_db:
            saved_task = verify_db.get(GenerationTask, task_id)
            saved_course = verify_db.get(Course, course_id)
            assert saved_task is not None and saved_task.status == "completed"
            assert saved_course is not None
            assert saved_task.result_course_id == saved_course.id
            assert saved_task.generation_options["_task_meta"]["content_source"] == "real_llm"
            assert saved_course.generation_task_id == saved_task.id
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalization_rejects_incomplete_output_before_persisting_artifacts():
    service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    built = False
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            task_id = task.id

            def build_course(session: Session, running_task: GenerationTask) -> Course:
                nonlocal built
                built = True
                course = Course(
                    user_id=running_task.user_id,
                    title="Must not persist",
                    domain="AI",
                    topic="RAG",
                    status="draft",
                )
                session.add(course)
                return course

            with pytest.raises(service.GenerationOutputIncomplete):
                service.finalize_generation_transaction(
                    db,
                    task_id=task_id,
                    build_artifacts=build_course,
                    source_summary={
                        "contract_version": "1.0",
                        "content_source": "unknown",
                        "output_complete": False,
                        "partial_output": True,
                        "partial_recovered": False,
                    },
                )

        assert built is False
        with SessionLocal() as verify_db:
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_precompletion_source_summary_uses_completed_stage_outputs():
    source_service = import_module("app.services.generation_source_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            for stage_code in source_service.REQUIRED_LLM_STAGES:
                db.add(
                    AgentLog(
                        task_id=task.id,
                        agent_key=stage_code,
                        agent_name=stage_code,
                        status="fallback",
                        output_data={
                            "_agent_meta": {
                                "contract_version": "1.0",
                                "stage_code": stage_code,
                                "source": "rule_fallback",
                                "fallback_used": True,
                                "fallback_reason": "provider_disabled",
                                "output_complete": True,
                                "partial_output": False,
                                "partial_recovered": False,
                                "contributes_to_result": True,
                                "execution_mode": "live",
                            }
                        },
                    )
                )
            db.commit()

            summary = source_service.generation_source_for_task(
                db,
                task,
                output_complete=True,
            )

            assert summary["output_complete"] is True
            assert summary["content_source"] == "rule_fallback"
            assert summary["fallback_stages"] == list(
                source_service.REQUIRED_LLM_STAGES
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_cancel_winning_finalization_rolls_back_all_course_rows(monkeypatch):
    service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            task_id = task.id

            def build_course(session: Session, running_task: GenerationTask) -> Course:
                course = Course(
                    user_id=running_task.user_id,
                    title="Must roll back",
                    domain="AI",
                    topic="RAG",
                    status="draft",
                )
                session.add(course)
                session.flush()
                return course

            monkeypatch.setattr(
                service,
                "conditional_transition_task",
                lambda *args, **kwargs: False,
            )
            with pytest.raises(service.GenerationCompletionConflict):
                service.finalize_generation_transaction(
                    db,
                    task_id=task_id,
                    build_artifacts=build_course,
                    source_summary={
                        "contract_version": "1.0",
                        "content_source": "real_llm",
                        "output_complete": True,
                    },
                )

        with SessionLocal() as verify_db:
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_course_generation_stage_keeps_artifacts_in_memory_until_finalization(
    monkeypatch,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None
            monkeypatch.setattr(
                orchestrator,
                "_generate_chapter_contents",
                lambda **kwargs: [
                    {
                        "chapter_id": "chapter-1-1",
                        "chapter_title": "RAG basics",
                        "content_type": "full",
                        "generation_events": ["llm_generated_content"],
                    }
                ],
            )

            output = orchestrator._run_course_generation(
                db,
                task,
                goal,
                {
                    "planning": {
                        "course_title": "RAG course",
                        "course_summary": "Build a RAG demo",
                    },
                    "diagnosis": {},
                    "retrieval": {},
                },
            )

            assert db.scalar(select(func.count()).select_from(Course)) == 0
            assert task.result_course_id is None
            assert output["course_blueprint"]["title"] == "RAG course"
            assert "course_id" not in output
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_progressive_early_publish_persists_first_chapter_during_stage(monkeypatch):
    """The progressive publish callback commits Course + UserCourse + first
    chapter slides mid-stage, exposing result_course_id while the task is
    still running (that is what lights up the "首章已生成" notification)."""
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None
            first_chapter = {
                "chapter_id": "chapter-1-1",
                "order": 1,
                "chapter_title": "RAG basics",
                "content_type": "full",
                "generation_events": ["llm_generated_content"],
            }

            def fake_generate_chapter_contents(**kwargs):
                callback = kwargs["on_chapter_completed"]
                callback(dict(first_chapter))
                return [dict(first_chapter)]

            monkeypatch.setattr(
                orchestrator,
                "_generate_chapter_contents",
                fake_generate_chapter_contents,
            )

            output = orchestrator._run_course_generation(
                db,
                task,
                goal,
                {
                    "planning": {
                        "course_title": "RAG course",
                        "course_summary": "Build a RAG demo",
                    },
                    "diagnosis": {},
                    "retrieval": {},
                },
            )

            assert task.result_course_id is not None
            assert db.scalar(select(func.count()).select_from(Course)) == 1
            assert db.scalar(select(func.count()).select_from(UserCourse)) == 1
            slides = db.scalars(
                select(CourseSlide).order_by(CourseSlide.slide_no)
            ).all()
            # cover slide + at least one rule-materialized chapter page
            assert len(slides) >= 2
            assert slides[0].layout_type == "cover"
            assert any(
                "chapter-order:1" in (slide.used_chunk_ids or []) for slide in slides
            )
            assert output["course_blueprint"]["title"] == "RAG course"
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_failed_task_cleans_up_progressive_early_publish_artifacts():
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None

            course = Course(
                user_id=task.user_id,
                generation_task_id=task.id,
                title="early course",
                domain="AI",
                topic="RAG",
                difficulty="入门",
                summary="early",
                status="draft",
            )
            db.add(course)
            db.flush()
            task.result_course_id = course.id
            db.add(
                UserCourse(
                    user_id=task.user_id,
                    course_id=course.id,
                    status="saved",
                )
            )
            db.add(
                CourseSlide(
                    course_id=course.id,
                    slide_no=1,
                    title="课程目标",
                    content_md="cover",
                    content_html="<section></section>",
                    layout_type="cover",
                    used_chunk_ids=[],
                )
            )
            db.commit()

            orchestrator._cleanup_early_published_course(db, task_id=task.id)
            db.commit()

            assert db.scalar(select(func.count()).select_from(Course)) == 0
            assert db.scalar(select(func.count()).select_from(UserCourse)) == 0
            assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
            db.expire(task)
            assert task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_cancelled_task_never_reenters_running_at_a_stage_boundary(monkeypatch):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    called = False
    try:
        with SessionLocal() as db:
            task = _task(db, status="cancelled")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None

            def handler(*args, **kwargs):
                nonlocal called
                called = True
                return {}

            monkeypatch.setattr(orchestrator, "_stage_handler", lambda name: handler)
            with pytest.raises(orchestrator.GenerationCancelled):
                orchestrator._execute_stage(
                    db,
                    task=task,
                    goal=goal,
                    stage={
                        "key": "retrieval",
                        "name": "Retrieval",
                        "handler": "unused",
                        "progress": 40,
                    },
                    context={},
                )
            db.rollback()
            db.refresh(task)
            assert task.status == "cancelled"
            assert called is False
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_stage_execution_persists_canonical_current_stage(monkeypatch):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None
            monkeypatch.setattr(
                orchestrator,
                "_stage_handler",
                lambda name: (lambda *args, **kwargs: {"source": "llm"}),
            )

            orchestrator._execute_stage(
                db,
                task=task,
                goal=goal,
                stage={
                    "key": "course_generation",
                    "name": "Course content Agent",
                    "handler": "unused",
                    "progress": 72,
                },
                context={},
            )

            db.refresh(task)
            assert task.current_stage == "content_generation"
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_cancellation_after_stage_handler_marks_stage_log_cancelled(monkeypatch):
    orchestrator = import_module("app.agents.mock_orchestrator")
    service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None

            def handler(*args, **kwargs):
                assert service.conditional_transition_task(
                    db,
                    task_id=task.id,
                    from_statuses={"running"},
                    to_status="cancelled",
                    values={"error_message": "cancelled_by_user"},
                )
                db.commit()
                return {"ignored": True}

            monkeypatch.setattr(orchestrator, "_stage_handler", lambda name: handler)
            with pytest.raises(orchestrator.GenerationCancelled):
                orchestrator._execute_stage(
                    db,
                    task=task,
                    goal=goal,
                    stage={
                        "key": "retrieval",
                        "name": "Retrieval",
                        "handler": "unused",
                        "progress": 40,
                    },
                    context={},
                )

            log = db.scalar(select(AgentLog).where(AgentLog.task_id == task.id))
            db.refresh(task)
            assert task.status == "cancelled"
            assert task.error_message == "cancelled_by_user"
            assert log is not None
            assert log.status == "cancelled"
            assert log.error_message == "cancelled_by_user"
            assert log.output_data["_agent_meta"]["error_message"] == "cancelled_by_user"
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_cross_session_cancel_is_not_blocked_by_quality_correction_provider_wait(
    monkeypatch,
    tmp_path,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    artifact_service = import_module("app.services.generation_artifact_service")
    budget_service = import_module("app.services.generation_budget")
    database_path = tmp_path / "quality-cancel.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 0.2},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    entered_provider_wait = Event()
    release_provider_wait = Event()
    worker_result: Queue[BaseException | None] = Queue()

    plan = {
        "revision_round": 1,
        "should_retry": True,
        "stop_reason": "",
        "target_agents": ["practice_test"],
        "correction_reason": "assessment coverage",
        "actions": [
            {
                "agent": "practice_test",
                "action": "regenerate_assessment",
                "target_chapters": [1],
                "requirements": ["cover chapter"],
            }
        ],
        "expected_change": {"assessment_coverage_required": True},
    }
    monkeypatch.setattr(
        orchestrator,
        "_build_quality_correction_plan",
        lambda **kwargs: plan,
    )

    def wait_then_start_next_provider(*args, **kwargs):
        entered_provider_wait.set()
        assert release_provider_wait.wait(timeout=5)
        budget = budget_service.get_active_generation_budget()
        assert budget is not None
        budget.before_provider_request()
        raise AssertionError("cancelled task reached a subsequent provider request")

    monkeypatch.setattr(
        orchestrator,
        "_generate_assessment_resources",
        wait_then_start_next_provider,
    )

    try:
        with SessionLocal() as setup_db:
            task = _task(setup_db, status="running")
            task_id = task.id
            goal_id = task.learning_goal_id
            user_id = task.user_id

        def run_correction() -> None:
            with SessionLocal() as worker_db:
                task = worker_db.get(GenerationTask, task_id)
                goal = worker_db.get(LearningGoal, goal_id)
                assert task is not None
                assert goal is not None
                try:
                    with orchestrator._generation_budget_context(
                        worker_db,
                        task_id=task_id,
                    ):
                        orchestrator._run_quality_correction_if_needed(
                            worker_db,
                            task=task,
                            goal=goal,
                            context={
                                "course_generation": {
                                    "chapter_contents": [
                                        {
                                            "chapter_id": "chapter-1",
                                            "chapter_title": "RAG",
                                            "content_type": "full",
                                        }
                                    ]
                                },
                                "practice_test": {
                                    "assessment": {
                                        "assessment_coverage": {
                                            "full_chapters": 1,
                                            "covered_chapters": 0,
                                            "summary_chapters": 0,
                                        }
                                    }
                                },
                            },
                            initial_audit={
                                "audit_status": "failed",
                                "risk_level": "high",
                                "issues": [
                                    {
                                        "issue_type": "assessment_coverage_incomplete",
                                        "severity": "high",
                                        "requires_regeneration": True,
                                    }
                                ],
                            },
                            initial_review_status="rejected",
                            course=Course(
                                user_id=user_id,
                                title="RAG",
                                domain="AI",
                                topic="RAG",
                                status="draft",
                            ),
                            persist_artifacts=False,
                        )
                except BaseException as exc:  # captured for the parent thread
                    worker_db.rollback()
                    worker_result.put(exc)
                else:
                    worker_result.put(None)

        thread = Thread(target=run_correction, daemon=True)
        thread.start()
        assert entered_provider_wait.wait(timeout=5)

        cancel_error: BaseException | None = None
        try:
            with SessionLocal() as cancel_db:
                assert artifact_service.conditional_transition_task(
                    cancel_db,
                    task_id=task_id,
                    from_statuses={"created", "running"},
                    to_status="cancelled",
                    values={"error_message": "cancelled_by_user"},
                )
                cancel_db.commit()
        except BaseException as exc:  # asserted after the worker is released
            cancel_error = exc
        finally:
            release_provider_wait.set()

        thread.join(timeout=5)
        assert not thread.is_alive()
        assert cancel_error is None
        error = worker_result.get_nowait()
        assert isinstance(error, orchestrator.GenerationCancelled)

        with SessionLocal() as verify_db:
            cancelled = verify_db.get(GenerationTask, task_id)
            assert cancelled is not None
            assert cancelled.status == "cancelled"
            correction_log = verify_db.scalar(
                select(AgentLog).where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "quality_correction",
                )
            )
            assert correction_log is None
    finally:
        release_provider_wait.set()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalization_failure_uses_terminal_failed_stage_without_overwriting_decision(
    monkeypatch,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    artifact_service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            task_id = task.id
            monkeypatch.setattr(
                orchestrator,
                "STAGES",
                [
                    {
                        "key": "decision",
                        "name": "Decision Agent",
                        "progress": 100,
                        "handler": "unused",
                    }
                ],
            )
            monkeypatch.setattr(
                orchestrator,
                "_stage_handler",
                lambda name: (lambda *args, **kwargs: {"source": "llm"}),
            )

            def reject_finalization(*args, **kwargs):
                raise artifact_service.GenerationOutputIncomplete(
                    "partial_output_incomplete"
                )

            monkeypatch.setattr(
                orchestrator,
                "finalize_generation_transaction",
                reject_finalization,
            )

            failed = orchestrator.run_mock_generation_task(db, task_id=task_id)
            logs = db.scalars(
                select(AgentLog)
                .where(AgentLog.task_id == task_id)
                .order_by(AgentLog.id)
            ).all()

            assert failed.status == "failed"
            assert failed.current_stage == "failed"
            assert [log.agent_key for log in logs] == ["decision", "failed"]
            assert logs[0].status == "success"
            assert logs[1].status == "failed"
            assert logs[1].output_data["_agent_meta"]["stage_code"] == "failed"
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalization_failure_preserves_known_safe_invariant_code(monkeypatch):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            task_id = task.id
            monkeypatch.setattr(
                orchestrator,
                "STAGES",
                [
                    {
                        "key": "decision",
                        "name": "Decision Agent",
                        "progress": 100,
                        "handler": "unused",
                    }
                ],
            )
            monkeypatch.setattr(
                orchestrator,
                "_stage_handler",
                lambda name: (lambda *args, **kwargs: {"source": "llm"}),
            )

            def reject_finalization(*args, **kwargs):
                raise ValueError("phase4_rag_quality_rejected")

            monkeypatch.setattr(
                orchestrator,
                "finalize_generation_transaction",
                reject_finalization,
            )

            failed = orchestrator.run_mock_generation_task(db, task_id=task_id)
            logs = db.scalars(
                select(AgentLog)
                .where(AgentLog.task_id == task_id)
                .order_by(AgentLog.id)
            ).all()

            assert failed.status == "failed"
            assert failed.error_message == "phase4_rag_quality_rejected"
            assert failed.current_stage == "failed"
            assert [log.agent_key for log in logs] == ["decision", "failed"]
            assert logs[1].error_message == "phase4_rag_quality_rejected"
            assert (
                logs[1].output_data["_agent_meta"]["error_message"]
                == "phase4_rag_quality_rejected"
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalization_failure_records_privacy_safe_observability(monkeypatch):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            task_id = task.id
            monkeypatch.setattr(
                orchestrator,
                "STAGES",
                [
                    {
                        "key": "decision",
                        "name": "Decision Agent",
                        "progress": 100,
                        "handler": "unused",
                    }
                ],
            )
            monkeypatch.setattr(
                orchestrator,
                "_stage_handler",
                lambda name: (lambda *args, **kwargs: {"source": "llm"}),
            )
            message = "sidecar hash mismatch with private detail"

            def reject_finalization(*args, **kwargs):
                raise RuntimeError(message)

            monkeypatch.setattr(
                orchestrator,
                "finalize_generation_transaction",
                reject_finalization,
            )

            failed = orchestrator.run_mock_generation_task(db, task_id=task_id)
            failed_log = db.scalar(
                select(AgentLog)
                .where(AgentLog.task_id == task_id, AgentLog.agent_key == "failed")
                .order_by(AgentLog.id.desc())
            )

            assert failed.status == "failed"
            assert failed.error_message == "generation_failed"
            assert failed_log is not None
            meta = failed_log.output_data["_agent_meta"]
            observability = meta["validation_observability"]
            assert {
                key: observability[key]
                for key in (
                    "contract_version",
                    "status",
                    "last_observed_step",
                    "safe_error_code",
                    "exception_type",
                    "exception_message_sha256",
                    "exception_message_bytes",
                    "last_successful_stage_key",
                    "post_stage_boundary",
                )
            } == {
                "contract_version": (
                    orchestrator.FINALIZER_OBSERVABILITY_CONTRACT_VERSION
                ),
                "status": "failed",
                "last_observed_step": "final_transaction_start",
                "safe_error_code": "generation_failed",
                "exception_type": "RuntimeError",
                "exception_message_sha256": hashlib.sha256(
                    message.encode("utf-8")
                ).hexdigest(),
                "exception_message_bytes": len(message.encode("utf-8")),
                "last_successful_stage_key": "decision",
                "post_stage_boundary": True,
            }
            assert observability["transaction_started"] is True
            assert observability["transaction_committed"] is False
            assert observability["transaction_rolled_back"] is True
            assert observability["decision_terminal_observation"] == {
                "output_present": True,
                "fallback_used": False,
                "source_class": "llm",
                "terminal_status": "completed",
            }
            assert message not in str(failed_log.output_data)
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_finalizer_observability_records_pydantic_field_paths_without_inputs():
    orchestrator = import_module("app.agents.mock_orchestrator")

    class DemoContract(BaseModel):
        title: str = Field(min_length=2)

    try:
        DemoContract.model_validate({"title": ""})
    except ValidationError as exc:
        state = orchestrator._new_finalizer_observability_state()
        state["last_observed_step"] = "phase4_package_build"
        state["validation_error"] = (
            orchestrator._safe_pydantic_validation_observability(
                exc,
                contract_version="demo.validation.v1",
            )
        )
        observability = orchestrator._finalizer_failure_observability(
            exc,
            safe_error="generation_failed",
            state=state,
            current_stage={"key": "decision"},
        )
    else:
        pytest.fail("DemoContract should reject a blank title")

    assert observability["validation_error"] == {
        "contract_version": "demo.validation.v1",
        "validation_status": "failed",
        "error_count": 1,
        "error_types": {"string_too_short": 1},
        "field_paths": ["title"],
    }
    serialized = str(observability)
    assert "String should have at least" not in serialized
    assert "input" not in serialized
    assert "title': ''" not in serialized


def test_finalizer_quality_rejection_observability_keeps_only_safe_contract_codes():
    orchestrator = import_module("app.agents.mock_orchestrator")
    private_provider_text = "FULL_LIVE_QUALITY_PROVIDER_ONLY_PAYLOAD"
    quality = RagQualityGateResult(
        status="rejected",
        can_start=False,
        error_codes=["missing_assessment_dimension"],
        missing_tags=["retrieval"],
        missing_dimensions=["effect_evaluation"],
        message=f"quality rejected: {private_provider_text}",
    )
    state = orchestrator._new_finalizer_observability_state()
    orchestrator._record_context_quality_gate_observability(
        {orchestrator.FINALIZER_OBSERVABILITY_CONTEXT_KEY: state},
        quality,
    )
    observability = orchestrator._finalizer_failure_observability(
        ValueError("phase4_rag_quality_rejected"),
        safe_error="phase4_rag_quality_rejected",
        state=state,
        current_stage={"key": "decision"},
    )

    assert observability["quality_gate_observability"] == {
        "contract_version": "phase4.rag.quality.observability.v1",
        "quality_gate_version": "phase4.rag.quality.v1",
        "status": "rejected",
        "can_start": False,
        "error_codes": ["missing_assessment_dimension"],
        "warning_codes": [],
        "missing_tags": ["retrieval"],
        "missing_dimensions": ["effect_evaluation"],
    }
    assert private_provider_text not in str(observability)


def test_formal_package_reference_shape_failure_rolls_back_and_is_safe(
    monkeypatch,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            task.generation_options = {
                "generation_mode": "full",
                "course_variant": "formal",
                "is_preview": False,
                "_task_meta": {
                    "contract_version": "1.0",
                    "current_stage": "target_recognition",
                    "execution_mode": "live",
                    "profile_source": "unknown",
                    "metrics_status": "not_measured",
                },
            }
            db.commit()
            original_selector = orchestrator._assessment_dimension_artifact

            def select_synthetic_short_answer(response, *, dimension):
                artifact = original_selector(response, dimension=dimension)
                if dimension == "effect_evaluation":
                    artifact["item"]["reference_answer"] = "x"
                    artifact["reference_answer"]["answer"] = "y"
                return artifact

            monkeypatch.setattr(
                orchestrator,
                "_assessment_dimension_artifact",
                select_synthetic_short_answer,
            )

            failed = orchestrator.run_mock_generation_task(db, task_id=task.id)
            failed_log = db.scalar(
                select(AgentLog)
                .where(AgentLog.task_id == task.id, AgentLog.agent_key == "failed")
                .order_by(AgentLog.id.desc())
            )

            assert failed.status == "failed"
            assert failed.current_stage == "failed"
            assert failed_log is not None
            observability = failed_log.output_data["_agent_meta"][
                "validation_observability"
            ]
            assert observability["package_build_started"] is True
            assert observability["package_build_completed"] is False
            assert observability["package_build_failed"] is True
            assert observability["finalizer_started"] is True
            assert observability["transaction_started"] is True
            assert observability["transaction_committed"] is False
            assert observability["transaction_rolled_back"] is True
            assert observability["rollback_completed"] is True
            assert observability["artifact_write_started"] is True
            assert observability["artifact_write_count"] == 1
            assert observability["first_failed_finalizer_step"] == "phase4_package_build"
            assert (
                observability["last_successful_finalizer_step"]
                == "phase4_resource_sources_resolve"
            )
            reference_observation = observability["package_reference_observations"][-1]
            assert reference_observation["direct_source_value_type"] == "string"
            assert reference_observation["companion_source_value_type"] == "string"
            assert reference_observation["validation_field_path"] == "reference_answer"

            for model in (
                Course,
                CourseSlide,
                PracticeGuide,
                CourseTestItem,
                LearningPath,
                ReviewReport,
                UserCourse,
            ):
                assert db.scalar(select(func.count()).select_from(model)) == 0
            assert db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task.id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("generation_evidence_trace_missing", "generation_evidence_trace_missing"),
        ("phase4_rag_package_hash_mismatch", "phase4_rag_package_hash_mismatch"),
        ("formal_rag_chapter_count_invalid", "formal_rag_chapter_count_invalid"),
        (
            "assessment_dimension_item_type_mismatch",
            "assessment_dimension_item_type_mismatch",
        ),
        ("provider_requests_budget_exceeded", "provider_requests_budget_exceeded"),
        (
            "generation_final_transaction_requires_a_clean_session",
            "generation_final_transaction_requires_a_clean_session",
        ),
        (
            "competition_review_provider_fallback",
            "competition_review_provider_fallback",
        ),
        (
            "competition_review_not_approved",
            "competition_review_not_approved",
        ),
        (
            "competition_materialization_package_invalid",
            "competition_materialization_package_invalid",
        ),
        (
            "competition_multi_agent_schema_invalid",
            "competition_multi_agent_schema_invalid",
        ),
        ("sidecar hash mismatch", "generation_failed"),
        ("Course 42 does not exist", "generation_failed"),
    ],
)
def test_safe_generation_failure_only_exposes_fixed_error_codes(message, expected):
    orchestrator = import_module("app.agents.mock_orchestrator")

    assert orchestrator._safe_generation_failure(ValueError(message)) == expected


def test_competition_assessment_provider_fallback_keeps_safe_task_and_event_code(
    monkeypatch,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    runtime = import_module("app.services.generation_runtime")
    engine, SessionLocal = _session_factory()
    private_provider_detail = "PRIVATE_ASSESSMENT_PROVIDER_RESPONSE"
    safe_code = "competition_assessment_provider_fallback"
    try:
        with SessionLocal() as db:
            task = _task(db, status="created")
            task_id = task.id
            guard = runtime.claim_generation_task(
                db,
                task_id=task_id,
                worker_owner="atomic-assessment-fallback-worker",
                lease_seconds=60,
            )
            assert guard is not None
            monkeypatch.setattr(
                orchestrator,
                "STAGES",
                [
                    {
                        "key": "practice_test",
                        "name": "Assessment Agent",
                        "progress": 72,
                        "handler": "unused",
                    }
                ],
            )

            def fail_assessment(*args, **kwargs):
                try:
                    raise RuntimeError(private_provider_detail)
                except RuntimeError as provider_error:
                    raise ValueError(safe_code) from provider_error

            monkeypatch.setattr(
                orchestrator,
                "_stage_handler",
                lambda name: fail_assessment,
            )

            failed = orchestrator.run_mock_generation_task(
                db,
                task_id=task_id,
                runtime_guard=guard,
            )
            failed_log = db.scalar(
                select(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "practice_test",
                )
                .order_by(AgentLog.id.desc())
            )
            failed_event = db.scalar(
                select(GenerationTaskEvent)
                .where(
                    GenerationTaskEvent.task_id == task_id,
                    GenerationTaskEvent.event_type == "task_failed",
                )
                .order_by(GenerationTaskEvent.id.desc())
            )

            assert failed.status == "failed"
            assert failed.error_message == safe_code
            assert failed.safe_failure_code == safe_code
            assert failed_log is not None
            assert failed_log.error_message == safe_code
            assert failed_event is not None
            assert failed_event.reason_code == safe_code
            persisted_failure = str(
                {
                    "task_error": failed.error_message,
                    "task_safe_code": failed.safe_failure_code,
                    "log_error": failed_log.error_message,
                    "log_output": failed_log.output_data,
                    "event_reason": failed_event.reason_code,
                    "event_metadata": failed_event.public_metadata,
                }
            )
            assert private_provider_detail not in persisted_failure
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_phase4_final_transition_failure_rolls_back_resources_and_business_links(
    monkeypatch,
):
    orchestrator = import_module("app.agents.mock_orchestrator")
    artifact_service = import_module("app.services.generation_artifact_service")
    source_service = import_module("app.services.generation_source_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            task = _task(db, status="running")
            task.generation_options = {
                "generation_mode": "full",
                "course_variant": "formal",
                "is_preview": False,
                "_task_meta": {
                    "contract_version": "1.0",
                    "current_stage": "target_recognition",
                    "execution_mode": "live",
                    "profile_source": "unknown",
                    "metrics_status": "not_measured",
                },
            }
            db.commit()
            goal = db.get(LearningGoal, task.learning_goal_id)
            assert goal is not None
            context: dict[str, object] = {}
            evidence_trace = None
            for stage in orchestrator.STAGES:
                evidence_trace = orchestrator._execute_stage(
                    db,
                    task=task,
                    goal=goal,
                    stage=stage,
                    context=context,
                    evidence_trace=evidence_trace,
                )
            assert evidence_trace is not None
            evidence_trace = evidence_trace.seal_final_artifact_outputs(
                orchestrator._final_artifact_sha256_by_generation_unit(context)
            )

            source_summary = source_service.generation_source_for_task(
                db,
                task,
                output_complete=True,
            )
            source_summary["current_stage"] = "completed"
            source_summary["resource_contract_version"] = "phase4.rag.v1"
            source_summary["quality_gate_version"] = "phase4.rag.quality.v1"
            original_transition = artifact_service.conditional_transition_task

            def fail_after_completed_transition(*args, **kwargs):
                transitioned = original_transition(*args, **kwargs)
                assert transitioned is True
                assert kwargs["to_status"] == "completed"
                raise RuntimeError("phase4 completion transition failed")

            monkeypatch.setattr(
                artifact_service,
                "conditional_transition_task",
                fail_after_completed_transition,
            )
            task_id = task.id
            with pytest.raises(
                RuntimeError,
                match="phase4 completion transition failed",
            ):
                artifact_service.finalize_generation_transaction(
                    db,
                    task_id=task_id,
                    build_artifacts=lambda session, running_task: (
                        orchestrator._persist_generation_artifacts(
                            session,
                            task=running_task,
                            goal=goal,
                            context=context,
                            generation_source=source_summary,
                            evidence_trace=evidence_trace,
                        )
                    ),
                    source_summary=source_summary,
                )

        with SessionLocal() as verify_db:
            for model in (
                Course,
                CourseSlide,
                PracticeGuide,
                CourseTestItem,
                LearningPath,
                ReviewReport,
                UserCourse,
            ):
                assert verify_db.scalar(select(func.count()).select_from(model)) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None
            assert saved_task.status == "running"
            assert saved_task.result_course_id is None
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            assert "_evidence_sidecar_policy" not in saved_task.generation_options
            assert "_evidence_sidecar_meta" not in saved_task.generation_options
            assert "resource_contract_version" not in saved_task.generation_options[
                "_task_meta"
            ]
            assert "quality_gate_version" not in saved_task.generation_options[
                "_task_meta"
            ]
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
