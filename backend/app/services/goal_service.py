import logging
from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.llm.base import (
    FALLBACK_INVALID_SCHEMA,
    FALLBACK_LLM_EMPTY_RESPONSE,
    FALLBACK_LLM_TIMEOUT,
    FALLBACK_LLM_UNAVAILABLE,
    FALLBACK_PROVIDER_DISABLED,
    FALLBACK_UNKNOWN_ERROR,
    LLMClientError,
    LLMEmptyResponseError,
    LLMProviderDisabledError,
    LLMTimeoutError,
)
from app.llm.goal_recognition_agent import GoalRecognitionAgent, GoalRecognitionError
from app.models.generation import LearningGoal
from app.services.planning_outline_service import (
    FROZEN_OUTLINE_CONTRACT_VERSION,
    frozen_outline_entry,
    outline_hash_for_plan,
    plan_chapter_anchors,
)


logger = logging.getLogger(__name__)

DOMAIN_RULES: list[tuple[str, list[str]]] = [
    (
        "AI应用开发",
        ["rag", "llm", "大模型", "人工智能", "ai", "prompt", "向量", "知识库", "智能体", "agent"],
    ),
    (
        "前端开发",
        ["vue", "react", "前端", "html", "css", "javascript", "typescript", "vite", "element plus"],
    ),
    ("后端开发", ["fastapi", "django", "spring", "后端", "接口", "api", "数据库", "sql"]),
    ("数据分析", ["数据分析", "pandas", "excel", "可视化", "机器学习", "统计"]),
    ("软件测试", ["测试", "自动化测试", "pytest", "单元测试"]),
]

TOPIC_RULES: list[tuple[str, list[str]]] = [
    ("RAG应用开发", ["rag", "知识库问答", "检索增强", "向量数据库"]),
    ("Prompt Engineering", ["prompt", "提示词", "提示工程"]),
    ("智能体应用开发", ["agent", "智能体", "多智能体"]),
    ("Vue 3", ["vue", "vue3"]),
    ("React", ["react"]),
    ("TypeScript", ["typescript", "ts"]),
    ("FastAPI后端开发", ["fastapi"]),
    ("Python项目开发", ["python"]),
    ("数据库设计", ["数据库", "sql", "mysql", "postgresql"]),
]

PROJECT_KEYWORDS = ["项目", "实操", "实践", "demo", "系统", "做一个", "搭建", "开发", "部署"]
CONCEPT_KEYWORDS = ["了解", "入门", "基础", "概念", "原理"]
EXAM_KEYWORDS = ["考试", "考证", "面试", "刷题"]
ADVANCED_KEYWORDS = ["深入", "源码", "架构", "优化", "高级"]


@dataclass(frozen=True)
class GoalRecognitionRun:
    recognition: dict[str, Any]
    status: str
    provider: str
    model_name: str
    fallback: bool
    fallback_reason: str | None
    error_message: str | None
    latency_ms: int


def recognize_learning_goal(
    db: Session,
    *,
    user_id: int,
    raw_input: str,
) -> dict[str, Any]:
    normalized_input = _normalize_text(raw_input)
    run = _run_goal_recognition(normalized_input)

    goal = LearningGoal(
        user_id=user_id,
        raw_input=normalized_input,
        domain=run.recognition["domain"],
        topic=run.recognition["topic"],
        target_depth=run.recognition["target_depth"],
        intent_type=run.recognition["intent_type"],
        clarification_needed=run.recognition["clarification_needed"],
        clarification_questions=run.recognition["clarification_questions"],
        confidence=_to_decimal(run.recognition["confidence"]),
        confirmed=False,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)

    return _recognition_response(goal, run=run, raw_input=normalized_input)


