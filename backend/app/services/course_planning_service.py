from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.course_planning_agent import CoursePlanningAgent
from app.models.profile import LearnerProfile
from app.services.rag_demo_seed_service import recommendation_learning_preference
from app.schemas.course_planning import (
    CoursePlanningApiRequest,
    CoursePlanningGoalResult,
    CoursePlanningProfileDiagnosis,
    CoursePlanningRequest,
)
from app.services.goal_service import recognize_learning_goal


def plan_course_outline(
    db: Session,
    *,
    user_id: int,
    payload: CoursePlanningApiRequest | dict[str, Any],
) -> dict[str, Any]:
    request = CoursePlanningApiRequest.model_validate(payload)
    goal_result = request.goal_recognition_result or _recognize_goal_for_planning(
        db,
        user_id=user_id,
        raw_learning_goal=request.raw_learning_goal,
    )
    profile_diagnosis = request.profile_diagnosis_result or _profile_diagnosis_for_planning(
        db,
        user_id=user_id,
        goal_result=goal_result,
        learning_preferences=request.learning_preferences,
    )

    planning_request = CoursePlanningRequest(
        raw_learning_goal=request.raw_learning_goal,
        goal_recognition_result=goal_result,
        profile_diagnosis_result=profile_diagnosis,
        learning_preferences=request.learning_preferences,
        estimated_learning_time=request.estimated_learning_time,
        course_duration_days=request.course_duration_days,
        daily_minutes=request.daily_minutes,
        preferred_style=request.preferred_style,
        output_type=request.output_type,
    )
    return CoursePlanningAgent().plan(planning_request)


def _recognize_goal_for_planning(
    db: Session,
    *,
    user_id: int,
    raw_learning_goal: str,
) -> CoursePlanningGoalResult:
    recognition = recognize_learning_goal(
        db,
        user_id=user_id,
        raw_input=raw_learning_goal,
    )
    return CoursePlanningGoalResult.model_validate(recognition)


def _profile_diagnosis_for_planning(
    db: Session,
    *,
    user_id: int,
    goal_result: CoursePlanningGoalResult,
    learning_preferences: list[str],
) -> CoursePlanningProfileDiagnosis:
    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    )
    if profile is not None:
        preferences = _profile_preferences(profile.learning_preference)
        return CoursePlanningProfileDiagnosis(
            baseline_level=profile.current_level or "入门基础",
            weaknesses=profile.weak_points or [],
            recommended_difficulty=(
                profile.recommended_difficulty
                or _difficulty_from_goal(goal_result)
            ),
            learning_style_suggestions=preferences,
            diagnosis_summary="已根据当前学习画像生成课程规划输入。",
            confidence=0.72,
            need_more_info=False,
            clarification_questions=[],
        )

    return CoursePlanningProfileDiagnosis(
        baseline_level="入门基础",
        weaknesses=[],
        recommended_difficulty=_difficulty_from_goal(goal_result),
        learning_style_suggestions=learning_preferences,
        diagnosis_summary="未传入画像诊断结果，已使用保守默认画像生成课程规划。",
        confidence=0.45,
        need_more_info=False,
        clarification_questions=[],
    )


def _profile_preferences(value: Any) -> list[str]:
    value = recommendation_learning_preference(value)
    if value is None:
        return []
    if isinstance(value, dict):
        values: list[str] = []
        for item in value.values():
            if isinstance(item, list):
                values.extend(str(entry) for entry in item if entry is not None)
            elif item is not None:
                values.append(str(item))
        return values
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _difficulty_from_goal(goal_result: CoursePlanningGoalResult) -> str:
    target_text = " ".join(
        item
        for item in [
            goal_result.target_depth or "",
            goal_result.intent_type or "",
        ]
        if item
    )
    if any(keyword in target_text for keyword in ["深入", "独立设计", "进阶"]):
        return "中级到进阶"
    if any(keyword in target_text for keyword in ["Demo", "项目", "实操"]):
        return "入门到中级"
    if any(keyword in target_text for keyword in ["概念", "了解", "考试"]):
        return "入门"
    return "入门到中级"
