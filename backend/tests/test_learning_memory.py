from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers Stage 8 tables with Base.metadata
from app.core.exceptions import AppException
from app.db.base import Base
from app.models.course import Course, UserCourse
from app.models.learning_memory import MemoryFact, MemoryFactTombstone, MemoryProjectionRun
from app.models.mastery import LearningEventTruth
from app.models.task7 import LearningEvent
from app.models.user import UserAccount
from app.services.learning_memory_service import (
    correct_memory_fact,
    forget_all_learning_memory,
    get_memory_read,
    invalidate_memory_for_source_truth,
    materialize_memory_fact_from_truth,
    rebuild_cross_scene_memory,
    record_memory_consent,
    withdraw_memory_fact,
)
from app.services.mastery_projection_service import append_mastery_void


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


def test_dual_consent_l1_l2_l3_and_sqlite_utc_round_trip(db: Session) -> None:
    user, first_course, second_course = _user_with_two_courses(db, suffix="chain")
    start = _at(0)
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-scene-chain",
        occurred_at=start,
    )
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="cross_scene_personalization",
        decision="granted",
        stable_event_key="consent-cross-chain",
        occurred_at=start,
    )
    first_truth = _truth(db, user, first_course, "chain-first", _at(1))
    second_truth = _truth(db, user, second_course, "chain-second", _at(2))
    first = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=first_course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(3),
    )
    second = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=second_course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(4),
    )
    assert first is not None and second is not None
    # L2 ingestion deterministically attempts L3 recomposition.  A repeat at
    # the same timestamp is idempotent and must not append another L3 fact.
    rebuilt = rebuild_cross_scene_memory(
        db, user_id=user.id, data_scope="demo", as_of=_at(5)
    )
    assert rebuilt["l3_materialized"] == 0

    # SQLite strips timezone info when it reloads DateTime(timezone=True).
    # The service must restore the authoritative UTC interpretation instead
    # of treating storage format as a different user-local clock.
    db.commit()
    db.expire_all()
    read = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(6)
    )
    assert read["as_of"].tzinfo == timezone.utc
    assert {fact["layer"] for fact in read["facts"]} == {"L2", "L3"}
    first_l2 = next(fact for fact in read["facts"] if fact["id"] == first["fact_id"])
    l3 = next(fact for fact in read["facts"] if fact["layer"] == "L3")
    assert first_l2["expires_at"] - first_l2["observed_at"] == timedelta(days=180)
    assert l3["expires_at"] - l3["observed_at"] == timedelta(days=90)
    assert {edge["source_kind"] for edge in first_l2["evidence"]} == {
        "learning_event",
        "learning_event_truth",
    }
    serialized = json.dumps(read, default=str, ensure_ascii=False)
    assert "raw-answer-that-must-never-be-copied" not in serialized
    assert "raw-tutor-or-prompt-text" not in serialized
    assert "raw-client-idempotency-secret" not in serialized

    # Formal is an isolated domain: it must not fall back to the populated
    # Demo rail, and a read path must not materialise facts or projections.
    run_count = db.scalar(select(func.count()).select_from(MemoryProjectionRun))
    formal = get_memory_read(
        db,
        user_id=user.id,
        data_scope="formal",
        course_id=first_course.id,
        as_of=_at(6),
    )
    assert formal["facts"] == []
    assert all(consent["active"] is False for consent in formal["consents"])
    assert db.scalar(select(func.count()).select_from(MemoryProjectionRun)) == run_count