async def recognize_learning_goal_async(
    db: Session,
    *,
    user_id: int,
    raw_input: str,
) -> dict[str, Any]:
    normalized_input = _normalize_text(raw_input)
    run = await _run_goal_recognition_async(normalized_input)

    goal = LearningGoal(
        user_id=user_id,
        raw_input=normalized_input,
        domain=run.recognition["domain"],
        topic=run.recognition["topic"],
        target_depth=run.recognition["target_depth"],
        intent_type=run.recognition["intent_type"],
        clarification_needed=run.recognition["clarification_needed"],
        clarification_questions=run.recognition["clarification_questions"],
        confidence=_to_decimal(run.recognition["confidence"]),
        confirmed=False,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)

    return _recognition_response(goal, run=run, raw_input=normalized_input)


def _recognize_with_llm_or_rules(text: str) -> dict[str, Any]:
    return _run_goal_recognition(text).recognition


def _run_goal_recognition(text: str) -> GoalRecognitionRun:
    settings = get_settings()
    provider = settings.llm_provider or "none"
    model_name = settings.llm_model
    start = perf_counter()
    fallback_reason = FALLBACK_UNKNOWN_ERROR
    error_message = None

    if not _llm_goal_recognition_configured():
        recognition = _safe_rule_recognition(text)
        run = GoalRecognitionRun(
            recognition=recognition,
            status="fallback",
            provider=provider,
            model_name=model_name,
            fallback=True,
            fallback_reason=FALLBACK_PROVIDER_DISABLED,
            error_message=None,
            latency_ms=_elapsed_ms(start),
        )
        _log_goal_recognition_run(run, raw_input=text)
        return run

    try:
        recognition = GoalRecognitionAgent().recognize(text)
        _validate_llm_recognition_or_raise(text, recognition)
        run = GoalRecognitionRun(
            recognition=recognition,
            status="success",
            provider=provider,
            model_name=model_name,
            fallback=False,
            fallback_reason=None,
            error_message=None,
            latency_ms=_elapsed_ms(start),
        )
        _log_goal_recognition_run(run, raw_input=text)
        return run
    except (GoalRecognitionError, LLMClientError) as exc:
        fallback_reason = _fallback_reason_from_exception(exc)
        error_message = _truncate(str(exc), 500)
        logger.warning(
            "Goal recognition LLM agent failed; falling back to rules",
            extra={
                "error_type": exc.__class__.__name__,
                "fallback_reason": fallback_reason,
                "error_message": error_message,
            },
        )
    except Exception as exc:
        fallback_reason = FALLBACK_UNKNOWN_ERROR
        error_message = _truncate(str(exc), 500)
        logger.exception(
            "Unexpected goal recognition LLM agent failure; falling back to rules",
            extra={
                "error_type": exc.__class__.__name__,
                "fallback_reason": fallback_reason,
                "error_message": error_message,
            },
        )
    recognition = _safe_rule_recognition(text)
    run = GoalRecognitionRun(
        recognition=recognition,
        status="fallback",
        provider=provider,
        model_name=model_name,
        fallback=True,
        fallback_reason=fallback_reason,
        error_message=error_message,
        latency_ms=_elapsed_ms(start),
    )
    _log_goal_recognition_run(run, raw_input=text)
    return run


