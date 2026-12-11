from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register Stage 8 tables
from app.core.exceptions import AppException
from app.db.base import Base
from app.models.course import Course, CourseTestItem, UserCourse
from app.models.learning_memory import MemoryFact, MemoryFactEvidence
from app.models.mastery import KnowledgePoint, QuestionKnowledgePointMapping
from app.models.review import (
    ReviewCard,
    ReviewLog,
    ReviewProjectionRun,
    ReviewScheduleSnapshot,
    ReviewSession,
)
from app.models.task7 import LearningEvent
from app.models.mastery import LearningEventTruth, MasteryProjectionRun
from app.models.user import UserAccount
from app.services.learning_memory_service import record_memory_consent
from app.services.review_scheduler_service import (
    create_or_resume_review_session,
    _card_source_status,
    get_review_logs,
    get_review_queue,
    get_review_summary_readonly,
    record_review_observation,
    replay_review_projection,
    reveal_review_hint,
    submit_review_attempt,
)


BASE_TIME = datetime(2026, 8, 3, 8, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    with SessionLocal() as session:
        yield session
    Base.metadata.drop_all(bind=engine)


def test_fsrs_rating_mapping_retry_hint_and_idempotent_receipt(db: Session):
    user, course, card_id = _review_fixture(db, suffix="rating")

    session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-rating-0001",
        now=BASE_TIME,
    )
    first = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="wrong",
        give_up=False,
        easy=False,
        idempotency_key="attempt-rating-first-0001",
        now=BASE_TIME,
    )
    assert first["retry_available"] is True
    duplicate = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="anything-is-ignored-on-replay",
        give_up=False,
        easy=False,
        idempotency_key="attempt-rating-first-0001",
        now=BASE_TIME + timedelta(minutes=1),
    )
    assert duplicate == first
    completed = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="正确",
        give_up=False,
        easy=False,
        idempotency_key="attempt-rating-second-0001",
        now=BASE_TIME + timedelta(minutes=2),
    )
    assert completed["rating"] == "Hard"
    assert isinstance(completed["next_due_at"], str)

    logs = get_review_logs(db, user_id=user.id, card_id=card_id)
    assert logs["logs"][0]["rating"] == "Hard"
    # The raw submitted values never reach append-only review logs.
    serialized = json.dumps(logs, default=str, ensure_ascii=False)
    assert "wrong" not in serialized
    assert "正确" not in serialized
    assert db.scalar(select(func.count()).select_from(ReviewLog)) == 1

    # A fresh due card covers the other terminal mapping branches.
    for suffix, action, expected in (
        ("again", "give_up", "Again"),
        ("hint", "hint", "Hard"),
        ("good", "good", "Good"),
        ("easy", "easy", "Easy"),
    ):
        branch_user, _branch_course, branch_card = _review_fixture(db, suffix=suffix)
        branch_session = create_or_resume_review_session(
            db,
            user_id=branch_user.id,
            card_id=branch_card,
            idempotency_key=f"session-{suffix}-0001",
            now=BASE_TIME,
        )
        if action == "hint":
            hint = reveal_review_hint(
                db,
                user_id=branch_user.id,
                session_id=branch_session["session_id"],
                now=BASE_TIME,
            )
            assert hint["hint_used"] is True
        result = submit_review_attempt(
            db,
            user_id=branch_user.id,
            session_id=branch_session["session_id"],
            answer=None if action == "give_up" else "正确",
            give_up=action == "give_up",
            easy=action == "easy",
            idempotency_key=f"attempt-{suffix}-0001",
            now=BASE_TIME + timedelta(minutes=1),
        )
        assert result["rating"] == expected


def test_replay_is_ordered_by_stable_key_and_observations_never_reschedule(db: Session):
    user, course, card_id = _review_fixture(db, suffix="ordered")
    observation = record_review_observation(
        db,
        user_id=user.id,
        card_id=card_id,
        stable_event_key="observation-early-0001",
        reason_code="early_review_view",
        occurred_at=BASE_TIME - timedelta(hours=1),
    )
    before = replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )
    assert before[0].last_review_log_id is None
    assert observation.qualification_status == "observation_only"

    session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-ordered-0001",
        now=BASE_TIME,
    )
    submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="正确",
        give_up=False,
        easy=False,
        idempotency_key="attempt-ordered-0001",
        now=BASE_TIME,
    )
    first = replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME + timedelta(hours=1),
    )[0]
    repeated = replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME + timedelta(hours=1),
    )[0]
    assert repeated.id == first.id
    assert first.last_review_log_id is not None
    assert first.retrievability is not None