def test_conflict_priority_correction_source_invalidation_and_forget(
    db: Session,
) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="actions")
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-scene-actions",
        occurred_at=_at(0),
    )
    truth = _truth(db, user, course, "action-source", _at(1))
    first = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=truth.id,
        fact_key="study_pace",
        value_code="short_sessions",
        stable_fact_key="memory-actions-first",
        occurred_at=_at(2),
    )
    second = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=truth.id,
        fact_key="study_pace",
        value_code="long_sessions",
        stable_fact_key="memory-actions-second",
        occurred_at=_at(3),
    )
    assert first is not None and second is not None
    conflicted = get_memory_read(
        db,
        user_id=user.id,
        data_scope="demo",
        course_id=course.id,
        as_of=_at(4),
    )
    assert len(conflicted["conflicts"]) == 1
    assert not [fact for fact in conflicted["facts"] if fact["fact_key"] == "study_pace"]

    correction = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=first["fact_id"],
        value_code="short_sessions",
        stable_event_key="correct-actions-first",
        occurred_at=_at(5),
    )
    assert correction["original_learning_records_deleted"] is False
    resolved = get_memory_read(
        db,
        user_id=user.id,
        data_scope="demo",
        course_id=course.id,
        as_of=_at(6),
    )
    pace = [fact for fact in resolved["facts"] if fact["fact_key"] == "study_pace"]
    assert len(pace) == 1
    assert pace[0]["provenance_type"] == "user_confirmed"
    assert pace[0]["value_code"] == "short_sessions"
    assert pace[0]["expires_at"] - pace[0]["observed_at"] == timedelta(days=365)

    source_result = invalidate_memory_for_source_truth(
        db,
        user_id=user.id,
        learning_event_truth_id=truth.id,
        reason_code="source_anonymized",
        stable_event_key="anonymize-actions-source",
        occurred_at=_at(7),
    )
    assert source_result["invalidated_fact_count"] >= 2
    assert not get_memory_read(
        db,
        user_id=user.id,
        data_scope="demo",
        course_id=course.id,
        as_of=_at(8),
    )["facts"]

    # Forget is scoped to derived L2/L3 rows.  The source events remain in the
    # audited Stage 7 ledger.
    forgotten = forget_all_learning_memory(
        db,
        user_id=user.id,
        data_scope="demo",
        stable_event_key="forget-actions-all",
        occurred_at=_at(9),
    )
    assert forgotten["original_learning_records_deleted"] is False
    assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 1
    after_forget = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(10)
    )
    assert after_forget["facts"] == []
    assert {item["purpose"]: item["active"] for item in after_forget["consents"]} == {
        "scene_learning_memory": False,
        "cross_scene_personalization": False,
    }


def test_consent_is_required_and_llm_inference_is_schema_only(db: Session) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="boundary")
    truth = _truth(db, user, course, "boundary-source", _at(1))
    assert (
        materialize_memory_fact_from_truth(
            db,
            user_id=user.id,
            course_id=course.id,
            data_scope="demo",
            learning_event_truth_id=truth.id,
            fact_key="review_readiness",
            value_code="needs_reinforcement",
            occurred_at=_at(2),
        )
        is None
    )
    with pytest.raises(AppException, match="not enabled"):
        materialize_memory_fact_from_truth(
            db,
            user_id=user.id,
            course_id=course.id,
            data_scope="demo",
            learning_event_truth_id=truth.id,
            fact_key="review_readiness",
            value_code="needs_reinforcement",
            provenance_type="llm_inferred",
            occurred_at=_at(2),
        )


def test_correction_idempotency_replays_same_value_and_rejects_changed_value(
    db: Session,
) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="correct-idempotency")
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-correct-idempotency",
        occurred_at=_at(0),
    )
    truth = _truth(db, user, course, "correct-idempotency-source", _at(1))
    fact = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=truth.id,
        fact_key="study_pace",
        value_code="baseline_pace",
        occurred_at=_at(2),
    )
    assert fact is not None

    first = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=fact["fact_id"],
        value_code="short_sessions",
        stable_event_key="correct-idempotency-request",
        occurred_at=_at(3),
    )
    replay = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=fact["fact_id"],
        value_code="short_sessions",
        stable_event_key="correct-idempotency-request",
        occurred_at=_at(4),
    )
    assert replay["fact_id"] == first["fact_id"]
    fact_count_before_conflict = db.scalar(select(func.count()).select_from(MemoryFact))
    with pytest.raises(AppException) as conflict:
        correct_memory_fact(
            db,
            user_id=user.id,
            fact_id=fact["fact_id"],
            value_code="long_sessions",
            stable_event_key="correct-idempotency-request",
            occurred_at=_at(5),
        )
    assert conflict.value.code == 409
    assert db.scalar(select(func.count()).select_from(MemoryFact)) == fact_count_before_conflict


