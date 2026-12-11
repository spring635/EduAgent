from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers all models with Base.metadata
from app.core.exceptions import AppException
from app.db.base import Base
from app.models.course import Course, CourseTestItem, TestSubmission as CourseTestSubmission, UserCourse
from app.models.knowledge import ArtifactSourceLineage
from app.models.mastery import LearningEventTruth, QuestionKnowledgePointMapping
from app.models.task7 import LearningEvent
from app.models.user import UserAccount
from app.services.mastery_projection_service import (
    add_knowledge_point_prerequisite,
    append_mastery_correction,
    bind_formal_question_lineage,
    get_mastery_read,
    materialize_rag_knowledge_points,
    record_assessment_submission,
    replay_mastery_projection,
)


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


def test_demo_projection_is_idempotent_ordered_and_replayable(db: Session):
    user, course, items = _course_with_two_choice_items(db, suffix="replay")
    early = _submission(db, user, course, when=_at(1))
    late = _submission(db, user, course, when=_at(2))

    # Persist late evidence first; replay must order by occurred_at plus the
    # stable key rather than insertion identifiers.
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=late,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=early,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    run = replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert run is not None
    first_hash = run.input_sha256

    # Same idempotency keys do not double-count submitted-item evidence.
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=early,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    replayed = replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert replayed is not None
    assert replayed.id == run.id
    assert replayed.input_sha256 == first_hash
    assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 4

    read = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert read["contract_version"] == "mastery.read.v1"
    assert read["data_scope"] == "demo"
    assert read["summary"]["mastered"] == 1
    item = read["items"][0]
    assert item["status"] == "mastered"
    assert item["distinct_submission_count"] == 2
    assert item["weighted_accuracy"] == 1

    latest_truth = db.scalar(
        select(LearningEventTruth)
        .where(
            LearningEventTruth.source_submission_id == late.id,
            LearningEventTruth.course_test_item_id == items[-1].id,
        )
        .order_by(LearningEventTruth.id.desc())
    )
    assert latest_truth is not None
    append_mastery_correction(
        db,
        user_id=user.id,
        course_id=course.id,
        target_truth_id=latest_truth.id,
        is_correct=False,
    )
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    corrected = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert corrected["items"][0]["status"] == "needs_reassessment"

    correction = db.scalar(
        select(LearningEventTruth)
        .where(LearningEventTruth.event_kind == "correction")
        .order_by(LearningEventTruth.id.desc())
    )
    assert correction is not None
    append_mastery_correction(
        db,
        user_id=user.id,
        course_id=course.id,
        target_truth_id=correction.id,
        is_correct=True,
    )
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    restored = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert restored["items"][0]["status"] == "mastered"


def test_formal_domain_fails_closed_and_does_not_fallback_to_demo(db: Session):
    user, course, items = _course_with_two_choice_items(db, suffix="formal")
    demo_submission = _submission(db, user, course, when=_at(1))
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=demo_submission,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )

    formal_submission = _submission(db, user, course, when=_at(2))
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=formal_submission,
        item_results=[(item, True, True) for item in items],
        data_scope="formal",
    )
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )

    formal = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )
    assert formal["data_scope"] == "formal"
    assert formal["summary"]["mastered"] == 0
    assert formal["items"][0]["status"] == "unmeasured"
    assert "不代表低掌握度" in formal["items"][0]["explanation"]
    formal_truth = db.scalar(
        select(LearningEventTruth)
        .where(
            LearningEventTruth.data_scope == "formal",
            LearningEventTruth.event_kind == "assessment",
        )
        .order_by(LearningEventTruth.id)
    )
    assert formal_truth is not None
    assert formal_truth.qualification_status == "observation_only"
    assert formal_truth.eligibility_reason_code in {
        "mapping_review_required",
        "source_lineage_ineligible",
        "formal_gate_blocked",
    }

    event = db.get(LearningEvent, formal_truth.learning_event_id)
    assert event is not None
    serialized = json.dumps({"payload": event.event_payload, "evidence": event.evidence_payload})
    assert items[0].question not in serialized
    assert str(items[0].answer) not in serialized