def test_early_review_is_retained_as_observation_without_changing_fsrs_schedule(db: Session):
    user, course, card_id = _review_fixture(db, suffix="early")
    first_session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-early-due-0001",
        now=BASE_TIME,
    )
    first = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=first_session["session_id"],
        answer="正确",
        give_up=False,
        easy=False,
        idempotency_key="attempt-early-due-0001",
        now=BASE_TIME,
    )
    assert first["qualification_status"] == "eligible"
    scheduled_due = BASE_TIME + timedelta(minutes=10)

    early_time = BASE_TIME + timedelta(minutes=5)
    early_session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-early-observation-0001",
        now=early_time,
    )
    early = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=early_session["session_id"],
        answer="正确",
        give_up=False,
        easy=True,
        idempotency_key="attempt-early-observation-0001",
        now=early_time,
    )
    assert early["qualification_status"] == "observation_only"
    assert early["next_due_at"] is None
    logs = get_review_logs(db, user_id=user.id, card_id=card_id)["logs"]
    assert [log["qualification_status"] for log in logs] == [
        "eligible",
        "observation_only",
    ]
    snapshot = replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=early_time,
    )[0]
    assert snapshot.next_due_at.replace(tzinfo=timezone.utc) == scheduled_due
    assert snapshot.last_review_log_id == logs[0]["log_id"]


def test_source_drift_blocks_card_and_formal_never_falls_back_to_demo(db: Session):
    user, course, card_id = _review_fixture(db, suffix="drift")
    demo = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )
    assert demo["summary"]["due"] == 1
    formal = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="formal",
        as_of=BASE_TIME,
    )
    assert formal["summary"] == {
        "overdue": 0,
        "due": 0,
        "upcoming": 0,
        "blocked": 0,
    }
    session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-drift-0001",
        now=BASE_TIME,
    )

    mapping = db.scalar(
        select(QuestionKnowledgePointMapping).where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == "demo",
        )
    )
    assert mapping is not None
    mapping.review_status = "rejected"
    db.flush()
    drifted = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME + timedelta(minutes=1),
    )
    assert drifted["items"][0]["card_id"] == card_id
    assert drifted["items"][0]["state"] == "blocked"
    assert drifted["items"][0]["source_reason_code"] == "mapping_review_required"
    with pytest.raises(AppException, match="no longer eligible"):
        submit_review_attempt(
            db,
            user_id=user.id,
            session_id=session["session_id"],
            answer="正确",
            give_up=False,
            easy=False,
            idempotency_key="attempt-drift-0001",
            now=BASE_TIME + timedelta(minutes=1),
        )
    logs = get_review_logs(db, user_id=user.id, card_id=card_id)["logs"]
    assert len(logs) == 1
    assert logs[0]["qualification_status"] == "observation_only"
    assert logs[0]["rating"] is None
    # An abandoned session can be retried by a network client but must not
    # append a second audit row or change the prior derived schedule.
    with pytest.raises(AppException):
        submit_review_attempt(
            db,
            user_id=user.id,
            session_id=session["session_id"],
            answer="正确",
            give_up=False,
            easy=False,
            idempotency_key="attempt-drift-0001",
            now=BASE_TIME + timedelta(minutes=1),
        )
    assert len(get_review_logs(db, user_id=user.id, card_id=card_id)["logs"]) == 1


def test_readonly_summary_never_materializes_or_replays_from_report_paths(db: Session):
    user, course, _card_id = _review_fixture(db, suffix="readonly")
    run_count = db.scalar(select(func.count()).select_from(ReviewProjectionRun))
    summary = get_review_summary_readonly(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )
    assert summary["catalog_status"] == "materialized"
    assert summary["summary"]["due"] == 1
    assert db.scalar(select(func.count()).select_from(ReviewProjectionRun)) == run_count