async def _run_goal_recognition_async(text: str) -> GoalRecognitionRun:
    settings = get_settings()
    provider = settings.llm_provider or "none"
    model_name = settings.llm_model
    start = perf_counter()
    fallback_reason = FALLBACK_UNKNOWN_ERROR
    error_message = None

    if not _llm_goal_recognition_configured():
        recognition = _safe_rule_recognition(text)
        run = GoalRecognitionRun(
            recognition=recognition,
            status="fallback",
            provider=provider,
            model_name=model_name,
            fallback=True,
            fallback_reason=FALLBACK_PROVIDER_DISABLED,
            error_message=None,
            latency_ms=_elapsed_ms(start),
        )
        _log_goal_recognition_run(run, raw_input=text)
        return run

    try:
        agent = GoalRecognitionAgent()
        recognize_async = getattr(agent, "recognize_async", None)
        if callable(recognize_async):
            recognition = await recognize_async(text)
        else:
            recognition = agent.recognize(text)
        _validate_llm_recognition_or_raise(text, recognition)
        run = GoalRecognitionRun(
            recognition=recognition,
            status="success",
            provider=provider,
            model_name=model_name,
            fallback=False,
            fallback_reason=None,
            error_message=None,
            latency_ms=_elapsed_ms(start),
        )
        _log_goal_recognition_run(run, raw_input=text)
        return run
    except (GoalRecognitionError, LLMClientError) as exc:
        fallback_reason = _fallback_reason_from_exception(exc)
        error_message = _truncate(str(exc), 500)
        logger.warning(
            "Goal recognition LLM agent failed; falling back to rules",
            extra={
                "error_type": exc.__class__.__name__,
                "fallback_reason": fallback_reason,
                "error_message": error_message,
            },
        )
    except Exception as exc:
        fallback_reason = FALLBACK_UNKNOWN_ERROR
        error_message = _truncate(str(exc), 500)
        logger.exception(
            "Unexpected goal recognition LLM agent failure; falling back to rules",
            extra={
                "error_type": exc.__class__.__name__,
                "fallback_reason": fallback_reason,
                "error_message": error_message,
            },
        )
    recognition = _safe_rule_recognition(text)
    run = GoalRecognitionRun(
        recognition=recognition,
        status="fallback",
        provider=provider,
        model_name=model_name,
        fallback=True,
        fallback_reason=fallback_reason,
        error_message=error_message,
        latency_ms=_elapsed_ms(start),
    )
    _log_goal_recognition_run(run, raw_input=text)
    return run


def _llm_goal_recognition_configured() -> bool:
    settings = get_settings()
    return bool(settings.llm_enabled and settings.llm_base_url and settings.llm_model)


def _fallback_reason_from_exception(exc: Exception) -> str:
    if isinstance(exc, LLMProviderDisabledError):
        return FALLBACK_PROVIDER_DISABLED
    if isinstance(exc, LLMTimeoutError):
        return FALLBACK_LLM_TIMEOUT
    if isinstance(exc, LLMEmptyResponseError):
        return FALLBACK_LLM_EMPTY_RESPONSE
    if isinstance(exc, GoalRecognitionError):
        return exc.fallback_reason
    if isinstance(exc, LLMClientError):
        return getattr(exc, "fallback_reason", FALLBACK_LLM_UNAVAILABLE)
    return FALLBACK_UNKNOWN_ERROR


def _validate_llm_recognition_or_raise(
    text: str,
    recognition: dict[str, Any],
) -> None:
    questions = recognition.get("clarification_questions") or []
    has_core_signal = any(
        recognition.get(field)
        for field in ("domain", "topic", "target_depth", "intent_type")
    )
    if not questions and (_is_too_short(text) or not has_core_signal):
        raise GoalRecognitionError(
            "goal recognition output lacks clarification for insufficient input"
        )


def _safe_rule_recognition(text: str) -> dict[str, Any]:
    try:
        return _recognize_by_rules(text)
    except Exception as exc:
        logger.exception(
            "Goal recognition rule fallback failed; returning minimal result",
            extra={
                "error_type": exc.__class__.__name__,
                "error_message": _truncate(str(exc), 500),
            },
        )
        return {
            "domain": None,
            "topic": _truncate(text, 128),
            "target_depth": "理解核心概念",
            "intent_type": "项目实操",
            "clarification_needed": True,
            "clarification_questions": [
                "请补充你想学习的具体主题、当前基础和期望产出。"
            ],
            "confidence": 0.3,
        }


def _log_goal_recognition_run(run: GoalRecognitionRun, *, raw_input: str) -> None:
    logger.info(
        "Goal recognition agent completed",
        extra={
            "agent_name": "GoalRecognitionAgent",
            "provider": run.provider,
            "model_name": run.model_name,
            "status": run.status,
            "fallback_reason": run.fallback_reason,
            "latency_ms": run.latency_ms,
            "input_summary": _truncate(raw_input, 200),
            "output_summary": _recognition_output_summary(run.recognition),
            "error_message": _truncate(run.error_message or "", 500),
        },
    )


