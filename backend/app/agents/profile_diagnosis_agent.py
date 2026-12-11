import asyncio
import json
import logging
import math
import re
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import get_settings
from app.schemas.profile_diagnosis import (
    ProfileDiagnosisRequest,
    ProfileDiagnosisResponse,
)
from app.services.llm_service import (
    build_json_prompt,
    chat,
    fallback_reason_from_exception,
    llm_finish_reason_for_content,
    parse_and_validate_structured_output,
    record_structured_output_failure,
    record_structured_output_result,
)
from app.services.generation_budget import (
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchClassificationError,
)
from app.services.grounding_transport_service import GroundingTransportError
from app.services.planning_diagnostic_observability import (
    PlanningDiagnosticContext,
    PlanningDiagnosticError,
)


logger = logging.getLogger(__name__)

REQUIRED_DIAGNOSIS_FIELDS = (
    "base_level",
    "baseline_level",
    "knowledge_gaps",
    "weaknesses",
    "strengths",
    "recommended_difficulty",
    "learning_style_suggestion",
    "learning_style_suggestions",
    "estimated_daily_minutes",
    "diagnosis_summary",
    "confidence",
    "need_more_info",
    "clarification_questions",
)

_SAFE_PROFILE_DIAGNOSIS_FAILURE_CODES = frozenset(
    {
        "llm_empty_response",
        "llm_invalid_json",
        "schema_validation_failed",
        "llm_timeout",
        "llm_unavailable",
        "provider_disabled",
        "unknown_error",
    }
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)

PROFILE_DIAGNOSIS_SYSTEM_PROMPT = build_json_prompt(
    """你是“智学工坊”的画像诊断 Agent。
你的任务是根据用户画像、问卷信息和学习目标，判断用户当前学习起点、优势、薄弱点、推荐难度和学习方式。
请只输出合法 JSON。不要输出 markdown。不要输出解释文字。
如果信息不足，不要编造具体事实，可以使用“信息不足”或“待补充”。

JSON 必须包含以下字段：
{
  "base_level": "beginner",
  "baseline_level": "",
  "knowledge_gaps": [],
  "weaknesses": [],
  "strengths": [],
  "recommended_difficulty": "",
  "learning_style_suggestion": "",
  "learning_style_suggestions": [],
  "estimated_daily_minutes": 60,
  "diagnosis_summary": "",
  "confidence": 0.0,
  "need_more_info": false,
  "clarification_questions": [],
  "source": "llm"
}
字段说明：
- base_level: 学习基础代码，只能使用 beginner、basic、intermediate、advanced 之一。
- baseline_level: 学习起点，例如 零基础、入门基础、中等基础、进阶基础。
- knowledge_gaps: 用户当前主要知识缺口，字符串数组。
- weaknesses: 用户当前主要短板，字符串数组。
- strengths: 用户优势，字符串数组。
- recommended_difficulty: 推荐课程难度，例如 入门、入门到中级、中级、中级到进阶。
- learning_style_suggestion: 一句话学习方式建议。
- learning_style_suggestions: 学习方式建议，字符串数组。
- estimated_daily_minutes: 建议每日学习分钟数，整数。
- diagnosis_summary: 一句话总结诊断结论。
- confidence: 0 到 1 之间的数字。
- need_more_info: 信息不足时为 true。
- clarification_questions: 需要用户补充的问题列表。
上述字段必须由模型完整提供；need_more_info 为 true 时 clarification_questions 至少包含一个明确问题，后端不会补写画像结论或追问。
不要开发课程规划、课程内容、测评或审核内容。"""
)

LLMChat = Callable[..., Awaitable[str | None]]


class ProfileDiagnosisError(Exception):
    """Raised when LLM profile diagnosis output cannot be trusted."""


