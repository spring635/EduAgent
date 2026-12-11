import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.assessment_agent import AssessmentAgent, generate_assessment_by_rules
from app.agents.course_content_agent import (
    CourseContentAgent,
    generate_course_content_by_rules,
)
from app.agents.course_planning_agent import CoursePlanningAgent, plan_course_by_rules
from app.agents.profile_diagnosis_agent import (
    ProfileDiagnosisAgent,
    diagnose_profile_by_rules,
)
from app.agents.quality_audit_agent import QualityAuditAgent, audit_quality_by_rules
from app.llm.client import LLMClientError
from app.llm.goal_recognition_agent import GoalRecognitionAgent, GoalRecognitionError
from app.models.profile import LearnerProfile, QuestionnaireAnswer
from app.schemas.assessment import AssessmentRequest
from app.schemas.course_content import CourseContentRequest
from app.schemas.course_planning import CoursePlanningRequest
from app.schemas.profile_diagnosis import ProfileDiagnosisRequest
from app.schemas.quality_audit import QualityAuditRequest
from app.services.goal_service import _llm_goal_recognition_configured, _recognize_by_rules
from app.services.llm_service import fallback_reason_from_exception
from app.services.rag_demo_seed_service import recommendation_learning_preference


logger = logging.getLogger(__name__)

StepStatus = Literal["success", "fallback", "skipped", "failed"]

PIPELINE_STEPS = (
    "goal_recognition",
    "profile_diagnosis",
    "course_plan",
    "first_chapter_content",
    "first_chapter_assessment",
    "quality_audit",
)