def test_readonly_summary_rechecks_current_source_without_writes(db: Session):
    user, course, _card_id = _review_fixture(db, suffix="readonly-drift")
    run_count = db.scalar(select(func.count()).select_from(ReviewProjectionRun))
    mapping = db.scalar(
        select(QuestionKnowledgePointMapping).where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == "demo",
        )
    )
    assert mapping is not None
    mapping.review_status = "rejected"
    db.flush()

    summary = get_review_summary_readonly(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )

    assert summary["catalog_status"] == "materialized"
    assert summary["summary"] == {
        "overdue": 0,
        "due": 0,
        "upcoming": 0,
        "blocked": 1,
    }
    assert summary["candidates"] == []
    assert db.scalar(select(func.count()).select_from(ReviewProjectionRun)) == run_count


def test_readonly_summary_ignores_cards_after_membership_is_lost_without_writes(db: Session):
    user, course, _card_id = _review_fixture(db, suffix="readonly-membership")
    run_count = db.scalar(select(func.count()).select_from(ReviewProjectionRun))
    membership = db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user.id,
            UserCourse.course_id == course.id,
        )
    )
    assert membership is not None
    db.delete(membership)
    db.flush()

    summary = get_review_summary_readonly(
        db,
        user_id=user.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )

    assert summary["catalog_status"] == "not_materialized"
    assert summary["summary"] == {
        "overdue": 0,
        "due": 0,
        "upcoming": 0,
        "blocked": 0,
    }
    assert summary["candidates"] == []
    assert db.scalar(select(func.count()).select_from(ReviewProjectionRun)) == run_count


def test_activation_anchor_is_replay_stable_and_hides_future_card_from_history(db: Session):
    future_anchor = BASE_TIME + timedelta(days=2)
    user, course, card_id = _review_fixture(
        db,
        suffix="activation-anchor",
        anchor_at=future_anchor,
    )
    card = db.get(ReviewCard, card_id)
    assert card is not None
    assert card.created_at.replace(tzinfo=timezone.utc) == future_anchor
    baseline = replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=future_anchor,
    )[0]
    baseline_due = baseline.next_due_at
    baseline_hash = baseline.input_sha256

    # Commit the lazily materialised card, then read it through independent
    # sessions.  This reproduces a future queue request followed by a historic
    # fixed-as_of report/replay and proves neither path uses server row time.
    db.commit()
    bind = db.get_bind()
    with Session(bind=bind, future=True) as historic_db:
        historic_queue = get_review_queue(
            historic_db,
            user_id=user.id,
            course_id=course.id,
            data_scope="demo",
            as_of=BASE_TIME,
        )
        assert historic_queue["items"] == []
        assert historic_queue["summary"] == {
            "overdue": 0,
            "due": 0,
            "upcoming": 0,
            "blocked": 0,
        }
        assert replay_review_projection(
            historic_db,
            user_id=user.id,
            course_id=course.id,
            data_scope="demo",
            as_of=BASE_TIME,
        ) == []
    with Session(bind=bind, future=True) as replay_db:
        replayed = replay_review_projection(
            replay_db,
            user_id=user.id,
            course_id=course.id,
            data_scope="demo",
            as_of=future_anchor,
        )
        assert len(replayed) == 1
        assert replayed[0].input_sha256 == baseline_hash
        assert replayed[0].next_due_at.replace(tzinfo=timezone.utc) == baseline_due.replace(
            tzinfo=timezone.utc
        )


def test_retired_point_and_hint_drift_fail_closed_and_change_source_hash(db: Session):
    user, course, card_id = _review_fixture(db, suffix="source-contract")
    card = db.get(ReviewCard, card_id)
    assert card is not None
    original_hash = card.source_contract_sha256
    point = db.scalar(
        select(KnowledgePoint).where(KnowledgePoint.id == card.knowledge_point_id)
    )
    assert point is not None

    point.status = "retired"
    db.flush()
    eligible, reason, retired_hash, _item, _point = _card_source_status(db, card=card)
    assert eligible is False
    assert reason == "knowledge_point_retired"
    assert retired_hash != original_hash
    retired_queue = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )
    assert retired_queue["items"][0]["state"] == "blocked"
    assert retired_queue["items"][0]["source_reason_code"] == "knowledge_point_retired"

    # Restoring the point does not make a changed user-visible hint silently
    # eligible: only an irreversible explanation digest enters the contract.
    point.status = "active"
    item = db.get(CourseTestItem, card.source_course_test_item_id)
    assert item is not None
    item.explanation = "changed safe explanation"
    db.flush()
    eligible, reason, explanation_hash, _item, _point = _card_source_status(db, card=card)
    assert eligible is False
    assert reason == "source_contract_drift"
    assert explanation_hash != original_hash
    explanation_queue = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        as_of=BASE_TIME,
    )
    assert explanation_queue["items"][0]["state"] == "blocked"
    assert explanation_queue["items"][0]["source_reason_code"] == "source_contract_drift"


