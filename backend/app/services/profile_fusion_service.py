from __future__ import annotations

from decimal import Decimal
from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import (
    LearningRecord,
    PracticeSubmission,
    TestSubmission,
    UserFeedback,
)
from app.models.profile import LearnerProfile, QuestionnaireAnswer
from app.services.rag_demo_seed_service import recommendation_learning_preference
from app.services.wrong_item_storage_adapter import wrong_items_or_empty


RECENT_SIGNAL_LIMIT = 20


def build_fused_profile(
    db: Session,
    *,
    user_id: int,
    goal_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    questionnaire = _latest_questionnaire(db, user_id=user_id)
    learning_records = _recent_learning_records(db, user_id=user_id)
    test_submissions = _recent_test_submissions(db, user_id=user_id)
    practice_submissions = _recent_practice_submissions(db, user_id=user_id)
    feedback_items = _recent_feedback(db, user_id=user_id)

    evidence: list[dict[str, Any]] = []
    evidence_sources: set[str] = set()

    if profile is not None:
        evidence_sources.add("learner_profile")
        _add_evidence(
            evidence,
            source="learner_profile",
            field="current_level",
            value=profile.current_level,
            reason="问卷生成的基础水平",
        )
        _add_evidence(
            evidence,
            source="learner_profile",
            field="recommended_difficulty",
            value=profile.recommended_difficulty,
            reason="问卷生成的初始推荐难度",
        )
    if questionnaire is not None:
        evidence_sources.add("questionnaire")
        _add_evidence(
            evidence,
            source="questionnaire",
            field="answers",
            value=questionnaire.answers,
            reason="最近一次画像问卷",
        )

    weak_points = _profile_list(profile.weak_points if profile is not None else None)
    strong_points = _profile_list(profile.strong_points if profile is not None else None)
    ability_scores = _normalize_score_mapping(
        profile.ability_scores if profile is not None else None
    )

    learning_progress = _learning_progress_score(learning_records)
    if learning_progress is not None:
        evidence_sources.add("learning_record")
        ability_scores["learning_progress"] = learning_progress
        _add_evidence(
            evidence,
            source="learning_record",
            field="progress",
            value=learning_progress,
            reason="近期课程平均学习进度",
        )

    theory_score = _theory_assessment_score(learning_records, test_submissions)
    if theory_score is not None:
        evidence_sources.add("test_submission")
        ability_scores["theory_assessment"] = theory_score
        _add_evidence(
            evidence,
            source="test_submission",
            field="correct_rate",
            value=theory_score,
            reason="近期测评正确率折算",
        )

    practice_score = _practice_ability_score(practice_submissions)
    if practice_score is not None:
        evidence_sources.add("practice_submission")
        ability_scores["practice_ability"] = practice_score
        _add_evidence(
            evidence,
            source="practice_submission",
            field="completion_status",
            value=practice_score,
            reason="近期实操提交状态与错误折算",
        )

    for point in _weak_points_from_records(learning_records):
        _append_unique(weak_points, point)
    for point in _weak_points_from_tests(test_submissions):
        _append_unique(weak_points, point)
    for point in _weak_points_from_practice(practice_submissions):
        _append_unique(weak_points, point)

    feedback_profile = _feedback_profile(feedback_items)
    if feedback_profile:
        evidence_sources.add("user_feedback")
        _add_evidence(
            evidence,
            source="user_feedback",
            field="difficulty_feedback",
            value=feedback_profile.get("difficulty_feedback"),
            reason="最近主观难度反馈",
        )

    recommended_difficulty = _recommended_difficulty(
        profile=profile,
        skill_tags=_profile_list(profile.skill_tags if profile is not None else None),
        project_experience=profile.project_experience if profile is not None else "",
        target_level=profile.target_level if profile is not None else "",
        goal_context=goal_context or {},
        theory_score=theory_score,
        feedback_profile=feedback_profile,
    )
    current_level = _current_level(profile, ability_scores)
    summary = {
        "current_level": current_level,
        "recommended_difficulty": recommended_difficulty,
        "weak_points": weak_points[:8],
        "strong_points": strong_points[:8],
        "evidence_count": len(evidence),
        "diagnosis_summary": _diagnosis_summary(
            current_level=current_level,
            recommended_difficulty=recommended_difficulty,
            weak_points=weak_points,
            evidence_sources=evidence_sources,
        ),
    }

    return {
        "profile_id": profile.id if profile is not None else None,
        "user_id": user_id,
        "summary": summary,
        "user_basic_info": _user_basic_info(profile),
        "questionnaire_answers": questionnaire.answers if questionnaire is not None else {},
        "learning_background": {
            "current_level": current_level,
            "ability_scores": ability_scores,
            "weak_points": weak_points[:8],
            "strong_points": strong_points[:8],
            "recommended_difficulty": recommended_difficulty,
            "behavior_features": {
                "learning_records_count": len(learning_records),
                "test_submissions_count": len(test_submissions),
                "practice_submissions_count": len(practice_submissions),
                "feedback_count": len(feedback_items),
            },
        },
        "ability_scores": ability_scores,
        "weak_points": weak_points[:8],
        "strong_points": strong_points[:8],
        "recommended_difficulty": recommended_difficulty,
        "evidence": evidence,
        "evidence_sources": sorted(evidence_sources),
    }


def _latest_questionnaire(db: Session, *, user_id: int) -> QuestionnaireAnswer | None:
    return db.scalar(
        select(QuestionnaireAnswer)
        .where(QuestionnaireAnswer.user_id == user_id)
        .order_by(QuestionnaireAnswer.submitted_at.desc(), QuestionnaireAnswer.id.desc())
    )


def _recent_learning_records(db: Session, *, user_id: int) -> list[LearningRecord]:
    return list(
        db.scalars(
            select(LearningRecord)
            .where(LearningRecord.user_id == user_id)
            .order_by(LearningRecord.updated_at.desc(), LearningRecord.id.desc())
            .limit(RECENT_SIGNAL_LIMIT)
        )
    )


def _recent_test_submissions(db: Session, *, user_id: int) -> list[TestSubmission]:
    return list(
        db.scalars(
            select(TestSubmission)
            .where(TestSubmission.user_id == user_id)
            .order_by(TestSubmission.submitted_at.desc(), TestSubmission.id.desc())
            .limit(RECENT_SIGNAL_LIMIT)
        )
    )


def _recent_practice_submissions(db: Session, *, user_id: int) -> list[PracticeSubmission]:
    return list(
        db.scalars(
            select(PracticeSubmission)
            .where(PracticeSubmission.user_id == user_id)
            .order_by(PracticeSubmission.updated_at.desc(), PracticeSubmission.id.desc())
            .limit(RECENT_SIGNAL_LIMIT)
        )
    )


def _recent_feedback(db: Session, *, user_id: int) -> list[UserFeedback]:
    return list(
        db.scalars(
            select(UserFeedback)
            .where(UserFeedback.user_id == user_id)
            .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
            .limit(RECENT_SIGNAL_LIMIT)
        )
    )


def _user_basic_info(profile: LearnerProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    return {
        "education_level": profile.education_level,
        "major": profile.major,
        "grade": profile.grade,
        "skill_tags": profile.skill_tags or [],
        "project_experience": profile.project_experience,
        "learning_preference": _normalize_preference(profile.learning_preference),
        "weekly_time": profile.weekly_time,
    }


def _learning_progress_score(records: list[LearningRecord]) -> int | None:
    values = [_number(record.progress) for record in records if record.progress is not None]
    return _rounded_average(values)


def _theory_assessment_score(
    records: list[LearningRecord],
    submissions: list[TestSubmission],
) -> int | None:
    correct_rates = [
        _ratio_to_score(submission.correct_rate)
        for submission in submissions
        if submission.correct_rate is not None
    ]
    if correct_rates:
        return _rounded_average(correct_rates)
    scores = [
        _number(submission.score)
        for submission in submissions
        if submission.score is not None
    ] + [record.test_score for record in records if record.test_score is not None]
    return _rounded_average([_number(score) for score in scores])


def _practice_ability_score(submissions: list[PracticeSubmission]) -> int | None:
    scores: list[float] = []
    for submission in submissions:
        status = str(submission.completion_status or "").strip().lower()
        error_count = len(submission.detected_errors or [])
        if status in {"completed", "passed", "done"}:
            score = 86
        elif status in {"submitted", "reviewed"}:
            score = 68
        elif status in {"learning", "in_progress"}:
            score = 55
        else:
            score = 40
        scores.append(max(20, score - error_count * 12))
    return _rounded_average(scores)


def _weak_points_from_records(records: list[LearningRecord]) -> list[str]:
    points: list[str] = []
    for record in records:
        for point in _profile_list(record.weak_points):
            _append_unique(points, point)
    return points


def _weak_points_from_tests(submissions: list[TestSubmission]) -> list[str]:
    points: list[str] = []
    for submission in submissions:
        for point in _profile_list(submission.weak_points):
            _append_unique(points, point)
        for item in wrong_items_or_empty(submission.wrong_items):
            for tag in _profile_list(item.get("knowledge_tags")):
                _append_unique(points, tag)
            for key in ("knowledge_point", "knowledge_tag", "point", "tag"):
                point = _normalize_text(item.get(key))
                if point:
                    _append_unique(points, point)
    return points


def _weak_points_from_practice(submissions: list[PracticeSubmission]) -> list[str]:
    points: list[str] = []
    for submission in submissions:
        for item in submission.detected_errors or []:
            if not isinstance(item, dict):
                continue
            for key in ("knowledge_point", "error_type", "type"):
                point = _normalize_text(item.get(key))
                if point:
                    _append_unique(points, point)
    return points


def _feedback_profile(items: list[UserFeedback]) -> dict[str, Any]:
    if not items:
        return {}
    latest = items[0]
    ratings = [
        rating
        for rating in (latest.content_rating, latest.usefulness_rating)
        if isinstance(rating, int)
    ]
    return {
        "difficulty_feedback": latest.difficulty_feedback or "",
        "average_rating": _rounded_average([float(item) * 20 for item in ratings]),
        "feedback_text": latest.feedback_text or "",
    }


def _recommended_difficulty(
    *,
    profile: LearnerProfile | None,
    skill_tags: list[str],
    project_experience: str | None,
    target_level: str | None,
    goal_context: dict[str, Any],
    theory_score: int | None,
    feedback_profile: dict[str, Any],
) -> str:
    difficulty_feedback = str(feedback_profile.get("difficulty_feedback") or "")
    if theory_score is not None and theory_score < 55:
        return "入门"
    if any(keyword in difficulty_feedback for keyword in ("太难", "偏难", "困难")):
        return "入门"

    current_level = (
        _normalize_text(profile.current_level) if profile is not None else None
    ) or ""
    target_text = " ".join(
        _normalize_text(value) or ""
        for value in [
            target_level,
            goal_context.get("target_depth"),
            goal_context.get("intent_type"),
        ]
    )
    experience = project_experience or ""
    if (
        len(skill_tags) >= 4
        and ("完整项目" in experience or "企业项目" in experience)
        and ("交付" in target_text or "项目" in target_text or "Demo" in target_text)
    ):
        return "中级到进阶"
    if (not skill_tags and (not experience or "暂无" in experience)) or (
        "零基础" in current_level
    ):
        return "入门"
    if "进阶" in current_level or "中等" in current_level:
        return "中级"
    if profile is not None and profile.recommended_difficulty:
        return profile.recommended_difficulty
    return "入门到中级"


def _current_level(
    profile: LearnerProfile | None,
    ability_scores: dict[str, int],
) -> str:
    if profile is not None and profile.current_level:
        return profile.current_level
    if not ability_scores:
        return "信息不足"
    score = mean(ability_scores.values())
    if score >= 80:
        return "进阶基础"
    if score >= 65:
        return "中等基础"
    if score >= 45:
        return "入门基础"
    return "零基础"


def _diagnosis_summary(
    *,
    current_level: str,
    recommended_difficulty: str,
    weak_points: list[str],
    evidence_sources: set[str],
) -> str:
    weakness_text = "、".join(weak_points[:3]) if weak_points else "暂无明显短板"
    source_text = "、".join(sorted(evidence_sources)) if evidence_sources else "暂无历史证据"
    return (
        f"融合画像判断当前基础为{current_level}，主要短板为{weakness_text}，"
        f"建议从{recommended_difficulty}难度开始；依据来源：{source_text}。"
    )


def _normalize_score_mapping(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, int] = {}
    for key, raw_score in value.items():
        text_key = _normalize_text(key)
        score = _number(raw_score)
        if text_key and score is not None:
            result[text_key] = _clamp_score(score)
    return result


def _normalize_preference(value: Any) -> list[str]:
    value = recommendation_learning_preference(value)
    if isinstance(value, dict):
        return _profile_list(value.get("items") or value.get("tags") or value.values())
    return _profile_list(value)


def _profile_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    if isinstance(value, tuple | set):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    normalized = _normalize_text(value)
    return [] if normalized is None else [normalized]


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _ratio_to_score(value: Any) -> float | None:
    number = _number(value)
    if number is None:
        return None
    return number * 100 if 0 <= number <= 1 else number


def _number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rounded_average(values: list[float | int | None]) -> int | None:
    numbers = [float(value) for value in values if value is not None]
    if not numbers:
        return None
    return _clamp_score(mean(numbers))


def _clamp_score(value: float) -> int:
    return int(max(0, min(round(value), 100)))


def _append_unique(values: list[str], item: str) -> None:
    normalized = item.strip()
    if normalized and normalized not in values:
        values.append(normalized)


def _add_evidence(
    evidence: list[dict[str, Any]],
    *,
    source: str,
    field: str,
    value: Any,
    reason: str,
) -> None:
    if value in (None, "", [], {}):
        return
    evidence.append(
        {
            "source": source,
            "field": field,
            "value": _json_safe(value),
            "reason": reason,
        }
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple | set):
        return [_json_safe(item) for item in value]
    return value