class CourseGenerationMvpRequest(BaseModel):
    raw_learning_goal: str = Field(..., min_length=1, max_length=2000)
    user_basic_info: dict[str, Any] = Field(default_factory=dict)
    questionnaire_answers: dict[str, Any] = Field(default_factory=dict)
    learning_background: dict[str, Any] | list[str] | str | None = None
    learning_preferences: list[str] = Field(default_factory=list)
    estimated_learning_time: str | None = Field(default=None, max_length=128)
    quiz_question_count: int = Field(default=4, ge=3, le=5)
    short_answer_question_count: int = Field(default=2, ge=1, le=3)

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("raw_learning_goal cannot be blank")
        return stripped

    @field_validator("user_basic_info", "questionnaire_answers", mode="before")
    @classmethod
    def normalize_mapping(cls, value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @field_validator("learning_preferences", mode="before")
    @classmethod
    def normalize_learning_preferences(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value if item is not None]
        if isinstance(value, tuple | set):
            return [str(item) for item in value if item is not None]
        return []


def generate_course_mvp(
    db: Session,
    *,
    user_id: int,
    payload: CourseGenerationMvpRequest | dict[str, Any],
) -> dict[str, Any]:
    request = CourseGenerationMvpRequest.model_validate(payload)
    steps: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    goal_input = {"raw_learning_goal": request.raw_learning_goal}
    goal_output, goal_status, goal_message = _recognize_goal(request.raw_learning_goal)
    if goal_message and goal_status != "failed":
        warnings.append(goal_message)
    steps["goal_recognition"] = _step_result(
        status=goal_status,
        input_data=goal_input,
        output_data=goal_output,
        error=goal_message if goal_status == "failed" else None,
    )
    if goal_status == "failed":
        return _build_response(steps=steps, warnings=warnings, failed_step="goal_recognition")

    profile_input = _build_profile_diagnosis_input(
        db,
        user_id=user_id,
        request=request,
        goal_recognition_result=goal_output,
        warnings=warnings,
    )
    profile_output, profile_status, profile_error = _run_profile_diagnosis(profile_input)
    steps["profile_diagnosis"] = _step_result(
        status=profile_status,
        input_data=profile_input,
        output_data=profile_output,
        error=profile_error,
    )
    if profile_status == "failed":
        return _build_response(steps=steps, warnings=warnings, failed_step="profile_diagnosis")

    plan_input = {
        "raw_learning_goal": request.raw_learning_goal,
        "goal_recognition_result": goal_output,
        "profile_diagnosis_result": profile_output,
        "learning_preferences": _learning_preferences_for_planning(
            db,
            user_id=user_id,
            request=request,
            profile_diagnosis_result=profile_output,
        ),
        "estimated_learning_time": request.estimated_learning_time,
    }
    plan_output, plan_status, plan_error = _run_course_planning(plan_input)
    steps["course_plan"] = _step_result(
        status=plan_status,
        input_data=plan_input,
        output_data=plan_output,
        error=plan_error,
    )
    if plan_status == "failed":
        return _build_response(steps=steps, warnings=warnings, failed_step="course_plan")

    chapter_ref = _first_chapter_reference(plan_output)
    if chapter_ref is None:
        steps["first_chapter_content"] = _step_result(
            status="failed",
            input_data={"course_plan": plan_output},
            error="course_plan does not include a first chapter",
        )
        return _build_response(
            steps=steps,
            warnings=warnings,
            failed_step="first_chapter_content",
        )

    content_input = {
        "course_title": plan_output["course_title"],
        "module_title": chapter_ref["module_title"],
        "chapter_title": chapter_ref["chapter_title"],
        "chapter_goal": chapter_ref["chapter_goal"],
        "key_points": chapter_ref["key_points"],
        "difficulty": chapter_ref["difficulty"],
        "profile_diagnosis_result": profile_output,
    }
    content_output, content_status, content_error = _run_chapter_content(content_input)
    steps["first_chapter_content"] = _step_result(
        status=content_status,
        input_data=content_input,
        output_data=content_output,
        error=content_error,
    )
    if content_status == "failed":
        return _build_response(
            steps=steps,
            warnings=warnings,
            failed_step="first_chapter_content",
        )

    assessment_input = {
        "chapter_content": json.dumps(content_output, ensure_ascii=False),
        "chapter_goal": chapter_ref["chapter_goal"],
        "difficulty": chapter_ref["difficulty"],
        "chapter_title": chapter_ref["chapter_title"],
        "key_points": chapter_ref["key_points"],
        "profile_diagnosis_result": profile_output,
        "quiz_question_count": request.quiz_question_count,
        "short_answer_question_count": request.short_answer_question_count,
    }
    assessment_output, assessment_status, assessment_error = _run_assessment(
        assessment_input
    )
    steps["first_chapter_assessment"] = _step_result(
        status=assessment_status,
        input_data=assessment_input,
        output_data=assessment_output,
        error=assessment_error,
    )
    if assessment_status == "failed":
        return _build_response(
            steps=steps,
            warnings=warnings,
            failed_step="first_chapter_assessment",
        )

    audit_input = {
        "raw_learning_goal": request.raw_learning_goal,
        "goal_recognition_result": goal_output,
        "profile_diagnosis_result": profile_output,
        "course_planning_result": plan_output,
        "chapter_content_result": content_output,
        "assessment_result": assessment_output,
    }
    audit_output, audit_status, audit_error = _run_quality_audit(audit_input)
    if audit_output and audit_output.get("should_regenerate"):
        warnings.append("Quality audit recommends regeneration before publishing.")
    steps["quality_audit"] = _step_result(
        status=audit_status,
        input_data=audit_input,
        output_data=audit_output,
        error=audit_error,
    )

    return _build_response(
        steps=steps,
        warnings=warnings,
        failed_step="quality_audit" if audit_status == "failed" else None,
    )


def _recognize_goal(
    raw_learning_goal: str,
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    if _llm_goal_recognition_configured():
        try:
            return GoalRecognitionAgent().recognize(raw_learning_goal), "success", None
        except (GoalRecognitionError, LLMClientError) as exc:
            logger.warning(
                "Goal recognition failed; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )
        except Exception as exc:
            logger.exception(
                "Unexpected goal recognition failure; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )
        return _recognize_goal_by_rules(
            raw_learning_goal,
            "Goal recognition used rule fallback after LLM failure.",
        )

    return _recognize_goal_by_rules(
        raw_learning_goal,
        "Goal recognition used rule fallback because LLM is not configured.",
    )


def _recognize_goal_by_rules(
    raw_learning_goal: str,
    warning: str,
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        return _recognize_by_rules(raw_learning_goal), "fallback", warning
    except Exception as exc:
        logger.exception("Goal recognition rule fallback failed")
        # 隐私边界：仅返回白名单错误码，不暴露 str(exc)（可能含 Provider 原文/用户内容）
        return None, "failed", _safe_error_code(exc)


def _run_profile_diagnosis(
    input_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        output = ProfileDiagnosisAgent().diagnose(ProfileDiagnosisRequest.model_validate(input_data))
        return output, _status_from_output(output), None
    except Exception as exc:
        logger.warning(
            "Profile diagnosis agent failed; trying rule fallback",
            extra={"error_type": exc.__class__.__name__},
        )
        try:
            output = diagnose_profile_by_rules(input_data)
            return output, "fallback", None
        except Exception as fallback_exc:
            logger.exception("Profile diagnosis fallback failed")
            return None, "failed", _safe_error_code(fallback_exc)


def _run_course_planning(
    input_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        request = CoursePlanningRequest.model_validate(input_data)
        output = CoursePlanningAgent().plan(request)
        return output, _status_from_output(output), None
    except Exception as exc:
        logger.warning(
            "Course planning agent failed; trying rule fallback",
            extra={"error_type": exc.__class__.__name__},
        )
        try:
            output = plan_course_by_rules(input_data)
            return output, "fallback", None
        except Exception as fallback_exc:
            logger.exception("Course planning fallback failed")
            return None, "failed", _safe_error_code(fallback_exc)


def _run_chapter_content(
    input_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        request = CourseContentRequest.model_validate(input_data)
        output = CourseContentAgent().generate(request)
        return output, _status_from_output(output), None
    except Exception as exc:
        logger.warning(
            "Course content agent failed; trying rule fallback",
            extra={"error_type": exc.__class__.__name__},
        )
        try:
            output = generate_course_content_by_rules(input_data)
            return output, "fallback", None
        except Exception as fallback_exc:
            logger.exception("Course content fallback failed")
            return None, "failed", _safe_error_code(fallback_exc)


def _run_assessment(
    input_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        request = AssessmentRequest.model_validate(input_data)
        output = AssessmentAgent().generate(request)
        return output, _status_from_output(output), None
    except Exception as exc:
        logger.warning(
            "Assessment agent failed; trying rule fallback",
            extra={"error_type": exc.__class__.__name__},
        )
        try:
            output = generate_assessment_by_rules(input_data)
            return output, "fallback", None
        except Exception as fallback_exc:
            logger.exception("Assessment fallback failed")
            return None, "failed", _safe_error_code(fallback_exc)


def _run_quality_audit(
    input_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, StepStatus, str | None]:
    try:
        request = QualityAuditRequest.model_validate(input_data)
        output = QualityAuditAgent().audit(request)
        return output, _status_from_output(output), None
    except Exception as exc:
        logger.warning(
            "Quality audit agent failed; trying rule fallback",
            extra={"error_type": exc.__class__.__name__},
        )
        try:
            output = audit_quality_by_rules(input_data, source="fallback", fallback_used=True)
            return output, "fallback", None
        except Exception as fallback_exc:
            logger.exception("Quality audit fallback failed")
            return None, "failed", _safe_error_code(fallback_exc)


def _build_profile_diagnosis_input(
    db: Session,
    *,
    user_id: int,
    request: CourseGenerationMvpRequest,
    goal_recognition_result: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    profile = _get_profile(db, user_id=user_id)
    questionnaire_answers = _latest_questionnaire_answers(db, user_id=user_id)

    if profile is None and not questionnaire_answers and not request.questionnaire_answers:
        warnings.append(
            "No saved learner profile or questionnaire answers found; profile diagnosis used minimal input."
        )

    return {
        "user_basic_info": {
            **_profile_basic_info(profile),
            **request.user_basic_info,
        },
        "questionnaire_answers": {
            **questionnaire_answers,
            **request.questionnaire_answers,
        },
        "learning_background": (
            request.learning_background
            if request.learning_background is not None
            else _profile_learning_background(profile)
        ),
        "goal_recognition_result": goal_recognition_result,
        "raw_learning_goal": request.raw_learning_goal,
    }


def _learning_preferences_for_planning(
    db: Session,
    *,
    user_id: int,
    request: CourseGenerationMvpRequest,
    profile_diagnosis_result: dict[str, Any] | None,
) -> list[str]:
    if request.learning_preferences:
        return request.learning_preferences

    profile = _get_profile(db, user_id=user_id)
    profile_preferences = _normalize_preference_value(
        profile.learning_preference if profile is not None else None
    )
    if profile_preferences:
        return profile_preferences

    if profile_diagnosis_result:
        return _normalize_preference_value(
            profile_diagnosis_result.get("learning_style_suggestions")
        )
    return []


def _get_profile(db: Session, *, user_id: int) -> LearnerProfile | None:
    return db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))


def _latest_questionnaire_answers(db: Session, *, user_id: int) -> dict[str, Any]:
    questionnaire = db.scalar(
        select(QuestionnaireAnswer)
        .where(QuestionnaireAnswer.user_id == user_id)
        .order_by(QuestionnaireAnswer.submitted_at.desc(), QuestionnaireAnswer.id.desc())
    )
    if questionnaire is None:
        return {}
    return questionnaire.answers or {}


def _profile_basic_info(profile: LearnerProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    return {
        "education_level": profile.education_level,
        "major": profile.major,
        "grade": profile.grade,
        "skill_tags": profile.skill_tags or [],
        "project_experience": profile.project_experience,
        "learning_preference": _normalize_preference_value(profile.learning_preference),
        "weekly_time": profile.weekly_time,
    }


def _profile_learning_background(profile: LearnerProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    return {
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores or {},
        "weak_points": profile.weak_points or [],
        "strong_points": profile.strong_points or [],
        "recommended_difficulty": profile.recommended_difficulty,
        "profile_source": profile.profile_source,
    }


def _normalize_preference_value(value: Any) -> list[str]:
    value = recommendation_learning_preference(value)
    if value is None:
        return []
    if isinstance(value, dict):
        preferences: list[str] = []
        for item in value.values():
            preferences.extend(_normalize_preference_value(item))
        return preferences
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if isinstance(value, tuple | set):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _first_chapter_reference(course_plan: dict[str, Any] | None) -> dict[str, Any] | None:
    if not course_plan:
        return None
    modules = course_plan.get("modules")
    if not isinstance(modules, list) or not modules:
        return None
    first_module = modules[0]
    if not isinstance(first_module, dict):
        return None
    chapters = first_module.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        return None
    first_chapter = chapters[0]
    if not isinstance(first_chapter, dict):
        return None
    return {
        "module_title": str(first_module.get("module_title") or ""),
        "chapter_title": str(first_chapter.get("chapter_title") or ""),
        "chapter_goal": str(first_chapter.get("chapter_goal") or ""),
        "key_points": first_chapter.get("key_points") or [],
        "difficulty": str(first_chapter.get("difficulty") or ""),
    }


def _status_from_output(output: dict[str, Any]) -> StepStatus:
    if output.get("fallback_used") or output.get("source") == "fallback":
        return "fallback"
    return "success"


def _safe_error_code(exc: BaseException) -> str:
    """将异常映射为白名单错误码，避免把 str(exc)（可能含 Provider 原文、
    提示词片段或用户内容）直接返回给前端。完整异常已由 logger 记录。"""
    return fallback_reason_from_exception(exc)


def _step_result(
    *,
    status: StepStatus,
    input_data: Any = None,
    output_data: Any = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "input": input_data,
        "output": output_data,
        "error": error,
    }


def _build_response(
    *,
    steps: dict[str, dict[str, Any]],
    warnings: list[str],
    failed_step: str | None = None,
) -> dict[str, Any]:
    for step_key in PIPELINE_STEPS:
        if step_key in steps:
            continue
        steps[step_key] = _step_result(
            status="skipped",
            error=(
                f"Skipped because {failed_step} failed."
                if failed_step is not None
                else "Skipped because an upstream step did not complete."
            ),
        )

    completed_steps = [
        key for key in PIPELINE_STEPS if steps[key]["status"] in {"success", "fallback"}
    ]
    fallback_steps = [
        key for key in PIPELINE_STEPS if steps[key]["status"] == "fallback"
    ]
    skipped_steps = [
        key for key in PIPELINE_STEPS if steps[key]["status"] == "skipped"
    ]
    failed_steps = [
        key for key in PIPELINE_STEPS if steps[key]["status"] == "failed"
    ]

    return {
        "goal_recognition": steps["goal_recognition"],
        "profile_diagnosis": steps["profile_diagnosis"],
        "course_plan": steps["course_plan"],
        "first_chapter_content": steps["first_chapter_content"],
        "first_chapter_assessment": steps["first_chapter_assessment"],
        "quality_audit": steps["quality_audit"],
        "agent_trace": _agent_trace_from_steps(steps),
        "pipeline_status": {
            "status": "failed" if failed_steps else "success",
            "completed_steps": completed_steps,
            "fallback_steps": fallback_steps,
            "skipped_steps": skipped_steps,
            "failed_steps": failed_steps,
            "failed_step": failed_step,
        },
        "warnings": warnings,
    }


def _agent_trace_from_steps(steps: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "agent": _agent_name_for_step(step_key),
            "status": step.get("status") or "skipped",
            "summary": _trace_summary_for_step(step_key, step),
            "input_summary": _short_json_summary(step.get("input"), 200),
            "output_summary": _short_json_summary(step.get("output"), 300),
            "output": step.get("output"),
            "error": _short_text(str(step.get("error") or ""), 500),
            "source": "existing_step",
        }
        for step_key in PIPELINE_STEPS
        for step in [steps[step_key]]
    ]


def _agent_name_for_step(step_key: str) -> str:
    names = {
        "goal_recognition": "GoalRecognitionAgent",
        "profile_diagnosis": "ProfileDiagnosisAgent",
        "course_plan": "CoursePlanningAgent",
        "first_chapter_content": "CourseContentAgent",
        "first_chapter_assessment": "AssessmentAgent",
        "quality_audit": "QualityAuditAgent",
    }
    return names.get(step_key, step_key)


def _trace_summary_for_step(step_key: str, step: dict[str, Any]) -> str:
    status = step.get("status") or "skipped"
    if status == "fallback":
        return f"{_agent_name_for_step(step_key)} 使用备用规则完成。"
    if status == "failed":
        return f"{_agent_name_for_step(step_key)} 执行失败。"
    if status == "skipped":
        return f"{_agent_name_for_step(step_key)} 已跳过。"
    return f"{_agent_name_for_step(step_key)} 执行完成。"


def _short_json_summary(value: Any, limit: int) -> str:
    if value is None:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except TypeError:
        text = str(value)
    return _short_text(text, limit)


def _short_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[: max(limit - 3, 0)]}..."
