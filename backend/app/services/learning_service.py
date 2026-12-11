from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import (
    Course,
    CourseTestItem,
    LearningPath,
    LearningRecord,
    PracticeGuide,
    PracticeSubmission,
    TestSubmission,
    UserCourse,
    UserFeedback,
)
from app.models.generation import GenerationTask
from app.models.mastery import LearningEventTruth
from app.models.profile import LearnerProfile
from app.models.user import UserAccount
from app.schemas.personalized_rag import (
    RagAssessmentItemStorage,
    RagDifficultyFit,
    RagLearningPathStorage,
    RagLearningReport,
    RagPracticeStepsStorage,
    RagReportSupportingData,
    RagReportWeakPoint,
    RagTagCoverage,
    RagTestSubmissionAnswersStorage,
    RagWeakPointsStorage,
    RagWrongItemsStorage,
)
from app.services.course_variant import PREVIEW_REVIEW_STATUSES
from app.services.course_variant import metadata_from_course
from app.services.feedback_decision_service import apply_feedback_decision
from app.services.learning_decision_service import legacy_next_recommendation
from app.services.mastery_projection_service import (
    record_assessment_submission,
    record_course_exposure,
    record_non_assessment_observation,
    replay_mastery_projection,
)
from app.services.review_scheduler_service import get_review_summary_readonly
from app.services.learning_memory_service import (
    get_memory_read,
    materialize_memory_fact_from_truth,
    rebuild_cross_scene_memory,
)
from app.services.generation_source_service import generation_source_for_course
from app.services.personalized_rag_resource_service import resolve_rag_learner_segment
from app.services.personalized_rag_quality_service import (
    ensure_phase4_course_can_learn,
    quality_gate_for_course as centralized_quality_gate_for_course,
)
from app.services.personalized_rag_storage_service import (
    PersonalizedRagStorageError,
    load_personalized_rag_package,
)
from app.services.wrong_item_storage_adapter import read_wrong_items


VALID_COURSE_STATUSES = {"saved", "learning", "completed", "archived"}
VALID_PRACTICE_STATUSES = {"not_started", "in_progress", "completed"}

_REVIEW_SCHEDULER_TABLES = (
    "review_parameter_set",
    "review_card",
    "review_session",
    "review_log",
    "review_projection_run",
    "review_schedule_snapshot",
)
_EVIDENCE_MEMORY_TABLES = (
    "memory_consent_event",
    "memory_fact",
    "memory_fact_evidence",
    "memory_fact_tombstone",
    "memory_fact_conflict",
    "memory_projection_run",
)


def add_my_course(
    db: Session,
    *,
    user_id: int,
    course_id: int,
) -> None:
    course = _get_joinable_course(db, course_id=course_id, user_id=user_id)
    ensure_phase4_course_can_learn(db, course=course)
    user_course = _get_user_course(db, user_id=user_id, course_id=course.id)
    now = _now()

    if user_course is None:
        user_course = UserCourse(
            user_id=user_id,
            course_id=course.id,
            status="saved",
            progress=Decimal("0.00"),
            current_slide_no=1,
            last_study_at=None,
        )
        db.add(user_course)
    elif user_course.status == "archived":
        user_course.status = "saved"
        user_course.updated_at = now

    if not _course_metadata(db, course)["is_preview"]:
        _upsert_learning_record(
            db,
            user_id=user_id,
            course_id=course.id,
            progress=user_course.progress,
            current_slide_no=user_course.current_slide_no,
            completion_status=_record_status_from_course_status(user_course.status),
        )
    db.commit()


