from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.agents.content_generation_agent import ContentGenerationAgent
from app.agents.course_planning_agent import CoursePlanningAgent
from app.agents.learning_assessment_agent import LearningAssessmentAgent
from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent
from app.agents.resource_recommendation_agent import ResourceRecommendationAgent
from app.agents.voice_output_agent import VoiceOutputAgent
from app.core.config import get_settings
from app.models.generation import AgentLog, GenerationTask
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    canonical_stage_code,
    stage_display_name,
    update_agent_meta,
)
from app.services.goal_service import recognize_learning_goal_async


StepRunner = Callable[[], Awaitable[dict[str, Any]]]


class AgentChainGenerationRequest(BaseModel):
    raw_learning_goal: str = Field(..., min_length=1, max_length=2000)
    user_basic_info: dict[str, Any] = Field(default_factory=dict)
    questionnaire_answers: dict[str, Any] = Field(default_factory=dict)
    learning_background: dict[str, Any] | list[str] | str | None = None
    learning_preferences: list[str] = Field(default_factory=list)
    estimated_learning_time: str | None = Field(default=None, max_length=128)
    course_duration_days: int | None = Field(default=None, ge=1, le=365)
    daily_minutes: int | None = Field(default=None, ge=10, le=480)
    preferred_style: str | None = Field(default=None, max_length=128)
    output_type: str | None = Field(default=None, max_length=64)
    current_chapter: dict[str, Any] | None = None
    candidate_resources: list[dict[str, Any]] = Field(default_factory=list)
    learning_records: dict[str, Any] = Field(default_factory=dict)
    voice_enabled: bool = True
    voice_style: str = Field(default="standard", max_length=64)
    voice_speed: float = Field(default=1.0, ge=0.5, le=2.0)

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("raw_learning_goal cannot be blank")
        return stripped

    @field_validator("user_basic_info", "questionnaire_answers", "learning_records", mode="before")
    @classmethod
    def normalize_mapping(cls, value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @field_validator("current_chapter", mode="before")
    @classmethod
    def normalize_optional_mapping(cls, value: Any) -> dict[str, Any] | None:
        return value if isinstance(value, dict) else None

    @field_validator("learning_preferences", mode="before")
    @classmethod
    def normalize_learning_preferences(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list | tuple | set):
            return [str(item) for item in value if item is not None]
        return []

    @field_validator("candidate_resources", mode="before")
    @classmethod
    def normalize_candidate_resources(cls, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict)]