def test_fact_actions_reject_public_test_scope_and_stale_l2_membership(
    db: Session,
) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="fact-action-scope")
    for scope, key in (("test", "consent-test-action-scope"), ("demo", "consent-demo-action-scope")):
        record_memory_consent(
            db,
            user_id=user.id,
            data_scope=scope,
            purpose="scene_learning_memory",
            decision="granted",
            stable_event_key=key,
            occurred_at=_at(0),
        )

    test_truth = _truth(
        db,
        user,
        course,
        "fact-action-test-source",
        _at(1),
        data_scope="test",
    )
    test_fact = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="test",
        learning_event_truth_id=test_truth.id,
        fact_key="practice_completion",
        value_code="completed",
        occurred_at=_at(2),
    )
    assert test_fact is not None
    with pytest.raises(AppException) as public_test_scope:
        correct_memory_fact(
            db,
            user_id=user.id,
            fact_id=test_fact["fact_id"],
            value_code="in_progress",
            stable_event_key="public-test-fact-action",
            occurred_at=_at(3),
        )
    assert public_test_scope.value.code == 404
    # Internal fixtures/tools can still opt in to isolated test scope explicitly.
    internal = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=test_fact["fact_id"],
        value_code="in_progress",
        stable_event_key="internal-test-fact-action",
        occurred_at=_at(3),
        allow_test_scope=True,
    )
    assert internal["fact_id"] != test_fact["fact_id"]

    demo_truth = _truth(db, user, course, "fact-action-demo-source", _at(4))
    demo_fact = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=demo_truth.id,
        fact_key="practice_completion",
        value_code="completed",
        occurred_at=_at(5),
    )
    assert demo_fact is not None
    membership = db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user.id,
            UserCourse.course_id == course.id,
        )
    )
    assert membership is not None
    db.delete(membership)
    db.flush()
    with pytest.raises(AppException) as stale_l2:
        withdraw_memory_fact(
            db,
            user_id=user.id,
            fact_id=demo_fact["fact_id"],
            stable_event_key="stale-course-fact-action",
            occurred_at=_at(6),
        )
    assert stale_l2.value.code == 404


def test_forget_all_replay_does_not_clear_facts_created_after_regrant(
    db: Session,
) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="forget-idempotency")
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-forget-initial",
        occurred_at=_at(0),
    )
    first_truth = _truth(db, user, course, "forget-initial-source", _at(1))
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="practice_completion",
        value_code="completed",
        occurred_at=_at(2),
    ) is not None
    first_forget = forget_all_learning_memory(
        db,
        user_id=user.id,
        data_scope="demo",
        stable_event_key="forget-idempotency-request",
        occurred_at=_at(3),
    )

    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-forget-regrant",
        occurred_at=_at(4),
    )
    second_truth = _truth(db, user, course, "forget-new-source", _at(5))
    second = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="practice_completion",
        value_code="in_progress",
        occurred_at=_at(6),
    )
    assert second is not None
    tombstones_before_replay = db.scalar(
        select(func.count()).select_from(MemoryFactTombstone)
    )

    replay = forget_all_learning_memory(
        db,
        user_id=user.id,
        data_scope="demo",
        stable_event_key="forget-idempotency-request",
        occurred_at=_at(7),
    )
    assert replay["rebuild"]["run_id"] == first_forget["rebuild"]["run_id"]
    assert (
        db.scalar(select(func.count()).select_from(MemoryFactTombstone))
        == tombstones_before_replay
    )
    after = get_memory_read(
        db, user_id=user.id, data_scope="demo", course_id=course.id, as_of=_at(8)
    )
    assert any(fact["id"] == second["fact_id"] for fact in after["facts"])
    assert next(
        consent
        for consent in after["consents"]
        if consent["purpose"] == "scene_learning_memory"
    )["active"] is True