def get_my_courses(
    db: Session,
    *,
    user_id: int,
    status: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    conditions = [UserCourse.user_id == user_id]
    if status:
        conditions.append(UserCourse.status == status)

    total = db.scalar(
        select(func.count())
        .select_from(UserCourse)
        .join(Course, Course.id == UserCourse.course_id)
        .where(*conditions)
    )
    rows = db.execute(
        select(UserCourse, Course)
        .join(Course, Course.id == UserCourse.course_id)
        .where(*conditions)
        .order_by(UserCourse.updated_at.desc(), UserCourse.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return {
        "items": [_my_course_response(db, user_course, course) for user_course, course in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
    }


def update_course_progress(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    progress: Decimal,
    current_slide_no: int | None,
    status: str | None,
) -> None:
    user_course = _require_user_course(db, user_id=user_id, course_id=course_id)
    course = db.get(Course, course_id)
    if course is not None:
        _ensure_course_can_track_learning(
            db,
            course=course,
            user_id=user_id,
            preview_message="预览版课程不能记录正式学习进度",
            rejected_message="课程质量审核未通过，不建议直接学习",
        )
    now = _now()

    user_course.progress = progress
    if current_slide_no is not None:
        user_course.current_slide_no = current_slide_no
    user_course.status = status or _status_from_progress(progress)
    user_course.last_study_at = now
    user_course.updated_at = now

    learning_record = _upsert_learning_record(
        db,
        user_id=user_id,
        course_id=course_id,
        progress=progress,
        current_slide_no=user_course.current_slide_no,
        completion_status=_record_status_from_course_status(user_course.status),
        completed_at=now if user_course.status == "completed" else None,
    )
    db.flush()
    exposure_truth = record_course_exposure(
        db,
        user_id=user_id,
        course_id=course_id,
        source_entity_type="learning_record",
        source_entity_id=str(learning_record.id),
        occurred_at=now,
        data_scope="formal",
    )
    _materialize_stage8_memory_truth(
        db,
        user_id=user_id,
        course_id=course_id,
        truth=exposure_truth,
        fact_key="course_exposure",
        value_code="recorded",
    )
    replay_mastery_projection(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope="formal",
    )
    apply_feedback_decision(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="learning_progress",
        signals={
            "progress": progress,
            "current_slide_no": user_course.current_slide_no,
            "status": user_course.status,
            "learning_record_id": learning_record.id,
        },
    )
    db.commit()


def complete_course(db: Session, *, user_id: int, course_id: int) -> None:
    user_course = _require_user_course(db, user_id=user_id, course_id=course_id)
    course = db.get(Course, course_id)
    if course is not None:
        _ensure_course_can_track_learning(
            db,
            course=course,
            user_id=user_id,
            preview_message="预览版课程不能标记为正式学习完成",
            rejected_message="课程质量审核未通过，不建议直接标记完成",
        )
    now = _now()

    user_course.status = "completed"
    user_course.progress = Decimal("100.00")
    user_course.last_study_at = now
    user_course.updated_at = now

    learning_record = _upsert_learning_record(
        db,
        user_id=user_id,
        course_id=course_id,
        progress=Decimal("100.00"),
        current_slide_no=user_course.current_slide_no,
        completion_status="completed",
        completed_at=now,
    )
    db.flush()
    exposure_truth = record_course_exposure(
        db,
        user_id=user_id,
        course_id=course_id,
        source_entity_type="learning_record",
        source_entity_id=str(learning_record.id),
        occurred_at=now,
        data_scope="formal",
    )
    _materialize_stage8_memory_truth(
        db,
        user_id=user_id,
        course_id=course_id,
        truth=exposure_truth,
        fact_key="course_completion",
        value_code="completed",
    )
    replay_mastery_projection(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope="formal",
    )
    apply_feedback_decision(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="learning_progress",
        signals={
            "progress": Decimal("100.00"),
            "current_slide_no": user_course.current_slide_no,
            "status": user_course.status,
            "learning_record_id": learning_record.id,
        },
    )
    db.commit()


def delete_my_course(db: Session, *, user_id: int, course_id: int) -> None:
    user_course = _require_user_course(db, user_id=user_id, course_id=course_id)
    db.delete(user_course)
    db.commit()


def get_learning_records(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    conditions = [LearningRecord.user_id == user_id]
    if course_id is not None:
        conditions.append(LearningRecord.course_id == course_id)

    total = db.scalar(
        select(func.count())
        .select_from(LearningRecord)
        .join(Course, Course.id == LearningRecord.course_id)
        .where(*conditions)
    )
    rows = db.execute(
        select(LearningRecord, Course)
        .join(Course, Course.id == LearningRecord.course_id)
        .where(*conditions)
        .order_by(LearningRecord.updated_at.desc(), LearningRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    course_ids = [course.id for _, course in rows]
    practice_status_by_course = _latest_practice_status_by_course(
        db,
        user_id=user_id,
        course_ids=course_ids,
    )
    feedback_by_course = _latest_feedback_by_course(
        db,
        user_id=user_id,
        course_ids=course_ids,
    )

    return {
        "items": [
            _learning_record_response(
                record,
                course,
                practice_status=practice_status_by_course.get(course.id),
                feedback_text=feedback_by_course.get(course.id),
            )
            for record, course in rows
        ],
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
    }


def get_learning_report(db: Session, *, user_id: int) -> dict[str, Any]:
    stage8_summary = _stage8_readonly_summary(db, user_id=user_id)
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    all_record_rows = db.execute(
        select(LearningRecord, Course)
        .join(Course, Course.id == LearningRecord.course_id)
        .where(LearningRecord.user_id == user_id)
        .order_by(LearningRecord.updated_at.desc(), LearningRecord.id.desc())
    ).all()
    record_rows = [
        (record, course)
        for record, course in all_record_rows
        if _course_can_enter_learning_queries(db, course)
    ]
    has_rejected, has_eligible = _quality_course_availability(db, user_id=user_id)
    if has_rejected and not has_eligible:
        result = _empty_evidence_based_report(
            profile=profile,
            blocked_reason="课程审核未通过",
        )
        result["review_memory_summary"] = stage8_summary
        return result
    course_ids = list(dict.fromkeys(course.id for _, course in record_rows))

    test_submissions = _test_submissions_for_report(
        db,
        user_id=user_id,
        course_ids=course_ids,
    )
    practice_submissions = _practice_submissions_for_report(
        db,
        user_id=user_id,
        course_ids=course_ids,
    )
    feedback_rows = _feedback_for_report(db, user_id=user_id, course_ids=course_ids)
    learning_paths = _learning_paths_for_report(
        db,
        user_id=user_id,
        course_ids=course_ids,
    )
    courses = {course.id: course for _, course in record_rows}
    packages = _phase4_packages_for_report(db, courses=courses)
    assessment_storage = _assessment_storage_for_report(
        db,
        course_ids=course_ids,
    )
    practice_storage = _practice_storage_for_report(db, course_ids=course_ids)

    result = _evidence_based_report(
        profile=profile,
        record_rows=record_rows,
        test_submissions=test_submissions,
        practice_submissions=practice_submissions,
        feedback_rows=feedback_rows,
        learning_paths=learning_paths,
        packages=packages,
        assessment_storage=assessment_storage,
        practice_storage=practice_storage,
    )
    result["review_memory_summary"] = stage8_summary
    return result


def submit_test_answers(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    user_course = _require_user_course(db, user_id=user_id, course_id=course_id)
    course = db.get(Course, course_id)
    if course is not None:
        _ensure_course_can_track_learning(
            db,
            course=course,
            user_id=user_id,
            preview_message="预览版课程不能提交正式测评",
            rejected_message="课程质量审核未通过，不建议直接测评",
        )
    test_items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course_id)
        .order_by(CourseTestItem.id)
    ).all()
    if not test_items:
        raise AppException(code=404, message="course test items not found")

    answer_by_item_id = {
        int(answer["item_id"]): str(answer["answer"]).strip() for answer in answers
    }
    total_points = sum(item.score or 0 for item in test_items) or len(test_items)
    earned_points = 0
    correct_count = 0
    wrong_items: list[dict[str, Any]] = []
    weak_points: list[str] = []
    phase4_item_storage = _phase4_assessment_storage(test_items)
    mastery_item_results: list[tuple[CourseTestItem, bool, bool]] = []

    for item in test_items:
        submitted_answer = answer_by_item_id.get(item.id, "")
        is_correct = _is_correct_answer(item, submitted_answer)
        mastery_item_results.append((item, is_correct, item.id in answer_by_item_id))
        if is_correct:
            earned_points += item.score or 1
            correct_count += 1
        else:
            wrong_item = {
                "item_id": item.id,
                "question": item.question,
                "answer": submitted_answer,
                "correct_answer": item.answer,
            }
            if phase4_item_storage is not None:
                item_storage = phase4_item_storage[item.id]
                wrong_item["knowledge_tags"] = list(item_storage.knowledge_tags)
                weak_points.extend(item_storage.knowledge_tags)
            else:
                weak_points.extend(_string_list(item.knowledge_tags))
            wrong_items.append(wrong_item)

    score = Decimal(str(round(earned_points / total_points * 100, 2)))
    correct_rate = Decimal(str(round(correct_count / len(test_items), 4)))
    normalized_weak_points = list(dict.fromkeys(weak_points))

    stored_answers: dict[str, Any] = {"items": answers}
    stored_wrong_items: Any = wrong_items
    stored_weak_points: Any = normalized_weak_points
    if phase4_item_storage is not None:
        stored_answers = RagTestSubmissionAnswersStorage(
            items=answers
        ).model_dump(mode="json")
        stored_wrong_items = RagWrongItemsStorage(
            items=wrong_items
        ).model_dump(mode="json")
        stored_weak_points = RagWeakPointsStorage(
            knowledge_tags=normalized_weak_points
        ).model_dump(mode="json")

    submission = TestSubmission(
        user_id=user_id,
        course_id=course_id,
        answers=stored_answers,
        score=score,
        correct_rate=correct_rate,
        wrong_items=stored_wrong_items,
        weak_points=stored_weak_points,
    )
    db.add(submission)
    db.flush()

    assessment_truths = record_assessment_submission(
        db,
        user_id=user_id,
        course_id=course_id,
        submission=submission,
        item_results=mastery_item_results,
        data_scope="formal",
    )
    for truth in assessment_truths:
        if truth.course_test_item_id is None or truth.is_correct is None:
            continue
        _materialize_stage8_memory_truth(
            db,
            user_id=user_id,
            course_id=course_id,
            truth=truth,
            fact_key=f"assessment_outcome:item:{truth.course_test_item_id}",
            value_code="correct" if truth.is_correct else "incorrect",
        )
    replay_mastery_projection(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope="formal",
    )

    _upsert_learning_record(
        db,
        user_id=user_id,
        course_id=course_id,
        progress=user_course.progress,
        current_slide_no=user_course.current_slide_no,
        completion_status=_record_status_from_course_status(user_course.status),
        test_score=score,
        weak_points=stored_weak_points,
    )
    apply_feedback_decision(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="test_submission",
        signals={
            "score": score,
            "correct_rate": correct_rate,
            "weak_points": normalized_weak_points,
            "progress": user_course.progress,
            "test_submission_id": submission.id,
        },
    )
    db.commit()
    db.refresh(submission)

    return {
        "submission_id": submission.id,
        "score": float(score),
        "correct_rate": float(correct_rate),
        "weak_points": normalized_weak_points,
        "next_recommendation": _recommendation_text(
            weak_points=normalized_weak_points,
            progress=_decimal_to_float(user_course.progress),
        ),
    }


def submit_practice(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    practice_guide_id: int,
    completion_status: str,
    submission_text: str | None,
) -> None:
    user_course = _require_user_course(db, user_id=user_id, course_id=course_id)
    course = db.get(Course, course_id)
    if course is not None:
        _ensure_course_can_track_learning(
            db,
            course=course,
            user_id=user_id,
            preview_message="预览版课程不能提交正式实操记录",
            rejected_message="课程质量审核未通过，不建议直接提交实操",
        )
    guide = db.get(PracticeGuide, practice_guide_id)
    if guide is None or guide.course_id != course_id:
        raise AppException(code=404, message="practice guide not found")

    submission = PracticeSubmission(
        user_id=user_id,
        course_id=course_id,
        practice_guide_id=practice_guide_id,
        completion_status=completion_status,
        submission_text=submission_text,
    )
    db.add(submission)
    db.flush()
    practice_truth = record_non_assessment_observation(
        db,
        user_id=user_id,
        course_id=course_id,
        event_kind="practice",
        source_entity_type="practice_submission",
        source_entity_id=str(submission.id),
        data_scope="formal",
    )
    _materialize_stage8_memory_truth(
        db,
        user_id=user_id,
        course_id=course_id,
        truth=practice_truth,
        fact_key=f"practice_completion:guide:{practice_guide_id}",
        value_code=completion_status,
    )
    replay_mastery_projection(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope="formal",
    )

    record_status = _record_status_from_course_status(user_course.status)
    if completion_status in {"in_progress", "completed"} and record_status == "not_started":
        record_status = "learning"

    _upsert_learning_record(
        db,
        user_id=user_id,
        course_id=course_id,
        progress=user_course.progress,
        current_slide_no=user_course.current_slide_no,
        completion_status=record_status,
    )
    apply_feedback_decision(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="practice_submission",
        signals={
            "completion_status": completion_status,
            "progress": user_course.progress,
            "practice_submission_id": submission.id,
        },
    )
    db.commit()


def submit_feedback(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    difficulty_feedback: str,
    content_rating: int,
    usefulness_rating: int,
    feedback_text: str | None,
) -> dict[str, Any]:
    _require_user_course(db, user_id=user_id, course_id=course_id)
    feedback = UserFeedback(
        user_id=user_id,
        course_id=course_id,
        difficulty_feedback=difficulty_feedback,
        content_rating=content_rating,
        usefulness_rating=usefulness_rating,
        feedback_text=feedback_text,
    )
    db.add(feedback)
    db.flush()
    feedback_truth = record_non_assessment_observation(
        db,
        user_id=user_id,
        course_id=course_id,
        event_kind="feedback",
        source_entity_type="user_feedback",
        source_entity_id=str(feedback.id),
        data_scope="formal",
    )
    _materialize_stage8_memory_truth(
        db,
        user_id=user_id,
        course_id=course_id,
        truth=feedback_truth,
        fact_key="difficulty_feedback",
        value_code=difficulty_feedback,
    )
    replay_mastery_projection(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope="formal",
    )
    decision_result = apply_feedback_decision(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="user_feedback",
        signals={
            "difficulty_feedback": difficulty_feedback,
            "content_rating": content_rating,
            "usefulness_rating": usefulness_rating,
            "user_feedback_id": feedback.id,
        },
    )
    db.commit()
    return _feedback_decision_receipt(decision_result)


def _feedback_decision_receipt(decision_result: dict[str, Any]) -> dict[str, Any]:
    """Expose only persisted decision facts after a feedback write.

    A subjective feedback row is evidence of the learner's observation, but it
    is not canonical knowledge evidence.  Therefore it cannot create a formal
    recommendation or silently rewrite profile/path/report projections.
    """

    event_ids = [
        int(event_id)
        for event_id in decision_result.get("event_ids", [])
        if isinstance(event_id, int)
    ]
    recommendation_id = decision_result.get("recommendation_id")
    if not isinstance(recommendation_id, int):
        recommendation_id = None
    observation_status = str(decision_result.get("status") or "unverified")
    has_canonical_recommendation = recommendation_id is not None
    return {
        "event_ids": event_ids,
        "observation_status": observation_status,
        "profile_projection_changed": False,
        "recommendation_id": recommendation_id,
        "recommendation_status": "pending" if has_canonical_recommendation else "not_created",
        "knowledge_status": "grounded" if has_canonical_recommendation else "knowledge_insufficient",
        "next_page": (
            f"/recommendations?recommendation_id={recommendation_id}"
            if has_canonical_recommendation
            else "/recommendations"
        ),
    }


def get_next_recommendation(db: Session, *, user_id: int) -> dict[str, Any]:
    if _has_complete_stage_tables(db, _REVIEW_SCHEDULER_TABLES):
        review_summary = get_review_summary_readonly(
            db,
            user_id=user_id,
            data_scope="formal",
            as_of=_now(),
        )
        candidate = next(
            (
                item
                for item in review_summary["candidates"]
                if item["state"] in {"overdue", "due"}
            ),
            None,
        )
        if candidate is not None:
            course = db.get(Course, candidate["course_id"])
            course_title = course.title if course is not None else f"课程 {candidate['course_id']}"
            state_label = "已逾期" if candidate["state"] == "overdue" else "今日到期"
            due_at = candidate["next_due_at"]
            due_text = due_at.isoformat() if isinstance(due_at, datetime) else str(due_at)
            return {
                "recommendation_type": "review",
                "title": f"{state_label}：复习《{course_title}》",
                "reason": (
                    f"该复习候选由冻结的 FSRS 默认参数在 UTC {due_text} 派生；"
                    "它不改写知识点掌握状态。"
                ),
                "suggested_action": "前往“复习与记忆”完成服务器判分的复习 Session。",
            }
    return legacy_next_recommendation(db, user_id=user_id)


def _has_complete_stage_tables(db: Session, table_names: tuple[str, ...]) -> bool:
    """Check this transaction's connection, never a separate Engine handle."""

    inspector = inspect(db.connection())
    return all(inspector.has_table(table_name) for table_name in table_names)


def _empty_stage8_review_summary(*, as_of: datetime) -> dict[str, Any]:
    return {
        "contract_version": "review.summary.v1",
        "data_scope": "formal",
        "as_of": as_of,
        "catalog_status": "not_materialized",
        "summary": {key: 0 for key in ("overdue", "due", "upcoming", "blocked")},
        "candidates": [],
    }


def _empty_stage8_memory_summary() -> dict[str, Any]:
    return {
        "facts": [],
        "conflicts": [],
        "expired_fact_count": 0,
        "invalidated_fact_count": 0,
        "consents": [
            {
                "purpose": "scene_learning_memory",
                "decision": "withdrawn",
                "occurred_at": None,
                "active": False,
            },
            {
                "purpose": "cross_scene_personalization",
                "decision": "withdrawn",
                "occurred_at": None,
                "active": False,
            },
        ],
    }


def _stage8_readonly_summary(db: Session, *, user_id: int) -> dict[str, Any]:
    """Add Stage 8 context to reports without materialising cards or facts.

    The formal scope is intentionally queried on its own.  A missing formal
    projection remains empty and is never represented by Demo evidence.
    """

    as_of = _now()
    review = (
        get_review_summary_readonly(
            db,
            user_id=user_id,
            data_scope="formal",
            as_of=as_of,
        )
        if _has_complete_stage_tables(db, _REVIEW_SCHEDULER_TABLES)
        else _empty_stage8_review_summary(as_of=as_of)
    )
    memory = (
        get_memory_read(
            db,
            user_id=user_id,
            data_scope="formal",
            as_of=as_of,
        )
        if _has_complete_stage_tables(db, _EVIDENCE_MEMORY_TABLES)
        else _empty_stage8_memory_summary()
    )
    return {
        "as_of": as_of,
        "data_scope": "formal",
        "review": {
            "catalog_status": review["catalog_status"],
            "summary": review["summary"],
            "candidate_count": len(review["candidates"]),
            "parameter_status": "default_unoptimized",
        },
        "memory": {
            "active_fact_count": len(memory["facts"]),
            "conflict_count": len(memory["conflicts"]),
            "expired_fact_count": memory["expired_fact_count"],
            "invalidated_fact_count": memory["invalidated_fact_count"],
            "consents": memory["consents"],
        },
    }


def _materialize_stage8_memory_truth(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    truth: LearningEventTruth | None,
    fact_key: str,
    value_code: str,
) -> None:
    """Optionally derive an L2 fact from an already-safe Stage 7 truth.

    This is intentionally a no-op without `scene_learning_memory` consent.
    The helper never passes source text, submitted answers, prompts, or Tutor
    content into Stage 8; the memory service keeps L1 as references only.
    """

    if truth is None or not _has_complete_stage_tables(db, _EVIDENCE_MEMORY_TABLES):
        return
    materialized = materialize_memory_fact_from_truth(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope=truth.data_scope,
        learning_event_truth_id=truth.id,
        fact_key=fact_key,
        value_code=value_code,
        provenance_type="observed",
        occurred_at=truth.occurred_at,
    )
    if materialized is not None:
        rebuild_cross_scene_memory(
            db,
            user_id=user_id,
            data_scope=truth.data_scope,
            as_of=truth.occurred_at,
        )


def _latest_path_recommendation(
    db: Session,
    *,
    user_id: int,
) -> dict[str, str] | None:
    rows = db.execute(
        select(LearningPath, Course)
        .join(Course, Course.id == LearningPath.course_id)
        .where(LearningPath.user_id == user_id)
        .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
    ).all()
    row = next(
        (
            current
            for current in rows
            if _course_can_enter_learning_queries(db, current[1])
        ),
        None,
    )
    if row is None:
        return None

    path, course = row
    recommendation = str(path.next_recommendation or "").strip()
    if not recommendation:
        return None
    if "不会自动改写课程" not in recommendation and "系统只更新画像" not in recommendation:
        return None
    recommendation_type = (
        "practice"
        if any(keyword in recommendation for keyword in ("补强", "练习", "实操", "薄弱"))
        else "course"
    )
    return {
        "recommendation_type": recommendation_type,
        "title": f"调整《{course.title}》下一步学习",
        "reason": recommendation,
        "suggested_action": "按学习路径建议完成下一步；系统只更新画像与推荐，不会自动改写课程。",
    }


def _test_submissions_for_report(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> list[TestSubmission]:
    if not course_ids:
        return []
    return list(
        db.scalars(
            select(TestSubmission)
            .where(
                TestSubmission.user_id == user_id,
                TestSubmission.course_id.in_(course_ids),
            )
            .order_by(TestSubmission.submitted_at.desc(), TestSubmission.id.desc())
        ).all()
    )


def _practice_submissions_for_report(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> list[PracticeSubmission]:
    if not course_ids:
        return []
    return list(
        db.scalars(
            select(PracticeSubmission)
            .where(
                PracticeSubmission.user_id == user_id,
                PracticeSubmission.course_id.in_(course_ids),
            )
            .order_by(PracticeSubmission.updated_at.desc(), PracticeSubmission.id.desc())
        ).all()
    )


def _feedback_for_report(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> list[UserFeedback]:
    if not course_ids:
        return []
    return list(
        db.scalars(
            select(UserFeedback)
            .where(
                UserFeedback.user_id == user_id,
                UserFeedback.course_id.in_(course_ids),
            )
            .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
        ).all()
    )


def _learning_paths_for_report(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> list[LearningPath]:
    if not course_ids:
        return []
    return list(
        db.scalars(
            select(LearningPath)
            .where(
                LearningPath.user_id == user_id,
                LearningPath.course_id.in_(course_ids),
            )
            .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
        ).all()
    )


def _empty_evidence_based_report(
    *,
    profile: LearnerProfile | None,
    blocked_reason: str | None = None,
) -> dict[str, Any]:
    unmeasured_items = (
        [blocked_reason]
        if blocked_reason
        else ["测试表现", "难度适配", "学习内容覆盖", "课程资源标签"]
    )
    next_action = (
        "等待课程通过质量审核后，再开始正式学习与测评。"
        if blocked_reason
        else "先开始一门正式课程，并完成至少一次测评或反馈。"
    )
    report = RagLearningReport(
        learner_segment=resolve_rag_learner_segment(profile),
        resource_source="rule_fallback",
        data_sufficiency="insufficient",
        measurement_status="not_measured",
        weak_points=[],
        difficulty_fit=RagDifficultyFit(status="not_measured", evidence=[]),
        course_tag_coverage=RagTagCoverage(
            covered_tags=[],
            unobserved_tags=[],
        ),
        learning_content_coverage=RagTagCoverage(
            covered_tags=[],
            unobserved_tags=[],
        ),
        next_actions=[next_action],
        supporting_data=RagReportSupportingData(
            studied_courses=0,
            completed_nodes=0,
            answered_items=0,
            test_submissions=0,
            practice_submissions=0,
            feedback_count=0,
        ),
        unmeasured_items=unmeasured_items,
    ).model_dump(mode="json")
    return {
        **report,
        "summary": {
            "studied_courses": 0,
            "average_progress": 0,
            "average_score": 0,
            "total_learning_minutes": 0,
            "practice_submissions": 0,
            "completed_practices": 0,
            "practice_completion_rate": 0,
            "latest_feedback": "",
        },
        "knowledge_gaps": [],
        "difficulty_curve": [],
        "path_graph": {"nodes": [], "edges": []},
        "recommendation_explanation": {
            "reason": (
                "课程审核未通过，当前没有可用于形成学习结论的数据。"
                if blocked_reason
                else "尚无正式学习记录，当前不形成学习结论。"
            ),
            "suggested_action": "" if blocked_reason else next_action,
            "evidence": [],
        },
        "data_sources": [],
    }


def _phase4_packages_for_report(
    db: Session,
    *,
    courses: dict[int, Course],
) -> dict[int, Any]:
    packages: dict[int, Any] = {}
    for course_id, course in courses.items():
        try:
            package = load_personalized_rag_package(db, course=course)
        except PersonalizedRagStorageError:
            continue
        if package is not None:
            packages[course_id] = package
    return packages


def _assessment_storage_for_report(
    db: Session,
    *,
    course_ids: list[int],
) -> dict[int, tuple[int, RagAssessmentItemStorage]]:
    if not course_ids:
        return {}
    rows = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id.in_(course_ids))
        .order_by(CourseTestItem.id)
    ).all()
    result: dict[int, tuple[int, RagAssessmentItemStorage]] = {}
    for row in rows:
        raw = row.knowledge_tags
        if not _is_phase4_storage(raw):
            continue
        result[row.id] = (
            row.course_id,
            RagAssessmentItemStorage.model_validate(raw),
        )
    return result


def _practice_storage_for_report(
    db: Session,
    *,
    course_ids: list[int],
) -> dict[int, tuple[int, RagPracticeStepsStorage]]:
    if not course_ids:
        return {}
    rows = db.scalars(
        select(PracticeGuide)
        .where(PracticeGuide.course_id.in_(course_ids))
        .order_by(PracticeGuide.id)
    ).all()
    result: dict[int, tuple[int, RagPracticeStepsStorage]] = {}
    for row in rows:
        if not _is_phase4_storage(row.steps):
            continue
        result[row.id] = (
            row.course_id,
            RagPracticeStepsStorage.model_validate(row.steps),
        )
    return result


def _evidence_based_report(
    *,
    profile: LearnerProfile | None,
    record_rows: list[tuple[LearningRecord, Course]],
    test_submissions: list[TestSubmission],
    practice_submissions: list[PracticeSubmission],
    feedback_rows: list[UserFeedback],
    learning_paths: list[LearningPath],
    packages: dict[int, Any],
    assessment_storage: dict[int, tuple[int, RagAssessmentItemStorage]],
    practice_storage: dict[int, tuple[int, RagPracticeStepsStorage]],
) -> dict[str, Any]:
    records_by_course = {record.course_id: record for record, _ in record_rows}
    completed_path_nodes = _completed_path_nodes_for_report(
        learning_paths=learning_paths,
        records_by_course=records_by_course,
    )
    weak_points = _evidence_based_weak_points(
        test_submissions=test_submissions,
        assessment_storage=assessment_storage,
    )
    difficulty_fit = _evidence_based_difficulty_fit(
        feedback_rows=feedback_rows,
        test_submissions=test_submissions,
    )
    answered_items = sum(
        len(_submitted_answer_items(submission.answers))
        for submission in test_submissions
    )
    supporting_data = RagReportSupportingData(
        studied_courses=len(records_by_course),
        completed_nodes=len(completed_path_nodes),
        answered_items=answered_items,
        test_submissions=len(test_submissions),
        practice_submissions=len(practice_submissions),
        feedback_count=len(feedback_rows),
    )
    course_tags = {
        tag
        for package in packages.values()
        for tag in package.course_structure_tags()
    }
    learning_tags = _learning_content_tags_for_report(
        test_submissions=test_submissions,
        practice_submissions=practice_submissions,
        completed_path_nodes=completed_path_nodes,
        assessment_storage=assessment_storage,
        practice_storage=practice_storage,
    )
    has_formal_signal = _has_formal_learning_signal(
        records=list(records_by_course.values()),
        test_submissions=test_submissions,
        practice_submissions=practice_submissions,
        feedback_rows=feedback_rows,
        completed_node_count=len(completed_path_nodes),
    )
    if not has_formal_signal:
        measurement_status = "not_measured"
    elif answered_items > 0 and difficulty_fit.status != "not_measured":
        measurement_status = "measured"
    else:
        measurement_status = "partially_measured"

    unmeasured_items: list[str] = []
    if answered_items == 0:
        unmeasured_items.append("测试表现")
    if difficulty_fit.status == "not_measured":
        unmeasured_items.append("难度适配")
    if not learning_tags:
        unmeasured_items.append("学习内容覆盖")
    if not course_tags:
        unmeasured_items.append("课程资源标签")

    next_actions = _evidence_based_next_actions(
        measurement_status=measurement_status,
        weak_points=weak_points,
        difficulty_fit=difficulty_fit,
    )
    learner_segment = resolve_rag_learner_segment(profile)
    if assessment_storage:
        learner_segment = next(iter(assessment_storage.values()))[1].learner_segment
    report = RagLearningReport(
        learner_segment=learner_segment,
        resource_source="rule_fallback",
        data_sufficiency=(
            "sufficient"
            if measurement_status == "measured"
            else "partial"
            if measurement_status == "partially_measured"
            else "insufficient"
        ),
        measurement_status=measurement_status,
        weak_points=weak_points,
        difficulty_fit=difficulty_fit,
        course_tag_coverage=RagTagCoverage(
            covered_tags=sorted(course_tags),
            unobserved_tags=[],
        ),
        learning_content_coverage=RagTagCoverage(
            covered_tags=sorted(learning_tags),
            unobserved_tags=sorted(course_tags - learning_tags),
        ),
        next_actions=next_actions,
        supporting_data=supporting_data,
        unmeasured_items=unmeasured_items,
    ).model_dump(mode="json")
    latest_path = learning_paths[0] if learning_paths else None
    direct_evidence = [
        *(item.finding for item in weak_points),
        *difficulty_fit.evidence,
    ]
    return {
        **report,
        "summary": _report_summary(
            profile=profile,
            record_rows=record_rows,
            test_submissions=test_submissions,
            practice_submissions=practice_submissions,
            feedback_rows=feedback_rows,
        ),
        "knowledge_gaps": [],
        "difficulty_curve": [],
        "path_graph": _report_path_graph(latest_path=latest_path),
        "recommendation_explanation": {
            "reason": (
                direct_evidence[0]
                if direct_evidence
                else "当前记录未形成可追溯的薄弱点或难度结论。"
            ),
            "suggested_action": next_actions[0],
            "evidence": direct_evidence[:12],
        },
        "data_sources": _direct_report_data_sources(
            record_rows=record_rows,
            test_submissions=test_submissions,
            practice_submissions=practice_submissions,
            feedback_rows=feedback_rows,
            learning_paths=learning_paths,
            has_persisted_resources=bool(packages),
        ),
    }


def _report_summary(
    *,
    profile: LearnerProfile | None,
    record_rows: list[tuple[LearningRecord, Course]],
    test_submissions: list[TestSubmission],
    practice_submissions: list[PracticeSubmission],
    feedback_rows: list[UserFeedback],
) -> dict[str, Any]:
    del profile
    records = [record for record, _ in record_rows]
    progress_values = [_decimal_to_float(record.progress) for record in records]
    record_scores = [
        _decimal_to_float(record.test_score)
        for record in records
        if record.test_score is not None
    ]
    submission_scores = [
        _decimal_to_float(submission.score)
        for submission in test_submissions
        if submission.score is not None
    ]
    score_values = record_scores or submission_scores
    completed_practices = [
        submission
        for submission in practice_submissions
        if submission.completion_status == "completed"
    ]
    latest_feedback = feedback_rows[0] if feedback_rows else None
    return {
        "studied_courses": len({record.course_id for record in records}),
        "average_progress": _rounded_average(progress_values),
        "average_score": _rounded_average(score_values),
        "total_learning_minutes": int(
            sum(record.learning_time_seconds or 0 for record in records) / 60
        ),
        "practice_submissions": len(practice_submissions),
        "completed_practices": len(completed_practices),
        "practice_completion_rate": _ratio_percent(
            len(completed_practices),
            len(practice_submissions),
        ),
        "latest_feedback": latest_feedback.feedback_text if latest_feedback else "",
    }


def _completed_path_nodes_for_report(
    *,
    learning_paths: list[LearningPath],
    records_by_course: dict[int, LearningRecord],
) -> list[tuple[int, Any]]:
    completed: list[tuple[int, Any]] = []
    for path in learning_paths:
        raw_nodes = path.path_nodes
        if _is_phase4_storage(raw_nodes):
            storage = RagLearningPathStorage.model_validate(raw_nodes)
            nodes = list(storage.nodes)
            record = records_by_course.get(path.course_id)
            if record is not None and record.completion_status == "completed":
                completed.extend((path.course_id, node) for node in nodes)
                continue
            current_index = next(
                (
                    index
                    for index, node in enumerate(nodes)
                    if node.node_id == path.current_node
                ),
                0,
            )
            completed.extend(
                (path.course_id, node) for node in nodes[:current_index]
            )
            continue
        if isinstance(raw_nodes, list):
            completed.extend(
                (path.course_id, node)
                for node in raw_nodes
                if isinstance(node, dict) and node.get("status") == "completed"
            )
    return completed


def _evidence_based_weak_points(
    *,
    test_submissions: list[TestSubmission],
    assessment_storage: dict[int, tuple[int, RagAssessmentItemStorage]],
) -> list[RagReportWeakPoint]:
    evidence_by_tag: dict[str, dict[str, Any]] = {}
    for submission in test_submissions:
        stored_wrong_items = read_wrong_items(submission.wrong_items)
        if stored_wrong_items is None or not stored_wrong_items.is_phase4:
            continue
        for wrong_item in stored_wrong_items.items:
            item_id = int(wrong_item["item_id"])
            stored = assessment_storage.get(item_id)
            if stored is None or stored[0] != submission.course_id:
                continue
            item_storage = stored[1]
            for tag in item_storage.knowledge_tags:
                entry = evidence_by_tag.setdefault(
                    tag,
                    {
                        "count": 0,
                        "item_id": item_id,
                        "question": str(wrong_item["question"]),
                    },
                )
                entry["count"] += 1

    return [
        RagReportWeakPoint(
            knowledge_tag=tag,
            evidence_source="test_wrong_answer",
            evidence_count=int(entry["count"]),
            finding=(
                f"错题 {entry['item_id']}「{str(entry['question'])[:160]}」直接涉及"
                f"标签 {tag}，累计 {entry['count']} 道真实错题。"
            ),
            next_action=f"重新学习 {tag}，并完成一道同标签复测题。",
        )
        for tag, entry in sorted(evidence_by_tag.items())
    ][:12]


def _evidence_based_difficulty_fit(
    *,
    feedback_rows: list[UserFeedback],
    test_submissions: list[TestSubmission],
) -> RagDifficultyFit:
    feedback_statuses = {
        "too_easy": "too_easy",
        "matched": "matched",
        "suitable": "matched",
        "too_hard": "too_hard",
    }
    for feedback in feedback_rows:
        raw_status = str(feedback.difficulty_feedback or "").strip().lower()
        status = feedback_statuses.get(raw_status)
        if status is not None:
            return RagDifficultyFit(
                status=status,
                evidence=[
                    f"用户反馈 {feedback.id} 明确记录的难度结论为 {raw_status}。"
                ],
            )
    for submission in test_submissions:
        if submission.score is None:
            continue
        score = _decimal_to_float(submission.score)
        status = "too_hard" if score < 60 else "too_easy" if score >= 85 else "matched"
        return RagDifficultyFit(
            status=status,
            evidence=[
                f"测试提交 {submission.id} 的真实得分为 {score:g} 分，按规则判定为 {status}。"
            ],
        )
    return RagDifficultyFit(status="not_measured", evidence=[])


def _submitted_answer_items(value: Any) -> list[Any]:
    if _is_phase4_storage(value):
        return list(RagTestSubmissionAnswersStorage.model_validate(value).items)
    if not isinstance(value, dict):
        return []
    items = value.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _learning_content_tags_for_report(
    *,
    test_submissions: list[TestSubmission],
    practice_submissions: list[PracticeSubmission],
    completed_path_nodes: list[tuple[int, Any]],
    assessment_storage: dict[int, tuple[int, RagAssessmentItemStorage]],
    practice_storage: dict[int, tuple[int, RagPracticeStepsStorage]],
) -> set[str]:
    tags: set[str] = set()
    for submission in test_submissions:
        for answer in _submitted_answer_items(submission.answers):
            item_id = (
                answer.item_id
                if hasattr(answer, "item_id")
                else int(answer.get("item_id") or 0)
            )
            stored = assessment_storage.get(item_id)
            if stored is not None and stored[0] == submission.course_id:
                tags.update(stored[1].knowledge_tags)
    for submission in practice_submissions:
        if submission.completion_status != "completed":
            continue
        stored = practice_storage.get(submission.practice_guide_id)
        if stored is not None and stored[0] == submission.course_id:
            tags.update(stored[1].knowledge_tags)
    for _, node in completed_path_nodes:
        if hasattr(node, "knowledge_tags"):
            tags.update(node.knowledge_tags)
    return tags


def _has_formal_learning_signal(
    *,
    records: list[LearningRecord],
    test_submissions: list[TestSubmission],
    practice_submissions: list[PracticeSubmission],
    feedback_rows: list[UserFeedback],
    completed_node_count: int,
) -> bool:
    has_record_signal = any(
        _decimal_to_float(record.progress) > 0
        or bool(record.learning_time_seconds)
        or record.test_score is not None
        or record.completion_status == "completed"
        for record in records
    )
    return bool(
        has_record_signal
        or test_submissions
        or practice_submissions
        or feedback_rows
        or completed_node_count
    )


def _evidence_based_next_actions(
    *,
    measurement_status: str,
    weak_points: list[RagReportWeakPoint],
    difficulty_fit: RagDifficultyFit,
) -> list[str]:
    actions = [item.next_action for item in weak_points[:3]]
    if difficulty_fit.status == "too_hard":
        actions.append("下一项学习先降低一个难度层级，再提交复测结果。")
    elif difficulty_fit.status == "too_easy":
        actions.append("下一项学习可提高一个难度层级，并继续记录测试结果。")
    if not actions:
        actions.append(
            "先完成一次正式测评或难度反馈，再生成有依据的学习建议。"
            if measurement_status == "not_measured"
            else "继续完成当前学习路径，并保留下一次测试与练习记录。"
        )
    return list(dict.fromkeys(actions))[:8]


def _direct_report_data_sources(
    *,
    record_rows: list[tuple[LearningRecord, Course]],
    test_submissions: list[TestSubmission],
    practice_submissions: list[PracticeSubmission],
    feedback_rows: list[UserFeedback],
    learning_paths: list[LearningPath],
    has_persisted_resources: bool,
) -> list[str]:
    sources: list[str] = []
    if record_rows:
        sources.append("learning_record")
    if test_submissions:
        sources.append("test_submission")
    if practice_submissions:
        sources.append("practice_submission")
    if feedback_rows:
        sources.append("user_feedback")
    if learning_paths:
        sources.append("learning_path")
    if has_persisted_resources:
        sources.append("persisted_resource_tags")
    return sources


def _is_phase4_storage(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("contract_version") == "phase4.rag.v1"
    )


def _stored_weak_points(value: Any) -> list[str]:
    if _is_phase4_storage(value):
        return list(RagWeakPointsStorage.model_validate(value).knowledge_tags)
    return _string_list(value)


def _phase4_assessment_storage(
    test_items: list[CourseTestItem],
) -> dict[int, RagAssessmentItemStorage] | None:
    versioned_items = [
        item for item in test_items if _is_phase4_storage(item.knowledge_tags)
    ]
    if not versioned_items:
        return None
    if len(versioned_items) != len(test_items):
        raise ValueError("Phase 4 assessment storage is inconsistent")
    return {
        item.id: RagAssessmentItemStorage.model_validate(item.knowledge_tags)
        for item in versioned_items
    }


def _report_path_graph(*, latest_path: LearningPath | None) -> dict[str, Any]:
    if latest_path is None:
        return {
            "nodes": [],
            "edges": [],
            "current_node": "",
            "next_recommendation": "",
        }

    raw_nodes = latest_path.path_nodes or []
    if _is_phase4_storage(raw_nodes):
        storage = RagLearningPathStorage.model_validate(raw_nodes)
        current_index = next(
            (
                index
                for index, node in enumerate(storage.nodes)
                if node.node_id == latest_path.current_node
            ),
            -1,
        )
        sorted_nodes = [
            {
                "id": node.node_id,
                "order": index,
                "title": node.title,
                "status": (
                    "completed"
                    if current_index >= 0 and index - 1 < current_index
                    else "current"
                    if index - 1 == current_index
                    else "pending"
                ),
                "description": node.goal,
            }
            for index, node in enumerate(storage.nodes, start=1)
        ]
    else:
        sorted_nodes = sorted(
            [node for node in raw_nodes if isinstance(node, dict)],
            key=lambda node: int(node.get("order") or 0),
        )
    nodes: list[dict[str, Any]] = []
    for index, node in enumerate(sorted_nodes, start=1):
        node_id = str(node.get("id") or node.get("node_id") or f"path-node-{index}")
        nodes.append(
            {
                "id": node_id,
                "order": int(node.get("order") or index),
                "title": str(node.get("title") or f"学习阶段 {index}"),
                "status": _path_status_for_report(str(node.get("status") or "pending")),
                "description": str(node.get("description") or node.get("goal") or ""),
            }
        )

    edges = [
        {
            "source": nodes[index]["id"],
            "target": nodes[index + 1]["id"],
            "label": "下一阶段",
        }
        for index in range(len(nodes) - 1)
    ]

    return {
        "nodes": nodes,
        "edges": edges,
        "current_node": latest_path.current_node or "",
        "next_recommendation": latest_path.next_recommendation or "",
    }


def _rounded_average(values: list[float]) -> int:
    if not values:
        return 0
    return _rounded_number(sum(values) / len(values))


def _rounded_number(value: float) -> int:
    return int(round(value))


def _ratio_percent(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        return 0
    return _rounded_number(numerator / denominator * 100)


def _path_status_for_report(status: str) -> str:
    if status in {"completed", "current", "next", "pending"}:
        return status
    if status in {"learning", "in_progress"}:
        return "current"
    return "pending"


def _get_joinable_course(db: Session, *, course_id: int, user_id: int) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise AppException(code=404, message="course not found")
    if course.status != "published" and course.user_id != user_id:
        raise AppException(code=403, message="course access denied")
    return course


def _require_user_course(db: Session, *, user_id: int, course_id: int) -> UserCourse:
    user_course = _get_user_course(db, user_id=user_id, course_id=course_id)
    if user_course is None:
        raise AppException(code=404, message="user course not found")
    return user_course


def _get_user_course(
    db: Session,
    *,
    user_id: int,
    course_id: int,
) -> UserCourse | None:
    return db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )


def _upsert_learning_record(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    progress: Decimal | None,
    current_slide_no: int | None,
    completion_status: str,
    test_score: Decimal | None = None,
    weak_points: list[str] | dict[str, Any] | None = None,
    completed_at: datetime | None = None,
) -> LearningRecord:
    record = db.scalar(
        select(LearningRecord)
        .where(
            LearningRecord.user_id == user_id,
            LearningRecord.course_id == course_id,
        )
        .order_by(LearningRecord.id.desc())
    )
    if record is None:
        record = LearningRecord(
            user_id=user_id,
            course_id=course_id,
            learning_time_seconds=0,
            completion_status=completion_status,
        )
        db.add(record)

    record.progress = progress
    record.current_slide_no = current_slide_no
    record.completion_status = completion_status
    if test_score is not None:
        record.test_score = test_score
    if weak_points is not None:
        record.weak_points = (
            RagWeakPointsStorage.model_validate(weak_points).model_dump(mode="json")
            if _is_phase4_storage(weak_points)
            else weak_points
        )
    if completed_at is not None:
        record.completed_at = completed_at
    record.updated_at = _now()
    return record


def _my_course_response(db: Session, user_course: UserCourse, course: Course) -> dict[str, Any]:
    metadata = _course_metadata(db, course)
    quality = _quality_gate_for_course(db, course=course, metadata=metadata)
    return {
        "course_id": course.id,
        "title": course.title,
        "domain": course.domain,
        "topic": course.topic or "",
        "difficulty": course.difficulty or "",
        "summary": course.summary or "",
        "status": user_course.status,
        "progress": _decimal_to_float(user_course.progress),
        "current_slide_no": user_course.current_slide_no,
        "updated_at": _datetime_to_iso(user_course.updated_at),
        "generation_mode": metadata["generation_mode"],
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "formal_course_id": metadata["formal_course_id"],
        "can_generate_full": quality["can_generate_full"],
        "review_status": course.review_status or "pending",
        "quality_status": quality["quality_status"],
        "quality_risk_level": quality["quality_risk_level"],
        "quality_message": quality["quality_message"],
        "can_start_learning": quality["can_start_learning"],
        "generation_source": generation_source_for_course(db, course),
    }


def _learning_record_response(
    record: LearningRecord,
    course: Course,
    *,
    practice_status: str | None = None,
    feedback_text: str | None = None,
) -> dict[str, Any]:
    weak_points = _stored_weak_points(record.weak_points)
    progress = _decimal_to_float(record.progress)

    return {
        "record_id": record.id,
        "course_id": course.id,
        "course_title": course.title,
        "domain": course.domain,
        "learning_time": int((record.learning_time_seconds or 0) / 60),
        "completion_status": _learning_record_status_for_frontend(
            record.completion_status
        ),
        "progress": _decimal_to_float(record.progress),
        "test_score": _decimal_to_float(record.test_score)
        if record.test_score is not None
        else None,
        "practice_status": _practice_status_for_frontend(practice_status),
        "weak_points": weak_points,
        "feedback": feedback_text,
        "system_suggestion": _recommendation_text(
            weak_points=weak_points,
            progress=progress,
        ),
        "created_at": _datetime_to_iso(record.created_at),
        "updated_at": _datetime_to_iso(record.updated_at),
    }


def _latest_practice_status_by_course(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> dict[int, str]:
    if not course_ids:
        return {}

    submissions = db.scalars(
        select(PracticeSubmission)
        .where(
            PracticeSubmission.user_id == user_id,
            PracticeSubmission.course_id.in_(course_ids),
        )
        .order_by(
            PracticeSubmission.course_id,
            PracticeSubmission.updated_at.desc(),
            PracticeSubmission.id.desc(),
        )
    ).all()

    latest_by_course: dict[int, str] = {}
    for submission in submissions:
        latest_by_course.setdefault(
            submission.course_id,
            _practice_status_for_frontend(submission.completion_status),
        )

    return latest_by_course


def _latest_feedback_by_course(
    db: Session,
    *,
    user_id: int,
    course_ids: list[int],
) -> dict[int, str]:
    if not course_ids:
        return {}

    feedback_rows = db.scalars(
        select(UserFeedback)
        .where(
            UserFeedback.user_id == user_id,
            UserFeedback.course_id.in_(course_ids),
        )
        .order_by(
            UserFeedback.course_id,
            UserFeedback.created_at.desc(),
            UserFeedback.id.desc(),
        )
    ).all()

    latest_by_course: dict[int, str] = {}
    for feedback in feedback_rows:
        if feedback.course_id is not None and feedback.feedback_text:
            latest_by_course.setdefault(feedback.course_id, feedback.feedback_text)

    return latest_by_course


def _is_correct_answer(item: CourseTestItem, submitted_answer: str) -> bool:
    expected = str(item.answer or "").strip()
    if _normalize_answer(submitted_answer) == _normalize_answer(expected):
        return True

    if not isinstance(item.options, list):
        return False

    for option in item.options:
        if not isinstance(option, dict):
            continue
        label = str(option.get("label") or "").strip()
        text = str(option.get("text") or option.get("value") or "").strip()
        if _normalize_answer(label) == _normalize_answer(expected):
            return _normalize_answer(text) == _normalize_answer(submitted_answer)

    return False


def _normalize_answer(value: str) -> str:
    return value.strip().lower()


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _status_from_progress(progress: Decimal) -> str:
    if progress >= Decimal("100"):
        return "completed"
    if progress > Decimal("0"):
        return "learning"
    return "saved"


def _record_status_from_course_status(status: str) -> str:
    if status == "completed":
        return "completed"
    if status in {"learning", "archived"}:
        return "learning"
    return "not_started"


def _learning_record_status_for_frontend(status: str) -> str:
    if status == "completed":
        return "completed"
    if status in {"learning", "in_progress"}:
        return "in_progress"
    return "not_started"


def _practice_status_for_frontend(status: str | None) -> str:
    if status == "completed":
        return "completed"
    if status in {"in_progress", "learning", "partial"}:
        return "in_progress"
    return "not_started"


def _recommendation_text(*, weak_points: list[str], progress: float) -> str:
    if weak_points:
        return f"优先复习 {weak_points[0]}，再完成一次针对性实操。"
    if progress < 100:
        return "继续完成课程课件和实操任务。"
    return "进入下一门进阶课程。"


def _course_status_label(status: str) -> str:
    label_map = {
        "saved": "已保存",
        "learning": "学习中",
        "completed": "已完成",
        "archived": "已归档",
    }
    return label_map.get(status, status)


def _course_metadata(db: Session, course: Course) -> dict[str, Any]:
    task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else None
    return metadata_from_course(course, task)


def _ensure_course_can_track_learning(
    db: Session,
    *,
    course: Course,
    user_id: int,
    preview_message: str,
    rejected_message: str,
) -> None:
    metadata = _course_metadata(db, course)
    rejected_no_package = (
        str(course.review_status or "").strip().lower() == "rejected"
        and load_personalized_rag_package(db, course=course) is None
    )
    # 属主窄放宽：Early Publish 后质量审计会把课写回 rejected（mock 课无 Phase4 包），
    # preview 与 rejected-无包 这两类 400 是给"学习者"设的质量门槛，属主自己生成的课
    # 不应被锁死，否则会出现"自己刚生成的课自己翻不了页"。
    # Phase4 包被质量否决（ensure_phase4_course_can_learn）是显式拦截，对属主同样生效。
    if course.user_id == user_id and (metadata["is_preview"] or rejected_no_package):
        return
    if metadata["is_preview"]:
        raise AppException(code=400, message=preview_message)
    if rejected_no_package:
        raise AppException(code=400, message=rejected_message)
    ensure_phase4_course_can_learn(db, course=course)


def _quality_gate_for_course(
    db: Session,
    *,
    course: Course,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    review_status = str(course.review_status or "pending").strip().lower()
    if metadata["is_preview"]:
        status = review_status if review_status in PREVIEW_REVIEW_STATUSES else "preview_ready"
        failed = status == "preview_failed"
        return {
            "quality_status": status,
            "quality_risk_level": "high" if failed else "medium",
            "quality_message": (
                "课程预览检查未通过，请重新生成预览或调整学习目标。"
                if failed
                else "当前为课程预览版，用于确认课程方向；确认后可生成正式课程。"
            ),
            "can_start_learning": False,
            "can_generate_full": (not failed) and metadata["formal_course_id"] is None,
        }
    result = centralized_quality_gate_for_course(db, course=course)
    return _quality_view(result)


def _quality_view(result: Any) -> dict[str, Any]:
    risk_level = {
        "approved": "low",
        "warning": "medium",
        "rejected": "high",
    }[result.status]
    return {
        "quality_status": result.status,
        "quality_risk_level": risk_level,
        "quality_message": result.message,
        "can_start_learning": result.can_start,
        "can_generate_full": False,
    }


def _course_quality_status(db: Session, course: Course) -> str:
    return centralized_quality_gate_for_course(db, course=course).status


def _course_can_enter_learning_queries(db: Session, course: Course) -> bool:
    if _course_metadata(db, course)["is_preview"]:
        return False
    return _course_quality_status(db, course) in {"approved", "warning"}


def _quality_course_availability(
    db: Session,
    *,
    user_id: int,
) -> tuple[bool, bool]:
    courses = db.scalars(
        select(Course)
        .join(UserCourse, UserCourse.course_id == Course.id)
        .where(UserCourse.user_id == user_id)
    ).all()
    statuses = [_course_quality_status(db, course) for course in courses]
    return "rejected" in statuses, any(
        _course_can_enter_learning_queries(db, course) for course in courses
    )


def _decimal_to_float(value: Decimal | None) -> float:
    return 0 if value is None else float(value)


def _datetime_to_iso(value: datetime | None) -> str:
    return "" if value is None else value.isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)