async def generate_agent_chain(
    db: Session,
    *,
    user_id: int,
    payload: AgentChainGenerationRequest | dict[str, Any],
    trace_id: str | None,
) -> dict[str, Any]:
    request = AgentChainGenerationRequest.model_validate(payload)
    resolved_trace_id = trace_id or uuid4().hex
    task = _create_task(db, user_id=user_id, request=request)
    steps: list[dict[str, Any]] = []
    outputs: dict[str, Any] = {}

    try:
        goal_input = {"raw_input": request.raw_learning_goal}
        goal_output = await _run_logged_step(
            db,
            task=task,
            agent_key="goal_recognition",
            agent_name="GoalRecognitionAgent",
            input_data=goal_input,
            runner=lambda: recognize_learning_goal_async(
                db,
                user_id=user_id,
                raw_input=request.raw_learning_goal,
            ),
            progress=Decimal("14.00"),
        )
        outputs["goal_recognition"] = goal_output["output"]
        steps.append(goal_output["summary"])
        task.learning_goal_id = outputs["goal_recognition"].get("learning_goal_id")

        profile_input = {
            "user_basic_info": request.user_basic_info,
            "questionnaire_answers": request.questionnaire_answers,
            "learning_background": request.learning_background,
            "goal_recognition_result": _goal_for_downstream(outputs["goal_recognition"]),
            "raw_learning_goal": request.raw_learning_goal,
        }
        profile_output = await _run_logged_step(
            db,
            task=task,
            agent_key="profile_diagnosis",
            agent_name="ProfileDiagnosisAgent",
            input_data=profile_input,
            runner=lambda: ProfileDiagnosisAgent().diagnose_async(profile_input),
            progress=Decimal("28.00"),
        )
        outputs["profile_diagnosis"] = profile_output["output"]
        steps.append(profile_output["summary"])

        planning_input = {
            "raw_learning_goal": request.raw_learning_goal,
            "goal_recognition_result": _goal_for_downstream(outputs["goal_recognition"]),
            "profile_diagnosis_result": outputs["profile_diagnosis"],
            "learning_preferences": request.learning_preferences,
            "estimated_learning_time": request.estimated_learning_time,
            "course_duration_days": request.course_duration_days,
            "daily_minutes": request.daily_minutes,
            "preferred_style": request.preferred_style,
            "output_type": request.output_type,
        }
        planning_output = await _run_logged_step(
            db,
            task=task,
            agent_key="course_planning",
            agent_name="CoursePlanningAgent",
            input_data=planning_input,
            runner=lambda: CoursePlanningAgent().plan_async(planning_input),
            progress=Decimal("42.00"),
        )
        outputs["course_planning"] = planning_output["output"]
        steps.append(planning_output["summary"])

        target_chapter = request.current_chapter or _first_chapter(outputs["course_planning"])
        content_input = {
            "course_plan": outputs["course_planning"],
            "target_chapter": target_chapter,
            "profile_diagnosis_result": outputs["profile_diagnosis"],
        }
        content_output = await _run_logged_step(
            db,
            task=task,
            agent_key="chapter_content_generation",
            agent_name="ContentGenerationAgent",
            input_data=content_input,
            runner=lambda: ContentGenerationAgent().generate_async(content_input),
            progress=Decimal("56.00"),
        )
        outputs["chapter_content_generation"] = content_output["output"]
        steps.append(content_output["summary"])

        resource_input = {
            "goal_recognition_result": _goal_for_downstream(outputs["goal_recognition"]),
            "profile_diagnosis_result": outputs["profile_diagnosis"],
            "course_plan": outputs["course_planning"],
            "current_chapter": target_chapter,
            "candidate_resources": request.candidate_resources,
        }
        resource_output = await _run_logged_step(
            db,
            task=task,
            agent_key="resource_recommendation",
            agent_name="ResourceRecommendationAgent",
            input_data=resource_input,
            runner=lambda: ResourceRecommendationAgent().recommend_async(resource_input),
            progress=Decimal("70.00"),
        )
        outputs["resource_recommendation"] = resource_output["output"]
        steps.append(resource_output["summary"])

        assessment_input = {
            "user_profile": request.user_basic_info,
            "course_plan": outputs["course_planning"],
            "learning_records": request.learning_records,
            "goal_recognition_result": _goal_for_downstream(outputs["goal_recognition"]),
            "profile_diagnosis_result": outputs["profile_diagnosis"],
        }
        assessment_output = await _run_logged_step(
            db,
            task=task,
            agent_key="learning_assessment",
            agent_name="LearningAssessmentAgent",
            input_data=assessment_input,
            runner=lambda: LearningAssessmentAgent().assess_async(assessment_input),
            progress=Decimal("84.00"),
        )
        outputs["learning_assessment"] = assessment_output["output"]
        steps.append(assessment_output["summary"])

        voice_input = _build_voice_input(
            request=request,
            chapter_content=outputs["chapter_content_generation"],
            target_chapter=target_chapter,
        )
        voice_output = await _run_logged_step(
            db,
            task=task,
            agent_key="voice_output",
            agent_name="VoiceOutputAgent",
            input_data=voice_input,
            runner=lambda: _run_voice_step(voice_input),
            progress=Decimal("100.00"),
        )
        outputs["voice_output"] = voice_output["output"]
        steps.append(voice_output["summary"])

        task.status = "completed"
        task.current_stage = "completed"
        task.progress = Decimal("100.00")
        task.error_message = None
        db.commit()
        db.refresh(task)
    except Exception as exc:
        task.status = "failed"
        task.error_message = _truncate(str(exc), 1000)
        db.commit()
        db.refresh(task)
        raise

    return {
        "task_id": task.id,
        "status": task.status,
        "trace_id": resolved_trace_id,
        "learning_goal_id": task.learning_goal_id,
        "steps": steps,
        "outputs": outputs,
    }