def test_l3_is_hidden_when_a_required_l2_source_is_withdrawn(db: Session) -> None:
    user, first_course, second_course = _user_with_two_courses(db, suffix="l3-validity")
    for purpose in ("scene_learning_memory", "cross_scene_personalization"):
        record_memory_consent(
            db,
            user_id=user.id,
            data_scope="demo",
            purpose=purpose,
            decision="granted",
            stable_event_key=f"consent-l3-validity-{purpose}",
            occurred_at=_at(0),
        )
    first_truth = _truth(db, user, first_course, "l3-validity-first", _at(1))
    second_truth = _truth(db, user, second_course, "l3-validity-second", _at(2))
    first = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=first_course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(3),
    )
    assert first is not None
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=second_course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(4),
    ) is not None
    rebuild_cross_scene_memory(db, user_id=user.id, data_scope="demo", as_of=_at(5))
    before = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(5)
    )
    assert any(fact["layer"] == "L3" for fact in before["facts"])

    withdraw_memory_fact(
        db,
        user_id=user.id,
        fact_id=first["fact_id"],
        stable_event_key="withdraw-l3-required-source",
        occurred_at=_at(6),
    )
    after = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(7)
    )
    assert not any(fact["layer"] == "L3" for fact in after["facts"])
    assert after["invalidated_fact_count"] >= 1


def test_mastery_void_invalidates_dependent_memory_and_rebuilds(db: Session) -> None:
    user, first_course, second_course = _user_with_two_courses(db, suffix="void-lifecycle")
    for purpose in ("scene_learning_memory", "cross_scene_personalization"):
        record_memory_consent(
            db,
            user_id=user.id,
            data_scope="demo",
            purpose=purpose,
            decision="granted",
            stable_event_key=f"consent-void-lifecycle-{purpose}",
            occurred_at=_at(0),
        )
    first_truth = _truth(db, user, first_course, "void-lifecycle-first", _at(1))
    second_truth = _truth(db, user, second_course, "void-lifecycle-second", _at(2))
    first = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=first_course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(3),
    )
    assert first is not None
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=second_course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(4),
    ) is not None
    before = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(4)
    )
    assert any(fact["layer"] == "L3" for fact in before["facts"])
    run_count_before_void = db.scalar(
        select(func.count()).select_from(MemoryProjectionRun)
    )

    void_truth = append_mastery_void(
        db,
        user_id=user.id,
        course_id=first_course.id,
        target_truth_id=first_truth.id,
        stable_event_key="mastery-void-memory-lifecycle",
    )
    void_as_of = void_truth.occurred_at
    if void_as_of.tzinfo is None:
        void_as_of = void_as_of.replace(tzinfo=timezone.utc)
    after = get_memory_read(
        db,
        user_id=user.id,
        data_scope="demo",
        as_of=void_as_of + timedelta(seconds=1),
    )
    assert not any(fact["id"] == first["fact_id"] for fact in after["facts"])
    assert not any(fact["layer"] == "L3" for fact in after["facts"])
    tombstones = db.scalars(
        select(MemoryFactTombstone).where(
            MemoryFactTombstone.source_learning_event_truth_id == first_truth.id,
            MemoryFactTombstone.reason_code == "source_invalidated",
        )
    ).all()
    assert len(tombstones) >= 2  # the direct L2 fact and its dependent L3
    assert db.scalar(select(func.count()).select_from(MemoryProjectionRun)) > run_count_before_void

    # Replaying the same immutable void uses the same source invalidation key
    # and cannot append a second tombstone set.
    tombstone_count = db.scalar(select(func.count()).select_from(MemoryFactTombstone))
    replay = append_mastery_void(
        db,
        user_id=user.id,
        course_id=first_course.id,
        target_truth_id=first_truth.id,
        stable_event_key="mastery-void-memory-lifecycle",
    )
    assert replay.id == void_truth.id
    assert db.scalar(select(func.count()).select_from(MemoryFactTombstone)) == tombstone_count