def test_unreviewed_free_text_is_not_negative_mastery_evidence(db: Session):
    user, course, items = _course_with_two_choice_items(
        db, suffix="free-text", question_type="short_answer"
    )
    submission = _submission(db, user, course, when=_at(1))
    truths = record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=submission,
        item_results=[(item, False, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    assert {truth.eligibility_reason_code for truth in truths} == {
        "free_text_incorrect_unreviewed"
    }
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    result = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert result["items"][0]["status"] == "unmeasured"


def test_prerequisite_cycle_and_scope_mismatch_fail_closed(db: Session):
    demo_points = materialize_rag_knowledge_points(db, data_scope="demo")
    with pytest.raises(AppException, match="cycle"):
        add_knowledge_point_prerequisite(
            db,
            knowledge_point=demo_points["rag_overview"],
            prerequisite_point=demo_points["document_loading"],
        )
    formal_points = materialize_rag_knowledge_points(db, data_scope="formal")
    with pytest.raises(AppException, match="scope mismatch"):
        add_knowledge_point_prerequisite(
            db,
            knowledge_point=demo_points["rag_overview"],
            prerequisite_point=formal_points["rag_overview"],
        )


def test_correction_before_first_replay_is_deterministically_needs_reassessment(
    db: Session,
):
    user, course, items = _course_with_two_choice_items(db, suffix="batch-correction")
    first = _submission(db, user, course, when=_at(1))
    second = _submission(db, user, course, when=_at(2))
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=first,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=second,
        item_results=[(item, True, True) for item in items],
        data_scope="demo",
        execution_mode="seed",
    )
    latest = db.scalar(
        select(LearningEventTruth)
        .where(
            LearningEventTruth.source_submission_id == second.id,
            LearningEventTruth.course_test_item_id == items[-1].id,
        )
        .order_by(LearningEventTruth.id.desc())
    )
    assert latest is not None
    append_mastery_correction(
        db,
        user_id=user.id,
        course_id=course.id,
        target_truth_id=latest.id,
        is_correct=False,
    )

    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    result = get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert result["items"][0]["status"] == "needs_reassessment"


def test_mapping_drift_invalidates_existing_mastery_on_replay(db: Session):
    user, course, items = _course_with_two_choice_items(db, suffix="mapping-drift")
    for offset in (1, 2):
        submission = _submission(db, user, course, when=_at(offset))
        record_assessment_submission(
            db,
            user_id=user.id,
            course_id=course.id,
            submission=submission,
            item_results=[(item, True, True) for item in items],
            data_scope="demo",
            execution_mode="seed",
        )
    first_run = replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert first_run is not None
    assert get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )["items"][0]["status"] == "mastered"

    mapping = db.scalar(
        select(QuestionKnowledgePointMapping)
        .where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == "demo",
        )
        .order_by(QuestionKnowledgePointMapping.mapping_version.desc())
    )
    assert mapping is not None
    mapping.review_status = "rejected"
    db.flush()

    drifted_run = replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )
    assert drifted_run is not None
    assert drifted_run.input_sha256 != first_run.input_sha256
    assert get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="demo"
    )["items"][0]["status"] == "needs_reassessment"


def test_structured_phase4_tags_materialize_and_formal_mapping_is_not_downgraded(
    db: Session,
):
    user, course, items = _course_with_two_choice_items(db, suffix="structured-tags")
    for index, item in enumerate(items, start=1):
        item.knowledge_tags = {
            "item_id": f"rag-item-{index}",
            "knowledge_tags": ["rag_overview"],
        }
    lineages = [_formal_lineage(db, f"item-{index}") for index in range(1, 3)]
    bind_formal_question_lineage(
        db,
        course_id=course.id,
        source_lineage_by_item_id={
            items[0].id: lineages[0].id,
            items[1].id: lineages[1].id,
        },
        course_source_lineage_by_knowledge_key={"rag_overview": lineages[0].id},
        review_status="approved",
        formal_gate_refs=_passing_gates(),
    )
    before = db.scalars(
        select(QuestionKnowledgePointMapping)
        .where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == "formal",
        )
        .order_by(QuestionKnowledgePointMapping.id)
    ).all()
    assert len(before) == 2
    assert {mapping.review_status for mapping in before} == {"approved"}

    for offset in (1, 2):
        submission = _submission(db, user, course, when=_at(offset))
        truths = record_assessment_submission(
            db,
            user_id=user.id,
            course_id=course.id,
            submission=submission,
            item_results=[(item, True, True) for item in items],
            data_scope="formal",
        )
        assert {truth.qualification_status for truth in truths} == {"eligible"}
    after = db.scalars(
        select(QuestionKnowledgePointMapping)
        .where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == "formal",
        )
        .order_by(QuestionKnowledgePointMapping.id)
    ).all()
    assert [mapping.id for mapping in after] == [mapping.id for mapping in before]
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )
    assert get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )["items"][0]["status"] == "mastered"

    lineages[0].freshness_status = "stale"
    lineages[0].review_status = "needs_review"
    lineages[0].stale_reason_code = "source_changed"
    db.flush()
    replay_mastery_projection(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )
    assert get_mastery_read(
        db, user_id=user.id, course_id=course.id, data_scope="formal"
    )["items"][0]["status"] == "needs_reassessment"