def _create_task(
    db: Session,
    *,
    user_id: int,
    request: AgentChainGenerationRequest,
) -> GenerationTask:
    task = GenerationTask(
        user_id=user_id,
        learning_goal_id=None,
        status="running",
        current_stage="goal_recognition",
        progress=Decimal("0.00"),
        generation_options=request.model_dump(mode="json"),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


async def _run_logged_step(
    db: Session,
    *,
    task: GenerationTask,
    agent_key: str,
    agent_name: str,
    input_data: dict[str, Any],
    runner: StepRunner,
    progress: Decimal,
) -> dict[str, Any]:
    log = AgentLog(
        task_id=task.id,
        agent_key=agent_key,
        agent_name=agent_name,
        status="running",
        input_data=_jsonable(input_data),
        started_at=_now(),
    )
    task.current_stage = agent_key
    db.add(log)
    db.commit()
    db.refresh(log)

    try:
        output = await runner()
    except Exception as exc:
        log.status = "failed"
        log.error_message = _truncate(str(exc), 1000)
        log.ended_at = _now()
        task.current_stage = agent_key
        task.error_message = log.error_message
        db.commit()
        raise

    output_data = _jsonable(output)
    summary = _build_step_summary(
        agent_key=agent_key,
        agent_name=agent_name,
        input_data=input_data,
        output_data=output_data,
    )
    log.status = summary["status"]
    log.output_data = output_data
    update_agent_meta(
        log,
        {
            "stage_code": summary["stage_code"],
            "agent_name": agent_name,
            "display_name": summary["display_name"],
            "source": _contract_step_source(
                summary["source"], fallback=bool(summary["fallback"])
            ),
            "execution_mode": "live",
            "fallback_used": bool(summary["fallback"]),
            "fallback_reason": summary["fallback_reason"],
            "attempt_count": 0,
            "retry_count": 0,
            "repair_count": 0,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "contributes_to_result": summary["stage_code"]
            in {
                "profile_diagnosis",
                "planning",
                "content_generation",
                "assessment",
                "review",
                "decision",
            },
            "synthetic_trace": False,
        },
    )
    log.summary = summary["summary"]
    log.error_message = None
    log.ended_at = _now()
    task.current_stage = agent_key
    task.progress = progress
    db.commit()
    db.refresh(log)

    return {"output": output_data, "summary": {**summary, "log_id": log.id}}


async def _run_voice_step(input_data: dict[str, Any]) -> dict[str, Any]:
    if input_data.get("_voice_disabled"):
        return {
            "status": "skipped",
            "audio_url": "",
            "audio_file_path": "",
            "duration_seconds": 0,
            "message": "前端请求已关闭语音输出，已跳过。",
            "source": "none",
        }
    clean_input = {key: value for key, value in input_data.items() if key != "_voice_disabled"}
    return VoiceOutputAgent().generate(clean_input)


def _build_step_summary(
    *,
    agent_key: str,
    agent_name: str,
    input_data: dict[str, Any],
    output_data: dict[str, Any],
) -> dict[str, Any]:
    fallback = _is_fallback_output(output_data)
    source = _extract_source(output_data)
    fallback_reason = _extract_fallback_reason(output_data, fallback=fallback)
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": canonical_stage_code(agent_key),
        "agent_key": agent_key,
        "agent_name": agent_name,
        "display_name": stage_display_name(agent_key),
        "status": "fallback" if fallback else "success",
        "source": source,
        "fallback": fallback,
        "fallback_reason": fallback_reason,
        "summary": _step_human_summary(agent_key, output_data),
        "input_summary": _summarize_input(agent_key, input_data),
        "output_summary": _summarize_output(agent_key, output_data),
    }


def _is_fallback_output(output: dict[str, Any]) -> bool:
    if bool(output.get("fallback") or output.get("fallback_used")):
        return True
    source = str(output.get("source") or "")
    return source == "fallback" or output.get("status") == "failed_fallback"


def _extract_source(output: dict[str, Any]) -> str:
    source = output.get("source")
    if isinstance(source, str) and source:
        return source
    return "fallback" if _is_fallback_output(output) else "llm"


def _contract_step_source(source: Any, *, fallback: bool) -> str:
    normalized = str(source or "").strip().lower()
    if fallback or normalized == "fallback":
        return "rule_fallback"
    if normalized in {"mock", "mocked", "local-simulated"}:
        return "mock"
    if normalized in {"rule", "rules", "none"}:
        return "deterministic"
    return "llm" if normalized == "llm" else "unknown"


def _extract_fallback_reason(output: dict[str, Any], *, fallback: bool) -> str | None:
    reason = output.get("fallback_reason")
    if isinstance(reason, str) and reason:
        return reason
    if not fallback:
        return None
    settings = get_settings()
    if not settings.llm_enabled:
        return "provider_disabled"
    return "schema_validation_failed"