def test_completed_review_bridges_to_l1_then_consent_gated_l2_without_mastery_write(
    db: Session,
):
    user, course, card_id = _review_fixture(db, suffix="memory-bridge")
    point = db.scalar(
        select(KnowledgePoint).where(KnowledgePoint.knowledge_key == "review_memory-bridge")
    )
    assert point is not None
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="review-memory-scene-consent-0001",
        occurred_at=BASE_TIME - timedelta(minutes=1),
    )
    mastery_runs_before = db.scalar(select(func.count()).select_from(MasteryProjectionRun))
    session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-memory-bridge-0001",
        now=BASE_TIME,
    )
    result = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="正确",
        give_up=False,
        easy=False,
        idempotency_key="attempt-memory-bridge-0001",
        now=BASE_TIME,
    )
    assert result["rating"] == "Good"
    log = db.scalar(select(ReviewLog).where(ReviewLog.review_card_id == card_id))
    assert log is not None
    truth = db.scalar(
        select(LearningEventTruth)
        .where(
            LearningEventTruth.user_id == user.id,
            LearningEventTruth.course_id == course.id,
            LearningEventTruth.event_kind == "practice",
        )
        .order_by(LearningEventTruth.id.desc())
    )
    assert truth is not None
    event = db.get(LearningEvent, truth.learning_event_id)
    assert event is not None
    assert event.source_entity_type == "review_log"
    assert event.source_entity_id == str(log.id)
    serialized = json.dumps({"event": event.event_payload, "evidence": event.evidence_payload})
    assert "什么是" not in serialized
    assert "正确" not in serialized

    fact = db.scalar(
        select(MemoryFact).where(
            MemoryFact.user_id == user.id,
            MemoryFact.fact_key == f"review_outcome:{point.knowledge_key}",
        )
    )
    assert fact is not None
    assert fact.layer == "L2"
    assert fact.value_code == "good"
    evidence = db.scalars(
        select(MemoryFactEvidence)
        .where(MemoryFactEvidence.memory_fact_id == fact.id)
        .order_by(MemoryFactEvidence.id)
    ).all()
    assert {(row.source_kind, row.evidence_role) for row in evidence} == {
        ("learning_event", "l1_event"),
        ("learning_event_truth", "l1_truth"),
    }
    assert db.scalar(select(func.count()).select_from(MasteryProjectionRun)) == mastery_runs_before


def test_py_fsrs_631_golden_vector_is_utc_and_fuzz_free(db: Session):
    user, course, card_id = _review_fixture(db, suffix="golden")
    session = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-golden-0001",
        now=BASE_TIME,
    )
    result = submit_review_attempt(
        db,
        user_id=user.id,
        session_id=session["session_id"],
        answer="正确",
        give_up=False,
        easy=False,
        idempotency_key="attempt-golden-0001",
        now=BASE_TIME,
    )
    assert result["rating"] == "Good"
    snapshot = db.scalar(
        select(ReviewScheduleSnapshot)
        .where(ReviewScheduleSnapshot.review_card_id == card_id)
        .order_by(ReviewScheduleSnapshot.id.desc())
    )
    assert snapshot is not None
    # py-fsrs 6.3.1 official default vector, explicit UTC and no fuzzing:
    # first Good enters the second learning step after 10 minutes.
    assert snapshot.fsrs_state == "Learning"
    assert snapshot.stability == pytest.approx(2.3065)
    # SQLite does not round-trip tzinfo even for DateTime(timezone=True); the
    # service normalises every database timestamp back to UTC before use.
    assert snapshot.next_due_at.replace(tzinfo=timezone.utc) == BASE_TIME + timedelta(
        minutes=10
    )


def test_orm_append_only_guard_applies_outside_sqlite_migration_triggers(db: Session):
    from app.services.review_scheduler_service import ensure_default_review_parameter_set

    parameter_set = ensure_default_review_parameter_set(db)
    parameter_set.desired_retention = 0.8
    with pytest.raises(RuntimeError, match="append-only"):
        db.flush()
    db.rollback()