def test_formal_seed_and_mock_lineage_never_qualify(db: Session):
    user, course, items = _course_with_two_choice_items(db, suffix="formal-provenance")
    mock_lineages = [
        _formal_lineage(db, f"mock-{index}", execution_mode="mock")
        for index in range(1, 3)
    ]
    with pytest.raises(AppException, match="fresh formal source"):
        bind_formal_question_lineage(
            db,
            course_id=course.id,
            source_lineage_by_item_id={
                items[0].id: mock_lineages[0].id,
                items[1].id: mock_lineages[1].id,
            },
            review_status="approved",
            formal_gate_refs=_passing_gates(),
        )

    lineages = [_formal_lineage(db, f"formal-{index}") for index in range(1, 3)]
    bind_formal_question_lineage(
        db,
        course_id=course.id,
        source_lineage_by_item_id={
            items[0].id: lineages[0].id,
            items[1].id: lineages[1].id,
        },
        course_source_lineage_by_knowledge_key={"rag_overview": lineages[0].id},
        review_status="approved",
        formal_gate_refs=_passing_gates(),
    )
    submission = _submission(db, user, course, when=_at(1))
    truths = record_assessment_submission(
        db,
        user_id=user.id,
        course_id=course.id,
        submission=submission,
        item_results=[(item, True, True) for item in items],
        data_scope="formal",
        execution_mode="seed",
    )
    assert {truth.qualification_status for truth in truths} == {"observation_only"}
    assert {truth.eligibility_reason_code for truth in truths} == {
        "formal_execution_mode_ineligible"
    }


def test_assessment_scope_mismatch_is_rejected_before_event_write(db: Session):
    first_user, first_course, first_items = _course_with_two_choice_items(
        db, suffix="scope-first"
    )
    second_user, second_course, _second_items = _course_with_two_choice_items(
        db, suffix="scope-second"
    )
    submission = _submission(db, second_user, second_course, when=_at(1))
    with pytest.raises(AppException, match="ownership mismatch"):
        record_assessment_submission(
            db,
            user_id=first_user.id,
            course_id=first_course.id,
            submission=submission,
            item_results=[(first_items[0], True, True)],
            data_scope="demo",
            execution_mode="seed",
        )
    assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 0


def _passing_gates() -> dict[str, str]:
    return {
        "REAL_LLM": "VERIFIED",
        "PHASE4_6_EXIT_GATE": "PASS",
        "TASK7_FORMAL_GATE": "PASS",
    }


def _formal_lineage(
    db: Session,
    suffix: str,
    *,
    execution_mode: str = "real_provider",
) -> ArtifactSourceLineage:
    lineage = ArtifactSourceLineage(
        artifact_type="stage7-test-assessment",
        artifact_id=f"stage7-{suffix}",
        artifact_version="v1",
        knowledge_base_id="stage7-test-kb",
        canonical_ref_hash=("a" * 63) + str(len(suffix) % 10),
        canonical_ref={"selector": suffix},
        document_version_id=1,
        canonical_chunk_id=1,
        index_version_id=None,
        resolution_status="resolved",
        freshness_status="fresh",
        review_status="reviewed",
        unresolved_reason_code=None,
        stale_reason_code=None,
        data_scope="formal",
        execution_mode=execution_mode,
        provider_role="generation",
        formal_gate_refs=_passing_gates(),
    )
    db.add(lineage)
    db.flush()
    return lineage


def _course_with_two_choice_items(
    db: Session,
    *,
    suffix: str,
    question_type: str = "single_choice",
) -> tuple[UserAccount, Course, list[CourseTestItem]]:
    user = UserAccount(
        username=f"mastery-{suffix}",
        password_hash="hash",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="RAG 掌握度测试课程",
        domain="rag",
        topic="mastery",
        status="published",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
    items = [
        CourseTestItem(
            course_id=course.id,
            question_type=question_type,
            question=f"{suffix} 问题一",
            options=[{"label": "A", "text": "正确"}],
            answer="正确",
            knowledge_tags=["rag_overview"],
            score=1,
        ),
        CourseTestItem(
            course_id=course.id,
            question_type=question_type,
            question=f"{suffix} 问题二",
            options=[{"label": "A", "text": "正确"}],
            answer="正确",
            knowledge_tags=["rag_overview"],
            score=1,
        ),
    ]
    db.add_all(items)
    db.flush()
    return user, course, items


def _submission(
    db: Session,
    user: UserAccount,
    course: Course,
    *,
    when: datetime,
) -> CourseTestSubmission:
    submission = CourseTestSubmission(
        user_id=user.id,
        course_id=course.id,
        answers={"items": []},
        score=100,
        correct_rate=1,
        wrong_items=[],
        weak_points=[],
        submitted_at=when,
    )
    db.add(submission)
    db.flush()
    return submission


def _at(offset: int) -> datetime:
    return datetime(2026, 8, 2, tzinfo=timezone.utc) + timedelta(minutes=offset)