def _step_human_summary(agent_key: str, output: dict[str, Any]) -> str:
    if agent_key == "goal_recognition":
        topic = output.get("topic") or output.get("domain") or "待澄清主题"
        return f"完成目标识别：{topic}"
    if agent_key == "profile_diagnosis":
        level = output.get("baseline_level") or output.get("base_level") or "待判断"
        difficulty = output.get("recommended_difficulty") or "待判断"
        return f"完成画像诊断：{level}，推荐难度 {difficulty}"
    if agent_key == "course_planning":
        title = output.get("course_title") or "课程大纲"
        return f"完成课程规划：{title}"
    if agent_key == "chapter_content_generation":
        title = output.get("chapter_title") or "首章内容"
        return f"完成单章节内容生成：{title}"
    if agent_key == "resource_recommendation":
        count = len(output.get("recommendations") or [])
        return f"完成资源推荐：{count} 条"
    if agent_key == "learning_assessment":
        status = output.get("overall_status") or "待观察"
        return f"完成学习评估：{status}"
    if agent_key == "voice_output":
        status = output.get("status") or "skipped"
        return f"完成语音输出处理：{status}"
    return f"{agent_key} completed"


def _summarize_input(agent_key: str, input_data: dict[str, Any]) -> str:
    if agent_key == "goal_recognition":
        return _truncate(str(input_data.get("raw_input") or ""), 200)
    if agent_key == "course_planning":
        return _truncate(str(input_data.get("raw_learning_goal") or ""), 200)
    if agent_key == "chapter_content_generation":
        chapter = input_data.get("target_chapter") or {}
        return _truncate(str(chapter.get("chapter_title") or chapter), 200)
    if agent_key == "voice_output":
        return _truncate(str(input_data.get("text") or ""), 200)
    return _truncate(str(input_data), 200)


def _summarize_output(agent_key: str, output: dict[str, Any]) -> str:
    if agent_key == "goal_recognition":
        return _truncate(
            f"{output.get('domain') or ''} / {output.get('topic') or ''} / "
            f"{output.get('target_depth') or ''}",
            300,
        )
    if agent_key == "course_planning":
        modules = output.get("modules") if isinstance(output.get("modules"), list) else []
        chapter_count = sum(
            len(module.get("chapters") or [])
            for module in modules
            if isinstance(module, dict)
        )
        return f"{output.get('course_title') or '课程'}，{len(modules)} 个模块，{chapter_count} 个章节"
    if agent_key == "resource_recommendation":
        return f"{len(output.get('recommendations') or [])} 条推荐"
    if agent_key == "learning_assessment":
        return f"{output.get('overall_status') or ''}，完成率 {output.get('completion_rate') or 0}"
    if agent_key == "voice_output":
        return f"{output.get('status') or ''}，source={output.get('source') or ''}"
    return _truncate(str(output), 300)


def _goal_for_downstream(goal_output: dict[str, Any]) -> dict[str, Any]:
    return {
        "domain": goal_output.get("domain") or "",
        "topic": goal_output.get("topic") or "",
        "target_depth": goal_output.get("target_depth") or "",
        "intent_type": goal_output.get("intent_type") or "",
        "clarification_needed": bool(goal_output.get("clarification_needed")),
        "clarification_questions": goal_output.get("clarification_questions") or [],
        "confidence": goal_output.get("confidence") or 0.0,
    }


def _first_chapter(course_plan: dict[str, Any]) -> dict[str, Any]:
    modules = course_plan.get("modules")
    if not isinstance(modules, list) or not modules:
        return {}
    first_module = modules[0] if isinstance(modules[0], dict) else {}
    chapters = first_module.get("chapters")
    if not isinstance(chapters, list) or not chapters or not isinstance(chapters[0], dict):
        return {}
    first_chapter = dict(chapters[0])
    first_chapter.setdefault("module_index", first_module.get("module_index") or 1)
    first_chapter.setdefault("module_title", first_module.get("module_title") or "")
    return first_chapter


def _build_voice_input(
    *,
    request: AgentChainGenerationRequest,
    chapter_content: dict[str, Any],
    target_chapter: dict[str, Any],
) -> dict[str, Any]:
    text_parts = [
        chapter_content.get("chapter_summary") or "",
        chapter_content.get("next_step_suggestion") or "",
    ]
    text = " ".join(part for part in text_parts if part).strip()
    if not text:
        text = target_chapter.get("chapter_goal") or request.raw_learning_goal
    return {
        "text": text,
        "voice_style": request.voice_style,
        "speed": request.voice_speed,
        "chapter_id": target_chapter.get("chapter_id"),
        "course_id": None,
        "_voice_disabled": not request.voice_enabled,
    }


def _jsonable(value: Any) -> Any:
    return jsonable_encoder(value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _truncate(value: str, limit: int) -> str:
    normalized = " ".join(value.strip().split())
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: limit - 3]}..."