def test_correcting_l2_recomposes_a_new_l3_from_user_confirmed_evidence(
    db: Session,
) -> None:
    user, first_course, second_course = _user_with_two_courses(db, suffix="l3-correct")
    third_course = Course(
        user_id=user.id,
        title="Memory correction third course",
        domain="rag",
        topic="memory",
        status="published",
        review_status="approved",
    )
    db.add(third_course)
    db.flush()
    db.add(UserCourse(user_id=user.id, course_id=third_course.id, status="learning"))
    db.flush()
    for purpose in ("scene_learning_memory", "cross_scene_personalization"):
        record_memory_consent(
            db,
            user_id=user.id,
            data_scope="demo",
            purpose=purpose,
            decision="granted",
            stable_event_key=f"consent-l3-correct-{purpose}",
            occurred_at=_at(0),
        )

    first_truth = _truth(db, user, first_course, "l3-correct-first", _at(1))
    second_truth = _truth(db, user, second_course, "l3-correct-second", _at(2))
    third_truth = _truth(db, user, third_course, "l3-correct-third", _at(3))
    first = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=first_course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(4),
    )
    assert first is not None
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=second_course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(5),
    ) is not None
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=third_course.id,
        data_scope="demo",
        learning_event_truth_id=third_truth.id,
        fact_key="review_readiness",
        value_code="ready_for_spacing",
        occurred_at=_at(6),
    ) is not None
    old = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(6)
    )
    assert any(
        fact["layer"] == "L3" and fact["value_code"] == "needs_reinforcement"
        for fact in old["facts"]
    )

    correction = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=first["fact_id"],
        value_code="ready_for_spacing",
        stable_event_key="correct-l3-input",
        occurred_at=_at(7),
    )
    assert correction["rebuild"]["l3_materialized"] == 1
    recomposed = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(8)
    )
    assert not any(
        fact["layer"] == "L3" and fact["value_code"] == "needs_reinforcement"
        for fact in recomposed["facts"]
    )
    assert any(
        fact["layer"] == "L3" and fact["value_code"] == "ready_for_spacing"
        for fact in recomposed["facts"]
    )


def test_correcting_l3_preserves_l2_chain_when_user_value_changes(db: Session) -> None:
    user, first_course, second_course = _user_with_two_courses(db, suffix="l3-direct-correct")
    for purpose in ("scene_learning_memory", "cross_scene_personalization"):
        record_memory_consent(
            db,
            user_id=user.id,
            data_scope="demo",
            purpose=purpose,
            decision="granted",
            stable_event_key=f"consent-l3-direct-correct-{purpose}",
            occurred_at=_at(0),
        )
    first_truth = _truth(db, user, first_course, "l3-direct-correct-first", _at(1))
    second_truth = _truth(db, user, second_course, "l3-direct-correct-second", _at(2))
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=first_course.id,
        data_scope="demo",
        learning_event_truth_id=first_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(3),
    ) is not None
    assert materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=second_course.id,
        data_scope="demo",
        learning_event_truth_id=second_truth.id,
        fact_key="review_readiness",
        value_code="needs_reinforcement",
        occurred_at=_at(4),
    ) is not None
    before = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(4)
    )
    original_l3 = next(fact for fact in before["facts"] if fact["layer"] == "L3")

    corrected = correct_memory_fact(
        db,
        user_id=user.id,
        fact_id=original_l3["id"],
        value_code="user_confirmed_ready",
        stable_event_key="correct-l3-direct-value",
        occurred_at=_at(5),
    )
    assert corrected["original_learning_records_deleted"] is False
    after = get_memory_read(
        db, user_id=user.id, data_scope="demo", as_of=_at(6)
    )
    replacement = next(
        fact
        for fact in after["facts"]
        if fact["layer"] == "L3" and fact["value_code"] == "user_confirmed_ready"
    )
    assert replacement["provenance_type"] == "user_confirmed"
    l2_sources = [
        edge
        for edge in replacement["evidence"]
        if edge["source_kind"] == "memory_fact" and edge["layer"] == "L2"
    ]
    assert len(l2_sources) == 2
    assert {
        edge["stable_event_key"]
        for edge in l2_sources
    } == {
        edge["stable_event_key"]
        for edge in original_l3["evidence"]
        if edge["source_kind"] == "memory_fact" and edge["layer"] == "L2"
    }
    assert any(
        edge["role"] == "supersedes" and edge["layer"] == "L3"
        for edge in replacement["evidence"]
    )