def submit_goal_clarification(
    db: Session,
    *,
    user_id: int,
    goal_id: int,
    answers: dict[str, str],
) -> dict[str, Any]:
    goal = _get_goal_for_user(db, user_id=user_id, goal_id=goal_id)
    normalized_answers = {
        _normalize_text(question): _normalize_text(answer)
        for question, answer in answers.items()
    }

    existing_answers = goal.clarification_answers or {}
    goal.clarification_answers = {**existing_answers, **normalized_answers}
    goal.clarification_needed = False

    combined_text = " ".join([goal.raw_input, *normalized_answers.values()])
    recognition = _recognize_by_rules(combined_text)
    _fill_missing_recognition_fields(goal, recognition)

    db.commit()
    db.refresh(goal)

    return {
        "goal_id": goal.id,
        "clarification_needed": goal.clarification_needed,
        "clarification_answers": goal.clarification_answers or {},
    }


def confirm_learning_goal(
    db: Session,
    *,
    user_id: int,
    goal_id: int,
) -> dict[str, Any]:
    goal = _get_goal_for_user(db, user_id=user_id, goal_id=goal_id)
    goal.confirmed = True
    db.commit()
    db.refresh(goal)

    return {"goal_id": goal.id, "confirmed": goal.confirmed}


def _goal_plan_payload(goal: LearningGoal) -> dict[str, Any]:
    return {
        "raw_learning_goal": goal.raw_input,
        "goal_recognition_result": {
            "topic": goal.topic or "",
            "domain": goal.domain or "",
            "target_depth": goal.target_depth or "",
            "intent_type": goal.intent_type or "",
            "confidence": float(goal.confidence) if goal.confidence is not None else None,
        },
    }


def preview_goal_plan(db: Session, *, user_id: int, goal_id: int) -> dict[str, Any]:
    """Produce a planning draft for the goal without creating a task.

    Phase 1.1 plan-first (decision B): the user confirms/edits THIS draft;
    only the confirmed version is frozen onto the goal.
    """

    from app.agents.course_planning_agent import CoursePlanningAgent

    goal = _get_goal_for_user(db, user_id=user_id, goal_id=goal_id)
    plan = CoursePlanningAgent().plan(_goal_plan_payload(goal))
    anchors = plan_chapter_anchors(plan)
    if not anchors:
        raise AppException(
            code=502,
            message="planning_outline_empty",
            error={"reason_code": "planning_outline_empty"},
        )
    return {
        "goal_id": goal.id,
        "contract_version": FROZEN_OUTLINE_CONTRACT_VERSION,
        "plan": plan,
        "outline_hash": outline_hash_for_plan(plan),
        "chapter_count": len(anchors),
    }