def test_review_card_source_identity_is_immutable_but_blocking_state_can_change(db: Session):
    user, course, card_id = _review_fixture(db, suffix="card-identity")
    card = db.get(ReviewCard, card_id)
    assert card is not None

    # Attribute guards fail immediately for every source/parameter/anchor
    # field, rather than allowing a later replay to silently bind a new item.
    mutation_values = {
        "contract_version": "review.card.v2",
        "user_id": user.id + 1000,
        "course_id": course.id + 1000,
        "knowledge_point_id": card.knowledge_point_id + 1000,
        "data_scope": "formal",
        "parameter_set_id": card.parameter_set_id + 1000,
        "source_question_mapping_id": card.source_question_mapping_id + 1000,
        "source_course_test_item_id": card.source_course_test_item_id + 1000,
        "source_contract_sha256": "0" * 64,
        "created_at": BASE_TIME + timedelta(days=1),
    }
    for field, value in mutation_values.items():
        with pytest.raises(RuntimeError, match="source identity is immutable"):
            setattr(card, field, value)

    # The mapper-level backstop still catches a dirty field if a caller bypasses
    # descriptor assignment.  This mirrors an ORM extension using direct state
    # mutation, not the SQLite trigger tested by the migration suite.
    card.__dict__["source_contract_sha256"] = "f" * 64
    flag_modified(card, "source_contract_sha256")
    with pytest.raises(RuntimeError, match="source identity is immutable"):
        db.flush()
    db.rollback()


def test_review_card_blocking_state_remains_mutable(db: Session):
    _user, _course, card_id = _review_fixture(db, suffix="card-status")
    card = db.get(ReviewCard, card_id)
    assert card is not None
    card.status = "blocked"
    card.blocked_reason_code = "source_contract_drift"
    db.flush()
    assert card.status == "blocked"
    assert card.blocked_reason_code == "source_contract_drift"


def test_review_session_identity_and_time_window_are_immutable(db: Session):
    user, course, card_id = _review_fixture(db, suffix="session-identity")
    created = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-identity-0001",
        now=BASE_TIME,
    )
    session = db.get(ReviewSession, created["session_id"])
    assert session is not None

    mutation_values = {
        "contract_version": "review.session.v2",
        "review_card_id": card_id + 1000,
        "user_id": user.id + 1000,
        "course_id": course.id + 1000,
        "data_scope": "formal",
        "source_question_mapping_id": session.source_question_mapping_id + 1000,
        "source_course_test_item_id": session.source_course_test_item_id + 1000,
        "idempotency_key": "session-identity-rebound-0001",
        "opened_at": BASE_TIME + timedelta(minutes=1),
        "expires_at": BASE_TIME + timedelta(hours=1),
        "created_at": BASE_TIME + timedelta(days=1),
    }
    for field, value in mutation_values.items():
        with pytest.raises(RuntimeError, match="session identity is immutable"):
            setattr(session, field, value)

    session.__dict__["expires_at"] = BASE_TIME + timedelta(hours=2)
    flag_modified(session, "expires_at")
    with pytest.raises(RuntimeError, match="session identity is immutable"):
        db.flush()
    db.rollback()


def test_review_session_progress_fields_remain_mutable(db: Session):
    user, _course, card_id = _review_fixture(db, suffix="session-progress")
    created = create_or_resume_review_session(
        db,
        user_id=user.id,
        card_id=card_id,
        idempotency_key="session-progress-0001",
        now=BASE_TIME,
    )
    session = db.get(ReviewSession, created["session_id"])
    assert session is not None
    session.status = "abandoned"
    session.attempt_count = 2
    session.hint_used = True
    session.completion_reason_code = "learner_abandoned"
    db.flush()
    assert (session.status, session.attempt_count, session.hint_used) == (
        "abandoned",
        2,
        True,
    )