class ProfileDiagnosisAgent:
    def __init__(self, *, llm_chat: LLMChat | None = None) -> None:
        self.llm_chat = llm_chat or chat

    def diagnose(
        self,
        payload: ProfileDiagnosisRequest | dict[str, Any],
        *,
        diagnostic_context: PlanningDiagnosticContext | None = None,
    ) -> dict[str, Any]:
        request = ProfileDiagnosisRequest.model_validate(payload)
        return _run_async_from_sync(
            self.diagnose_async(request, diagnostic_context=diagnostic_context)
        )

    async def diagnose_async(
        self,
        payload: ProfileDiagnosisRequest | dict[str, Any],
        *,
        diagnostic_context: PlanningDiagnosticContext | None = None,
    ) -> dict[str, Any]:
        request = ProfileDiagnosisRequest.model_validate(payload)
        fallback_exc: BaseException | None = None
        try:
            return await self._diagnose_with_llm(
                request,
                diagnostic_context=diagnostic_context,
            )
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
            PlanningDiagnosticError,
        ):
            raise
        except ProfileDiagnosisError as exc:
            fallback_exc = exc
            logger.warning(
                "Profile diagnosis LLM agent failed; falling back to rules",
                extra={
                    "agent_name": "profile_diagnosis_agent",
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_profile_diagnosis_failure_code(exc),
                },
            )
        except Exception as exc:
            fallback_exc = exc
            logger.warning(
                "Unexpected profile diagnosis LLM agent failure; falling back to rules",
                extra={
                    "agent_name": "profile_diagnosis_agent",
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_profile_diagnosis_failure_code(exc),
                },
            )
        fallback = diagnose_profile_by_rules(request)
        if fallback_exc is not None:
            safe_code = _safe_profile_diagnosis_failure_code(fallback_exc)
            fallback["fallback_reason"] = safe_code
            fallback["error_message"] = safe_code
        logger.info(
            "Profile diagnosis agent completed",
            extra=_diagnosis_completion_log_extra(
                request=request,
                output=fallback,
                diagnostic_context=diagnostic_context,
            ),
        )
        return fallback

    async def _diagnose_with_llm(
        self,
        request: ProfileDiagnosisRequest,
        *,
        diagnostic_context: PlanningDiagnosticContext | None,
    ) -> dict[str, Any]:
        settings = get_settings()
        request_json = json.dumps(request.model_dump(), ensure_ascii=False)
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": PROFILE_DIAGNOSIS_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"请诊断以下学习者画像，并只返回 JSON：{request_json}",
                },
            ],
            max_tokens=min(
                settings.llm_max_tokens,
                2200 if settings.app_env == "competition_local" else 1200,
            ),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            thinking_mode="disabled_if_supported",
            **(
                {
                    "diagnostic_context": diagnostic_context,
                    "diagnostic_invocation_kind": "initial",
                }
                if diagnostic_context is not None
                else {}
            ),
        )
        if response_text is None:
            raise ProfileDiagnosisError("profile diagnosis LLM service returned no content")
        parsed = parse_profile_diagnosis_response(
            response_text,
            finish_reason=llm_finish_reason_for_content(response_text),
        )
        logger.info(
            "Profile diagnosis agent completed",
            extra=_diagnosis_completion_log_extra(
                request=request,
                output=parsed,
                diagnostic_context=diagnostic_context,
            ),
        )
        return parsed