def test_retention_and_cross_user_course_isolation_are_derived(db: Session) -> None:
    user, course, _other_course = _user_with_two_courses(db, suffix="retention")
    record_memory_consent(
        db,
        user_id=user.id,
        data_scope="demo",
        purpose="scene_learning_memory",
        decision="granted",
        stable_event_key="consent-retention-scene",
        occurred_at=_at(0),
    )
    truth = _truth(db, user, course, "retention-source", _at(1))
    fact = materialize_memory_fact_from_truth(
        db,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        learning_event_truth_id=truth.id,
        fact_key="practice_completion",
        value_code="completed",
        occurred_at=_at(2),
    )
    assert fact is not None
    db.flush()
    tombstones_before_expiry = db.scalar(
        select(func.count()).select_from(MemoryFactTombstone)
    )
    expired = get_memory_read(
        db,
        user_id=user.id,
        data_scope="demo",
        course_id=course.id,
        as_of=_at(2) + timedelta(days=181),
    )
    assert expired["facts"] == []
    assert expired["expired_fact_count"] == 1
    assert db.scalar(select(func.count()).select_from(MemoryFactTombstone)) == tombstones_before_expiry

    other = UserAccount(
        username="memory-retention-other-user",
        password_hash="hash",
        role="user",
        status="active",
    )
    db.add(other)
    db.flush()
    with pytest.raises(AppException, match="course not found"):
        get_memory_read(
            db,
            user_id=other.id,
            data_scope="demo",
            course_id=course.id,
            as_of=_at(3),
        )


def _user_with_two_courses(
    db: Session, *, suffix: str
) -> tuple[UserAccount, Course, Course]:
    user = UserAccount(
        username=f"memory-{suffix}",
        password_hash="hash",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    courses = []
    for index in (1, 2):
        course = Course(
            user_id=user.id,
            title=f"记忆课程 {index}",
            domain="rag",
            topic="memory",
            status="published",
            review_status="approved",
        )
        db.add(course)
        db.flush()
        db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
        courses.append(course)
    db.flush()
    return user, courses[0], courses[1]


def _truth(
    db: Session,
    user: UserAccount,
    course: Course,
    suffix: str,
    occurred_at: datetime,
    *,
    data_scope: str = "demo",
) -> LearningEventTruth:
    event = LearningEvent(
        user_id=user.id,
        course_id=course.id,
        event_type="assessment",
        contract_version="mastery.learning-event.v1",
        source_entity_type="test_submission",
        source_entity_id=suffix,
        reason="safe test evidence",
        evidence_payload={"note": "raw-tutor-or-prompt-text"},
        event_payload={"answer": "raw-answer-that-must-never-be-copied"},
        source="seed",
        execution_mode="seed",
        fallback_used=False,
        idempotency_key=f"learning-event-{suffix}-raw-client-idempotency-secret",
    )
    db.add(event)
    db.flush()
    truth = LearningEventTruth(
        learning_event_id=event.id,
        user_id=user.id,
        course_id=course.id,
        data_scope=data_scope,
        execution_mode="seed",
        provider_role="none",
        event_kind="assessment",
        occurred_at=occurred_at,
        stable_event_key=f"truth-{suffix}",
        qualification_status="eligible",
        eligibility_reason_code="demo_seed_eligible",
        is_correct=False,
    )
    db.add(truth)
    db.flush()
    return truth


def _at(offset: int) -> datetime:
    return datetime(2026, 8, 3, tzinfo=timezone.utc) + timedelta(minutes=offset)