def confirm_goal_plan(
    db: Session,
    *,
    user_id: int,
    goal_id: int,
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Freeze the confirmed outline onto the goal (Plan 1.1).

    The stored envelope keeps the full plan plus a canonical hash over its
    normalized chapter anchors; generation tasks snapshot it verbatim so the
    planning stage replays exactly what the user confirmed.
    """

    from datetime import datetime, timezone

    goal = _get_goal_for_user(db, user_id=user_id, goal_id=goal_id)
    anchors = plan_chapter_anchors(plan)
    if not anchors:
        raise AppException(
            code=400,
            message="planning_outline_invalid",
            error={"reason_code": "planning_outline_empty"},
        )
    confirmed_at = datetime.now(timezone.utc).isoformat()
    entry = frozen_outline_entry(plan=plan, confirmed_at=confirmed_at)
    goal.plan_outline = entry
    goal.outline_hash = entry["outline_hash"]
    goal.outline_frozen_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(goal)
    return {
        "goal_id": goal.id,
        "contract_version": FROZEN_OUTLINE_CONTRACT_VERSION,
        "outline_hash": goal.outline_hash,
        "frozen_at": goal.outline_frozen_at.isoformat(),
        "chapter_count": len(anchors),
    }


def get_goal_frozen_plan(
    db: Session,
    *,
    user_id: int,
    goal_id: int,
) -> dict[str, Any]:
    """Return the current frozen-outline state for the goal."""

    goal = _get_goal_for_user(db, user_id=user_id, goal_id=goal_id)
    entry = goal.plan_outline if isinstance(goal.plan_outline, dict) else {}
    plan = entry.get("plan") if isinstance(entry.get("plan"), dict) else None
    return {
        "goal_id": goal.id,
        "frozen": plan is not None,
        "contract_version": FROZEN_OUTLINE_CONTRACT_VERSION,
        "outline_hash": goal.outline_hash if plan is not None else None,
        "frozen_at": (
            goal.outline_frozen_at.isoformat() if goal.outline_frozen_at else None
        ),
        "chapter_count": len(plan_chapter_anchors(plan)) if plan is not None else 0,
        "plan": plan,
    }


def _get_goal_for_user(db: Session, *, user_id: int, goal_id: int) -> LearningGoal:
    goal = db.scalar(
        select(LearningGoal).where(
            LearningGoal.id == goal_id,
            LearningGoal.user_id == user_id,
        )
    )
    if goal is None:
        raise AppException(code=404, message="learning goal not found")
    return goal


def _recognize_by_rules(text: str) -> dict[str, Any]:
    domain = _match_rule(text, DOMAIN_RULES)
    topic = _match_rule(text, TOPIC_RULES)
    target_depth = _infer_target_depth(text)
    intent_type = _infer_intent_type(text)
    clarification_questions = _build_clarification_questions(
        text=text,
        domain=domain,
        topic=topic,
        target_depth=target_depth,
        intent_type=intent_type,
    )

    return {
        "domain": domain,
        "topic": topic,
        "target_depth": target_depth,
        "intent_type": intent_type,
        "clarification_needed": bool(clarification_questions),
        "clarification_questions": clarification_questions,
        "confidence": _infer_confidence(
            text=text,
            domain=domain,
            topic=topic,
            target_depth=target_depth,
            intent_type=intent_type,
        ),
    }


def _match_rule(text: str, rules: list[tuple[str, list[str]]]) -> str | None:
    lowered = text.lower()
    for value, keywords in rules:
        if any(keyword.lower() in lowered for keyword in keywords):
            return value
    return None


def _infer_target_depth(text: str) -> str | None:
    lowered = text.lower()
    if any(keyword.lower() in lowered for keyword in ADVANCED_KEYWORDS):
        return "深入理解与独立设计"
    if any(keyword.lower() in lowered for keyword in PROJECT_KEYWORDS):
        return "完成一个可运行Demo"
    if any(keyword.lower() in lowered for keyword in EXAM_KEYWORDS):
        return "掌握考试重点"
    if any(keyword.lower() in lowered for keyword in CONCEPT_KEYWORDS):
        return "理解核心概念"
    return None


def _infer_intent_type(text: str) -> str | None:
    lowered = text.lower()
    if any(keyword.lower() in lowered for keyword in EXAM_KEYWORDS):
        return "考试准备"
    if any(keyword.lower() in lowered for keyword in PROJECT_KEYWORDS):
        return "项目实操"
    if any(keyword.lower() in lowered for keyword in ADVANCED_KEYWORDS):
        return "进阶提升"
    if any(keyword.lower() in lowered for keyword in CONCEPT_KEYWORDS):
        return "理论理解"
    return None


def _build_clarification_questions(
    *,
    text: str,
    domain: str | None,
    topic: str | None,
    target_depth: str | None,
    intent_type: str | None,
) -> list[str]:
    questions: list[str] = []
    if _is_too_short(text):
        questions.append("请补充你想学习的具体主题、当前基础和期望产出。")
    if domain is None or topic is None:
        questions.append("你希望学习的具体技术方向或主题是什么？")
    if target_depth is None:
        questions.append("你希望达到了解概念、完成练习还是做出项目 Demo？")
    if intent_type is None:
        questions.append("你希望课程更偏概念理解、项目实操还是考试准备？")
    return questions


def _infer_confidence(
    *,
    text: str,
    domain: str | None,
    topic: str | None,
    target_depth: str | None,
    intent_type: str | None,
) -> float:
    confidence = 0.35
    if domain is not None:
        confidence += 0.2
    if topic is not None:
        confidence += 0.2
    if target_depth is not None:
        confidence += 0.15
    if intent_type is not None:
        confidence += 0.1
    if _is_too_short(text):
        confidence -= 0.1
    return round(max(0.2, min(confidence, 0.95)), 4)


def _fill_missing_recognition_fields(
    goal: LearningGoal,
    recognition: dict[str, Any],
) -> None:
    for field in ("domain", "topic", "target_depth", "intent_type"):
        if getattr(goal, field) is None and recognition[field] is not None:
            setattr(goal, field, recognition[field])

    if goal.confidence is None:
        goal.confidence = _to_decimal(recognition["confidence"])
    else:
        goal.confidence = max(goal.confidence, _to_decimal(recognition["confidence"]))


def _recognition_response(
    goal: LearningGoal,
    *,
    run: GoalRecognitionRun,
    raw_input: str,
) -> dict[str, Any]:
    result = {
        "learning_goal_id": goal.id,
        "domain": goal.domain or "",
        "topic": goal.topic or "",
        "target_depth": goal.target_depth or "",
        "intent_type": goal.intent_type or "",
        "clarification_needed": goal.clarification_needed,
        "clarification_questions": goal.clarification_questions or [],
        "confidence": _decimal_to_float(goal.confidence),
    }
    result.update(
        {
            "agent_trace": [_build_goal_agent_trace(run, raw_input=raw_input)],
            "llm_provider": run.provider,
            "model_name": run.model_name,
            "fallback": run.fallback,
            "fallback_reason": run.fallback_reason,
        }
    )
    return result


def _build_goal_agent_trace(
    run: GoalRecognitionRun,
    *,
    raw_input: str,
) -> dict[str, Any]:
    return {
        "agent": "GoalRecognitionAgent",
        "status": run.status,
        "summary": (
            "智能体使用备用规则完成识别"
            if run.fallback
            else "已完成学习目标识别"
        ),
        "input_summary": _truncate(raw_input, 200),
        "output_summary": _recognition_output_summary(run.recognition),
        "output": {
            "domain": run.recognition.get("domain") or "",
            "topic": run.recognition.get("topic") or "",
            "target_depth": run.recognition.get("target_depth") or "",
            "intent_type": run.recognition.get("intent_type") or "",
            "clarification_needed": bool(run.recognition.get("clarification_needed")),
            "clarification_questions": run.recognition.get("clarification_questions")
            or [],
            "confidence": run.recognition.get("confidence") or 0.0,
        },
        "llm_provider": run.provider,
        "model_name": run.model_name,
        "fallback": run.fallback,
        "fallback_reason": run.fallback_reason,
        "latency_ms": run.latency_ms,
    }


def _recognition_output_summary(recognition: dict[str, Any]) -> str:
    topic = recognition.get("topic") or recognition.get("domain") or "待澄清主题"
    summary = (
        f"识别主题为{topic}，目标深度为"
        f"{recognition.get('target_depth') or '待澄清'}，"
        f"意图为{recognition.get('intent_type') or '待澄清'}。"
    )
    questions = recognition.get("clarification_questions") or []
    if questions:
        summary = f"{summary} 需要追问：{'；'.join(str(item) for item in questions[:2])}"
    return _truncate(summary, 300)


def _normalize_text(value: str) -> str:
    normalized = " ".join(value.strip().split())
    if not normalized:
        raise AppException(code=400, message="raw_input cannot be blank")
    return normalized


def _is_too_short(text: str) -> bool:
    return len(text.replace(" ", "")) < 8


def _to_decimal(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def _decimal_to_float(value: Decimal | None) -> float:
    return 0.0 if value is None else float(value)


def _elapsed_ms(start: float) -> int:
    return int((perf_counter() - start) * 1000)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return f"{value[: max(limit - 3, 0)]}..."