def test_public_direct_review_helpers_reject_test_scope_but_internal_observation_works(
    db: Session,
):
    user, course, card_id = _review_fixture(
        db,
        suffix="test-scope-direct-id",
        data_scope="test",
    )

    # This is intentionally the only test-scope path: internal scheduler
    # evidence can still be created without opening a public ID bypass.
    observation = record_review_observation(
        db,
        user_id=user.id,
        card_id=card_id,
        stable_event_key="internal-test-scope-observation-0001",
        reason_code="internal_fixture",
        occurred_at=BASE_TIME,
    )
    assert observation.data_scope == "test"

    with pytest.raises(AppException) as create_error:
        create_or_resume_review_session(
            db,
            user_id=user.id,
            card_id=card_id,
            idempotency_key="test-scope-public-session-0001",
            now=BASE_TIME,
        )
    assert create_error.value.code == 404
    with pytest.raises(AppException) as logs_error:
        get_review_logs(db, user_id=user.id, card_id=card_id)
    assert logs_error.value.code == 404

    card = db.get(ReviewCard, card_id)
    assert card is not None
    internal_session = ReviewSession(
        review_card_id=card.id,
        user_id=user.id,
        course_id=course.id,
        data_scope="test",
        source_question_mapping_id=card.source_question_mapping_id,
        source_course_test_item_id=card.source_course_test_item_id,
        idempotency_key="internal-test-scope-session-0001",
        status="open",
        opened_at=BASE_TIME,
        expires_at=BASE_TIME + timedelta(minutes=30),
        attempt_count=0,
        hint_used=False,
        attempt_receipts=[],
    )
    db.add(internal_session)
    db.flush()
    with pytest.raises(AppException) as hint_error:
        reveal_review_hint(
            db,
            user_id=user.id,
            session_id=internal_session.id,
            now=BASE_TIME,
        )
    assert hint_error.value.code == 404
    with pytest.raises(AppException) as attempt_error:
        submit_review_attempt(
            db,
            user_id=user.id,
            session_id=internal_session.id,
            answer="姝ｇ‘",
            give_up=False,
            easy=False,
            idempotency_key="test-scope-public-attempt-0001",
            now=BASE_TIME,
        )
    assert attempt_error.value.code == 404


def _review_fixture(
    db: Session,
    *,
    suffix: str,
    anchor_at: datetime = BASE_TIME,
    data_scope: str = "demo",
) -> tuple[UserAccount, Course, int]:
    user = UserAccount(
        username=f"review-{suffix}",
        password_hash="hash",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title=f"Review {suffix}",
        domain="rag",
        status="published",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    membership = UserCourse(user_id=user.id, course_id=course.id, status="learning")
    db.add(membership)
    item = CourseTestItem(
        course_id=course.id,
        question_type="single_choice",
        question=f"{suffix} 什么是 RAG？",
        options=[{"label": "A", "text": "正确"}, {"label": "B", "text": "错误"}],
        answer="正确",
        explanation="这是题目已有的安全解释。",
        knowledge_tags=["rag_overview"],
        score=1,
    )
    point = KnowledgePoint(
        namespace="rag",
        knowledge_key=f"review_{suffix}",
        label=f"Review {suffix}",
        data_scope=data_scope,
        version=1,
        status="active",
    )
    db.add_all([item, point])
    db.flush()
    question_hash = _sha256(item.question)
    answer_hash = _sha256(item.answer or "")
    scoring_hash = _sha256_json(
        {
            "question_type": item.question_type,
            "options": item.options,
            "score": item.score,
        }
    )
    mapping = QuestionKnowledgePointMapping(
        course_id=course.id,
        course_test_item_id=item.id,
        knowledge_point_id=point.id,
        data_scope=data_scope,
        mapping_version=1,
        weight=1,
        question_sha256=question_hash,
        reference_answer_sha256=answer_hash,
        scoring_rule_sha256=scoring_hash,
        grading_mode="option_match",
        review_status="approved",
    )
    db.add(mapping)
    db.flush()
    # Membership + mapping creation form the deterministic activation anchor.
    # Freeze both for tests so card materialisation time cannot affect a
    # fixed-as_of replay.
    membership.created_at = anchor_at
    mapping.created_at = anchor_at
    db.flush()
    queue = get_review_queue(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope=data_scope,
        as_of=anchor_at,
    )
    card_id = queue["items"][0]["card_id"]
    card = db.get(ReviewCard, card_id)
    assert card is not None
    assert card.created_at.replace(tzinfo=timezone.utc) == anchor_at
    replay_review_projection(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope=data_scope,
        as_of=anchor_at,
    )
    return user, course, card_id


def _sha256(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _sha256_json(value: object) -> str:
    return _sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