def parse_profile_diagnosis_response(
    response_text: str | None,
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise ProfileDiagnosisError("profile diagnosis output is empty")
    cleaned_text = strip_think_blocks(response_text)
    try:
        result = parse_and_validate_structured_output(
            cleaned_text,
            schema=ProfileDiagnosisResponse,
            finish_reason=finish_reason,
            normalizer=lambda parsed: _normalize_diagnosis(
                parsed,
                source="llm",
                fallback_used=False,
            ),
        )
    except ProfileDiagnosisError as error:
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = ProfileDiagnosisError(
            f"profile diagnosis output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        raise error
    return result.value


def _diagnosis_completion_log_extra(
    *,
    request: ProfileDiagnosisRequest,
    output: dict[str, Any],
    diagnostic_context: PlanningDiagnosticContext | None,
) -> dict[str, Any]:
    if diagnostic_context is not None:
        return {
            "agent_name": "profile_diagnosis_agent",
            "input": {},
            "source": output.get("source"),
            "output": {},
            "error_message": "",
        }
    return {
        "agent_name": "profile_diagnosis_agent",
        "input": request.model_dump(),
        "source": output.get("source"),
        "output": output,
        "error_message": "",
    }


def _safe_profile_diagnosis_failure_code(error: BaseException) -> str:
    reason = fallback_reason_from_exception(error)
    return (
        reason
        if reason in _SAFE_PROFILE_DIAGNOSIS_FAILURE_CODES
        else "schema_validation_failed"
    )


def _run_async_from_sync(coro: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, Any] | None = None
    error: BaseException | None = None

    def runner() -> None:
        nonlocal result, error
        try:
            result = asyncio.run(coro)
        except BaseException as exc:
            error = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()

    if error is not None:
        raise error
    if result is None:
        raise ProfileDiagnosisError("profile diagnosis async runner returned no result")
    return result


def diagnose_profile_by_rules(
    payload: ProfileDiagnosisRequest | dict[str, Any],
) -> dict[str, Any]:
    request = ProfileDiagnosisRequest.model_validate(payload)
    goal = request.goal_recognition_result
    questionnaire = request.questionnaire_answers
    basic_info = request.user_basic_info

    skill_tags = _extract_skill_tags(request)
    project_experience = _first_text(
        questionnaire.get("project_experience"),
        basic_info.get("project_experience"),
        _mapping_value(request.learning_background, "project_experience"),
        _mapping_value(request.learning_background, "experience"),
    )
    learning_preferences = _normalize_list(
        questionnaire.get("learning_preference")
        or questionnaire.get("learning_style")
        or questionnaire.get("preferred_learning_style")
        or questionnaire.get("学习偏好")
        or basic_info.get("learning_preference")
        or basic_info.get("learning_style")
        or basic_info.get("preferred_learning_style")
        or basic_info.get("学习偏好")
    )
    weekly_time = _first_text(
        questionnaire.get("weekly_time"),
        basic_info.get("weekly_time"),
        _mapping_value(request.learning_background, "weekly_time"),
    )
    daily_time = _first_text(
        questionnaire.get("daily_time"),
        questionnaire.get("daily_learning_time"),
        questionnaire.get("daily_minutes"),
        questionnaire.get("available_daily_minutes"),
        questionnaire.get("每日可学习时间"),
        basic_info.get("daily_time"),
        basic_info.get("daily_learning_time"),
        basic_info.get("daily_minutes"),
        basic_info.get("available_daily_minutes"),
        basic_info.get("每日可学习时间"),
        _mapping_value(request.learning_background, "daily_time"),
        _mapping_value(request.learning_background, "daily_minutes"),
    )
    target_depth = _normalize_text(goal.target_depth)
    intent_type = _normalize_text(goal.intent_type)
    goal_text = _combined_goal_text(request)
    has_questionnaire = bool(questionnaire)
    has_background = bool(basic_info) or bool(request.learning_background)
    has_related_foundation = _has_related_foundation(
        skill_tags=skill_tags,
        domain=_normalize_text(goal.domain),
        topic=_normalize_text(goal.topic),
        goal_text=goal_text,
    )

    baseline_level = _infer_baseline_level(
        skill_tags=skill_tags,
        project_experience=project_experience,
        has_related_foundation=has_related_foundation,
    )
    weaknesses = _infer_weaknesses(
        skill_tags=skill_tags,
        project_experience=project_experience,
        domain=_normalize_text(goal.domain),
        topic=_normalize_text(goal.topic),
        intent_type=intent_type,
        goal_text=goal_text,
        has_related_foundation=has_related_foundation,
    )
    recommended_difficulty = _infer_recommended_difficulty(
        baseline_level=baseline_level,
        target_depth=target_depth,
        intent_type=intent_type,
    )
    need_more_info = _needs_more_info(
        request=request,
        has_questionnaire=has_questionnaire,
        has_background=has_background,
        skill_tags=skill_tags,
    )
    clarification_questions = _build_clarification_questions(
        request=request,
        has_questionnaire=has_questionnaire,
        has_background=has_background,
        skill_tags=skill_tags,
        learning_preferences=learning_preferences,
    )
    learning_style_suggestions = _infer_learning_style_suggestions(
        learning_preferences=learning_preferences,
        weekly_time=weekly_time,
        intent_type=intent_type,
        target_depth=target_depth,
    )
    learning_style_suggestion = _primary_learning_style_suggestion(
        learning_style_suggestions
    )
    estimated_daily_minutes = _infer_estimated_daily_minutes(daily_time)
    strengths = _infer_strengths(
        skill_tags=skill_tags,
        has_related_foundation=has_related_foundation,
        goal_text=goal_text,
        learning_preferences=learning_preferences,
        daily_time=daily_time,
        weekly_time=weekly_time,
    )
    confidence = _infer_confidence(
        goal_confidence=goal.confidence,
        has_questionnaire=has_questionnaire,
        has_background=has_background,
        has_target_depth=bool(target_depth),
        has_intent_type=bool(intent_type),
        has_skills=bool(skill_tags),
        need_more_info=need_more_info,
    )

    result = {
        "base_level": _base_level_from_baseline(baseline_level),
        "baseline_level": baseline_level,
        "knowledge_gaps": weaknesses,
        "weaknesses": weaknesses,
        "strengths": strengths,
        "recommended_difficulty": recommended_difficulty,
        "learning_style_suggestion": learning_style_suggestion,
        "learning_style_suggestions": learning_style_suggestions,
        "estimated_daily_minutes": estimated_daily_minutes,
        "diagnosis_summary": _build_summary(
            baseline_level=baseline_level,
            weaknesses=weaknesses,
            recommended_difficulty=recommended_difficulty,
            need_more_info=need_more_info,
        ),
        "confidence": confidence,
        "need_more_info": need_more_info,
        "clarification_questions": clarification_questions,
        "source": "fallback",
        "fallback_used": True,
    }
    return ProfileDiagnosisResponse.model_validate(result).model_dump()


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _normalize_diagnosis(
    parsed: dict[str, Any],
    *,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    if not isinstance(parsed, dict):
        raise ProfileDiagnosisError("profile diagnosis output must be an object")
    missing_fields = [
        field for field in REQUIRED_DIAGNOSIS_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise ProfileDiagnosisError(
            "profile diagnosis output missing required schema fields: "
            + ", ".join(missing_fields)
        )

    base_level = _require_profile_text(parsed["base_level"], field="base_level")
    if base_level not in {"beginner", "basic", "intermediate", "advanced"}:
        raise ProfileDiagnosisError("base_level is invalid")
    baseline_level = _require_profile_text(
        parsed["baseline_level"], field="baseline_level"
    )
    knowledge_gaps = _require_profile_string_list(
        parsed["knowledge_gaps"], field="knowledge_gaps"
    )
    weaknesses = _require_profile_string_list(
        parsed["weaknesses"], field="weaknesses"
    )
    strengths = _require_profile_string_list(parsed["strengths"], field="strengths")
    learning_style_suggestion = _require_profile_text(
        parsed["learning_style_suggestion"], field="learning_style_suggestion"
    )
    learning_style_suggestions = _require_profile_string_list(
        parsed["learning_style_suggestions"],
        field="learning_style_suggestions",
        allow_empty=False,
    )
    estimated_daily_minutes = _require_daily_minutes(parsed["estimated_daily_minutes"])
    need_more_info = parsed["need_more_info"]
    if not isinstance(need_more_info, bool):
        raise ProfileDiagnosisError("need_more_info must be a boolean")
    clarification_questions = _require_profile_string_list(
        parsed["clarification_questions"], field="clarification_questions"
    )
    if need_more_info and not clarification_questions:
        raise ProfileDiagnosisError(
            "clarification_questions cannot be empty when need_more_info is true"
        )
    if not need_more_info and clarification_questions:
        raise ProfileDiagnosisError(
            "clarification_questions require need_more_info to be true"
        )

    result = {
        "base_level": base_level,
        "baseline_level": baseline_level,
        "knowledge_gaps": knowledge_gaps,
        "weaknesses": weaknesses,
        "strengths": strengths,
        "recommended_difficulty": _require_profile_text(
            parsed["recommended_difficulty"], field="recommended_difficulty"
        ),
        "learning_style_suggestion": learning_style_suggestion,
        "learning_style_suggestions": learning_style_suggestions,
        "estimated_daily_minutes": estimated_daily_minutes,
        "diagnosis_summary": _require_profile_text(
            parsed["diagnosis_summary"], field="diagnosis_summary"
        ),
        "confidence": _require_profile_confidence(parsed["confidence"]),
        "need_more_info": need_more_info,
        "clarification_questions": clarification_questions,
        "source": source,
        "fallback_used": fallback_used,
    }
    return ProfileDiagnosisResponse.model_validate(result).model_dump()


def _require_profile_text(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise ProfileDiagnosisError(f"{field} must be a string")
    text = strip_think_blocks(value).strip()
    if not text:
        raise ProfileDiagnosisError(f"{field} cannot be empty")
    return text


def _require_profile_string_list(
    value: Any,
    *,
    field: str,
    allow_empty: bool = True,
) -> list[str]:
    if not isinstance(value, list):
        raise ProfileDiagnosisError(f"{field} must be a list")
    result = [_require_profile_text(item, field=field) for item in value]
    if not allow_empty and not result:
        raise ProfileDiagnosisError(f"{field} cannot be empty")
    return result


def _require_daily_minutes(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileDiagnosisError("estimated_daily_minutes must be an integer")
    if not 10 <= value <= 480:
        raise ProfileDiagnosisError(
            "estimated_daily_minutes must be between 10 and 480"
        )
    return value


def _require_profile_confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ProfileDiagnosisError("confidence must be a number")
    result = float(value)
    if not math.isfinite(result) or not 0 <= result <= 1:
        raise ProfileDiagnosisError("confidence must be between 0 and 1")
    return round(result, 4)


def _extract_skill_tags(request: ProfileDiagnosisRequest) -> list[str]:
    values: list[Any] = [
        request.questionnaire_answers.get("skill_tags"),
        request.questionnaire_answers.get("skills"),
        request.questionnaire_answers.get("mastered_skills"),
        request.questionnaire_answers.get("已掌握技能"),
        request.user_basic_info.get("skill_tags"),
        request.user_basic_info.get("skills"),
        request.user_basic_info.get("mastered_skills"),
        request.user_basic_info.get("已掌握技能"),
        _mapping_value(request.learning_background, "skill_tags"),
        _mapping_value(request.learning_background, "skills"),
        _mapping_value(request.learning_background, "mastered_skills"),
    ]
    if isinstance(request.learning_background, list):
        values.append(request.learning_background)
    if isinstance(request.learning_background, str):
        values.append(_scan_known_skills(request.learning_background))

    skills: list[str] = []
    seen: set[str] = set()
    for value in values:
        for skill in _normalize_list(value):
            key = skill.lower()
            if key not in seen:
                skills.append(skill)
                seen.add(key)
    return skills


def _scan_known_skills(text: str) -> list[str]:
    known_skills = [
        "Python",
        "JavaScript",
        "TypeScript",
        "HTML/CSS",
        "Vue",
        "React",
        "FastAPI",
        "数据库",
        "SQL",
        "Prompt",
        "AI工具使用",
        "大模型",
        "RAG",
    ]
    lowered = text.lower()
    return [skill for skill in known_skills if skill.lower() in lowered]


def _has_related_foundation(
    *,
    skill_tags: list[str],
    domain: str | None,
    topic: str | None,
    goal_text: str,
) -> bool:
    if not skill_tags:
        return False

    skills_text = " ".join(skill_tags).lower()
    target_text = " ".join(filter(None, [domain, topic, goal_text])).lower()

    rules = [
        (["rag", "向量", "大模型", "知识库"], ["python", "数据库", "sql", "ai", "prompt", "大模型", "rag"]),
        (["fastapi", "后端", "api", "接口"], ["python", "fastapi", "数据库", "sql", "api"]),
        (["vue", "前端", "react"], ["javascript", "typescript", "html", "css", "vue", "react"]),
        (["数据分析", "pandas", "机器学习"], ["python", "pandas", "excel", "sql", "统计"]),
        (["测试", "pytest"], ["pytest", "测试", "python", "自动化"]),
    ]
    for target_keywords, skill_keywords in rules:
        if any(keyword in target_text for keyword in target_keywords):
            return any(keyword in skills_text for keyword in skill_keywords)
    return bool(skill_tags)


def _infer_baseline_level(
    *,
    skill_tags: list[str],
    project_experience: str | None,
    has_related_foundation: bool,
) -> str:
    experience = project_experience or ""
    skill_count = len(skill_tags)

    if not has_related_foundation and skill_count == 0 and not experience:
        return "零基础"
    if skill_count >= 4 and ("完整项目" in experience or "企业项目" in experience):
        return "进阶基础"
    if has_related_foundation and (skill_count >= 3 or "简单项目" in experience):
        return "中等基础"
    if skill_count >= 1 or has_related_foundation:
        return "入门基础"
    return "零基础"


def _infer_weaknesses(
    *,
    skill_tags: list[str],
    project_experience: str | None,
    domain: str | None,
    topic: str | None,
    intent_type: str | None,
    goal_text: str,
    has_related_foundation: bool,
) -> list[str]:
    target_text = " ".join(filter(None, [domain, topic, goal_text])).lower()
    skills_text = " ".join(skill_tags).lower()
    weaknesses: list[str] = []

    if not has_related_foundation:
        weaknesses.append("相关技术基础")

    if any(keyword in target_text for keyword in ["rag", "向量", "知识库"]):
        _append_if_missing(weaknesses, "Python工程基础", skills_text, ["python"])
        _append_if_missing(weaknesses, "向量数据库基础", skills_text, ["数据库", "sql", "向量"])
        _append_if_missing(weaknesses, "大模型应用基础", skills_text, ["大模型", "ai", "prompt", "rag"])
    elif any(keyword in target_text for keyword in ["fastapi", "后端", "api", "接口"]):
        _append_if_missing(weaknesses, "接口设计基础", skills_text, ["api", "fastapi"])
        _append_if_missing(weaknesses, "数据库基础", skills_text, ["数据库", "sql"])
    elif any(keyword in target_text for keyword in ["vue", "react", "前端"]):
        _append_if_missing(weaknesses, "JavaScript基础", skills_text, ["javascript", "typescript"])
        _append_if_missing(weaknesses, "组件化开发", skills_text, ["vue", "react"])
        weaknesses.append("接口联调")
    elif any(keyword in target_text for keyword in ["数据分析", "pandas", "机器学习"]):
        _append_if_missing(weaknesses, "Python数据处理", skills_text, ["python", "pandas"])
        weaknesses.append("数据可视化")
    else:
        weaknesses.append("目标拆解")

    if not project_experience or "暂无" in project_experience:
        weaknesses.append("项目实践")
    if intent_type and "考试" in intent_type:
        weaknesses.append("知识点体系化梳理")
    if intent_type and "理论" in intent_type:
        weaknesses.append("核心概念理解")

    return _dedupe(weaknesses)[:5]


def _append_if_missing(
    weaknesses: list[str],
    weakness: str,
    skills_text: str,
    covered_keywords: list[str],
) -> None:
    if not any(keyword.lower() in skills_text for keyword in covered_keywords):
        weaknesses.append(weakness)


def _infer_recommended_difficulty(
    *,
    baseline_level: str,
    target_depth: str | None,
    intent_type: str | None,
) -> str:
    target = " ".join(filter(None, [target_depth, intent_type]))

    if any(
        keyword.lower() in target.lower()
        for keyword in ["advanced", "进阶", "高级", "深入", "独立设计"]
    ):
        return "中级到进阶" if baseline_level in {"中等基础", "进阶基础"} else "进阶"
    if baseline_level == "零基础":
        return "入门"
    if baseline_level == "入门基础":
        return "入门到中级"
    if baseline_level in {"中等基础", "进阶基础"}:
        return "中级"
    return "入门到中级"


def _infer_learning_style_suggestions(
    *,
    learning_preferences: list[str],
    weekly_time: str | None,
    intent_type: str | None,
    target_depth: str | None,
) -> list[str]:
    suggestions: list[str] = []
    preference_text = " ".join(learning_preferences)
    target_text = " ".join(filter(None, [intent_type, target_depth]))

    if "理论" in target_text or "图文" in preference_text:
        suggestions.append("先用图文材料建立概念框架")
    if any(keyword in target_text for keyword in ["实操", "项目", "Demo"]) or "实操" in preference_text:
        suggestions.append("采用小 Demo 任务驱动学习")
    if "考试" in target_text or "测试题" in preference_text:
        suggestions.append("配合测试题进行知识点复盘")
    if "视频" in preference_text:
        suggestions.append("用短视频辅助理解关键步骤")
    if weekly_time and ("少于3" in weekly_time or "3-5" in weekly_time):
        suggestions.append("将学习任务拆成每次 20-30 分钟的小步骤")

    return _dedupe(suggestions) or ["以概念讲解和小练习交替推进"]


def _primary_learning_style_suggestion(suggestions: list[str]) -> str:
    if not suggestions:
        return "项目驱动 + 分阶段练习"
    if len(suggestions) == 1:
        return suggestions[0]
    return " + ".join(suggestions[:2])


def _infer_estimated_daily_minutes(daily_time: str | None) -> int:
    return _normalize_daily_minutes(daily_time)


def _normalize_daily_minutes(value: Any) -> int:
    if value is None:
        return 60
    if isinstance(value, int | float):
        return _clamp_minutes(value)

    text = str(value).strip()
    if not text:
        return 60

    minute_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:分钟|min|minutes?)", text, re.I)
    if minute_match:
        return _clamp_minutes(float(minute_match.group(1)))

    hour_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:小时|h|hours?)", text, re.I)
    if hour_match:
        return _clamp_minutes(float(hour_match.group(1)) * 60)

    number_match = re.search(r"\d+(?:\.\d+)?", text)
    if number_match:
        return _clamp_minutes(float(number_match.group(0)))
    return 60


def _clamp_minutes(value: float) -> int:
    return int(max(10, min(round(value), 480)))


def _infer_strengths(
    *,
    skill_tags: list[str],
    has_related_foundation: bool,
    goal_text: str,
    learning_preferences: list[str],
    daily_time: str | None,
    weekly_time: str | None,
) -> list[str]:
    strengths: list[str] = []
    if goal_text:
        strengths.append("学习目标明确")
    if skill_tags:
        strengths.append("具备一定编程或工具基础")
    if has_related_foundation:
        strengths.append("已有相关方向基础")
    if learning_preferences:
        strengths.append("学习偏好较清晰")
    if daily_time or weekly_time:
        strengths.append("具备可规划的学习时间")
    return _dedupe(strengths) or ["当前优势信息不足，待补充"]


def _base_level_from_baseline(baseline_level: str | None) -> str:
    mapping = {
        "零基础": "beginner",
        "入门基础": "basic",
        "中等基础": "intermediate",
        "进阶基础": "advanced",
    }
    return mapping.get(baseline_level or "", "basic")


def _baseline_from_base_level(base_level: str | None) -> str | None:
    mapping = {
        "beginner": "零基础",
        "basic": "入门基础",
        "intermediate": "中等基础",
        "advanced": "进阶基础",
    }
    return mapping.get((base_level or "").strip().lower())


def _needs_more_info(
    *,
    request: ProfileDiagnosisRequest,
    has_questionnaire: bool,
    has_background: bool,
    skill_tags: list[str],
) -> bool:
    goal = request.goal_recognition_result
    if goal.clarification_needed:
        return True
    if not has_questionnaire and not has_background:
        return True
    if not skill_tags:
        return True
    if not goal.target_depth or not goal.intent_type:
        return True
    return False


def _build_clarification_questions(
    *,
    request: ProfileDiagnosisRequest,
    has_questionnaire: bool,
    has_background: bool,
    skill_tags: list[str],
    learning_preferences: list[str],
) -> list[str]:
    goal = request.goal_recognition_result
    questions = list(goal.clarification_questions or [])
    if not has_questionnaire and not has_background:
        questions.append("请补充你的已有技能、项目经验和每周可投入学习时间。")
    if not skill_tags:
        questions.append("你是否具备与目标主题相关的编程、工具或项目基础？")
    if not goal.target_depth:
        questions.append("你希望达到理解概念、通过考试还是完成项目 Demo？")
    if not learning_preferences:
        questions.append("你更偏好图文、视频、实操还是测试题形式？")
    return _dedupe([question for question in questions if question])


def _infer_confidence(
    *,
    goal_confidence: float,
    has_questionnaire: bool,
    has_background: bool,
    has_target_depth: bool,
    has_intent_type: bool,
    has_skills: bool,
    need_more_info: bool,
) -> float:
    confidence = 0.35
    if has_questionnaire:
        confidence += 0.18
    if has_background:
        confidence += 0.12
    if has_target_depth:
        confidence += 0.1
    if has_intent_type:
        confidence += 0.1
    if has_skills:
        confidence += 0.1
    confidence += min(max(goal_confidence, 0.0), 1.0) * 0.12
    if need_more_info:
        confidence -= 0.12
    return round(max(0.2, min(confidence, 0.95)), 4)


def _build_summary(
    *,
    baseline_level: str,
    weaknesses: list[str],
    recommended_difficulty: str,
    need_more_info: bool,
) -> str:
    weakness_text = "、".join(weaknesses[:3]) if weaknesses else "目标拆解"
    summary = (
        f"当前学习起点判断为{baseline_level}，主要短板是{weakness_text}，"
        f"建议从{recommended_difficulty}难度开始。"
    )
    if need_more_info:
        return f"当前画像信息不足，仅生成基础诊断结果；{summary}"
    return summary


def _combined_goal_text(request: ProfileDiagnosisRequest) -> str:
    goal = request.goal_recognition_result
    parts = [
        request.raw_learning_goal,
        request.questionnaire_answers.get("learning_goal"),
        goal.domain,
        goal.topic,
        goal.target_depth,
        goal.intent_type,
    ]
    return " ".join(text for item in parts if (text := _normalize_text(item)))


def _mapping_value(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None


def _first_text(*values: Any) -> str | None:
    for value in values:
        text = _normalize_text(value)
        if text:
            return text
    return None


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


def _normalize_list(value: Any) -> list[str]:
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


def _normalize_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "是", "需要"}
    if isinstance(value, int | float):
        return bool(value)
    return False


def _clamp_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = 0.0
    return round(max(0.0, min(confidence, 1.0)), 4)


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result
