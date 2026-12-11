import asyncio
import json
import logging
import re
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.learning_assessment import (
    LearningAssessmentRequest,
    LearningAssessmentResult,
)
from app.services.llm_service import build_json_prompt, chat, safe_json_loads


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]

REQUIRED_LEARNING_ASSESSMENT_FIELDS = (
    "overall_status",
    "completion_rate",
    "mastery_level",
    "strengths",
    "weaknesses",
    "risk_flags",
    "next_actions",
    "review_suggestion",
    "encouragement",
    "confidence",
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)

LEARNING_ASSESSMENT_SYSTEM_PROMPT = build_json_prompt(
    """你是“智学工坊”的学习评估 Agent。
请根据用户学习目标、课程计划、学习记录和练习情况，评估用户当前学习状态。
请只输出合法 JSON。
不要输出 markdown。
不要输出解释文字。
如果学习记录不足，请明确说明评估置信度较低，不要编造学习行为。
建议要具体、可执行。

JSON 必须包含以下字段：
{
  "overall_status": "正常推进",
  "completion_rate": 0.45,
  "mastery_level": "基础掌握中",
  "strengths": [],
  "weaknesses": [],
  "risk_flags": [],
  "next_actions": [],
  "review_suggestion": "",
  "encouragement": "",
  "confidence": 0.72,
  "source": "llm"
}

字段约束：
- completion_rate 必须是 0 到 1 之间的小数。
- strengths、weaknesses、risk_flags、next_actions 必须是字符串数组。
- next_actions 必须具体到可执行动作。
- 如果学习记录为空或不足，confidence 应低于 0.5，并在 weaknesses 或 risk_flags 中说明数据不足。
- 不要声称用户已经完成未出现在学习记录中的学习行为。"""
)


class LearningAssessmentError(Exception):
    """Raised when learning assessment output cannot be trusted."""


class LearningAssessmentAgent:
    def __init__(self, *, llm_chat: LLMChat | None = None) -> None:
        self.llm_chat = llm_chat or chat

    def assess(
        self,
        payload: LearningAssessmentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = LearningAssessmentRequest.model_validate(payload)
        return _run_async_from_sync(self.assess_async(request))

    async def assess_async(
        self,
        payload: LearningAssessmentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = LearningAssessmentRequest.model_validate(payload)
        try:
            return await self._assess_with_llm(request)
        except (LearningAssessmentError, ValidationError) as exc:
            logger.warning(
                "Learning assessment LLM agent failed; falling back to rules",
                extra={
                    "agent_name": "learning_assessment_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )
        except Exception as exc:
            logger.exception(
                "Unexpected learning assessment LLM agent failure; falling back to rules",
                extra={
                    "agent_name": "learning_assessment_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )

        fallback = assess_learning_by_rules(request)
        logger.info(
            "Learning assessment agent completed",
            extra={
                "agent_name": "learning_assessment_agent",
                "input": request.model_dump(),
                "source": fallback.get("source"),
                "output": fallback,
                "error_message": "",
            },
        )
        return fallback

    async def _assess_with_llm(self, request: LearningAssessmentRequest) -> dict[str, Any]:
        settings = get_settings()
        prompt_context = _build_prompt_context(request)
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": LEARNING_ASSESSMENT_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请根据以下学习评估输入生成结构化 JSON，不要输出解释文字："
                        f"{json.dumps(prompt_context, ensure_ascii=False)}"
                    ),
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1200),
            temperature=settings.llm_temperature,
            response_format="json_object",
        )
        if response_text is None:
            raise LearningAssessmentError(
                "learning assessment LLM service returned no content"
            )

        parsed = parse_learning_assessment_response(response_text)
        logger.info(
            "Learning assessment agent completed",
            extra={
                "agent_name": "learning_assessment_agent",
                "input": request.model_dump(),
                "source": parsed.get("source"),
                "output": parsed,
                "error_message": "",
            },
        )
        return parsed


def parse_learning_assessment_response(response_text: str | None) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise LearningAssessmentError("learning assessment output is empty")
    cleaned_text = strip_think_blocks(response_text)
    parsed = safe_json_loads(cleaned_text)
    if not isinstance(parsed, dict):
        raise LearningAssessmentError("learning assessment output is not a JSON object")
    return _normalize_learning_assessment(parsed, source="llm")


def assess_learning_by_rules(
    payload: LearningAssessmentRequest | dict[str, Any],
) -> dict[str, Any]:
    request = LearningAssessmentRequest.model_validate(payload)
    stats = _build_learning_stats(request)

    if stats["completion_rate"] < 0.2:
        overall_status = "刚开始学习"
        mastery_level = "待观察"
    elif stats["completion_rate"] <= 0.7:
        overall_status = "正常推进"
        mastery_level = "基础掌握中"
    else:
        overall_status = "接近完成"
        mastery_level = "较好"

    strengths = _infer_strengths(request, stats)
    weaknesses = _infer_weaknesses(stats)
    risk_flags = _infer_risk_flags(stats)
    next_actions = _infer_next_actions(stats)

    result = {
        "overall_status": overall_status,
        "completion_rate": stats["completion_rate"],
        "mastery_level": mastery_level,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "risk_flags": risk_flags,
        "next_actions": next_actions,
        "review_suggestion": _build_review_suggestion(stats),
        "encouragement": _build_encouragement(stats),
        "confidence": _infer_rule_confidence(request, stats),
        "source": "fallback",
    }
    return LearningAssessmentResult.model_validate(result).model_dump()


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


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
        raise LearningAssessmentError("learning assessment async runner returned no result")
    return result


def _normalize_learning_assessment(
    parsed: dict[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    missing_fields = [
        field for field in REQUIRED_LEARNING_ASSESSMENT_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise LearningAssessmentError(
            f"learning assessment output missing fields: {', '.join(missing_fields)}"
        )

    result = {
        "overall_status": _required_text(parsed.get("overall_status"), "overall_status", 64),
        "completion_rate": _clamp_float(parsed.get("completion_rate"), default=None),
        "mastery_level": _required_text(parsed.get("mastery_level"), "mastery_level", 64),
        "strengths": _normalize_list(parsed.get("strengths"), max_items=8),
        "weaknesses": _normalize_list(parsed.get("weaknesses"), max_items=8),
        "risk_flags": _normalize_list(parsed.get("risk_flags"), max_items=8),
        "next_actions": _normalize_list(parsed.get("next_actions"), max_items=8),
        "review_suggestion": _required_text(
            parsed.get("review_suggestion"),
            "review_suggestion",
            240,
        ),
        "encouragement": _required_text(parsed.get("encouragement"), "encouragement", 240),
        "confidence": _clamp_float(parsed.get("confidence"), default=None),
        "source": source,
    }
    if not result["next_actions"]:
        raise LearningAssessmentError("learning assessment next_actions cannot be empty")
    return LearningAssessmentResult.model_validate(result).model_dump()


def _build_prompt_context(request: LearningAssessmentRequest) -> dict[str, Any]:
    stats = _build_learning_stats(request)
    return {
        "user_profile": request.user_profile,
        "course_plan": request.course_plan,
        "learning_records": request.learning_records.model_dump(),
        "goal_recognition_result": request.goal_recognition_result,
        "profile_diagnosis_result": request.profile_diagnosis_result,
        "computed_indicators": {
            "completion_rate": stats["completion_rate"],
            "practice_correct_rate": stats["practice_correct_rate"],
            "practice_count": stats["practice_count"],
            "has_learning_record": stats["has_learning_record"],
            "has_practice_data": stats["has_practice_data"],
            "data_insufficient": stats["data_insufficient"],
        },
    }


def _build_learning_stats(request: LearningAssessmentRequest) -> dict[str, Any]:
    records = request.learning_records
    inferred_total = _infer_total_chapters(request.course_plan)
    total_chapters = records.total_chapters or inferred_total
    completed_chapters = records.completed_chapters
    if total_chapters > 0:
        completed_chapters = min(completed_chapters, total_chapters)
        completion_rate = round(completed_chapters / total_chapters, 4)
    else:
        completion_rate = 0.0

    practice_summary = _summarize_practice_results(records.practice_results)
    has_learning_record = any(
        [
            records.completed_chapters > 0,
            records.total_chapters > 0,
            records.study_minutes > 0,
            bool(records.last_study_time),
            practice_summary["has_practice_data"],
        ]
    )

    return {
        "completed_chapters": completed_chapters,
        "total_chapters": total_chapters,
        "completion_rate": completion_rate,
        "study_minutes": records.study_minutes,
        "last_study_time": records.last_study_time,
        "last_study_stale": _is_last_study_stale(records.last_study_time),
        "has_learning_record": has_learning_record,
        "has_practice_data": practice_summary["has_practice_data"],
        "practice_count": practice_summary["practice_count"],
        "practice_correct_rate": practice_summary["practice_correct_rate"],
        "practice_accuracy_low": practice_summary["practice_accuracy_low"],
        "data_insufficient": not has_learning_record or total_chapters <= 0,
    }


def _infer_total_chapters(course_plan: dict[str, Any]) -> int:
    total = _normalize_int(course_plan.get("total_chapters"))
    if total > 0:
        return total

    chapters = course_plan.get("chapters")
    if isinstance(chapters, list):
        return len([chapter for chapter in chapters if isinstance(chapter, dict)])

    modules = course_plan.get("modules")
    if not isinstance(modules, list):
        return 0

    count = 0
    for module in modules:
        if not isinstance(module, dict):
            continue
        module_chapters = module.get("chapters")
        if isinstance(module_chapters, list):
            count += len([chapter for chapter in module_chapters if isinstance(chapter, dict)])
    return count


def _infer_strengths(
    request: LearningAssessmentRequest,
    stats: dict[str, Any],
) -> list[str]:
    strengths: list[str] = []
    if stats["completed_chapters"] > 0:
        strengths.append("已完成基础章节学习")
    if stats["completion_rate"] >= 0.7:
        strengths.append("课程推进进度较好")
    elif stats["completion_rate"] >= 0.2:
        strengths.append("学习进度已稳定推进")
    if (
        stats["has_practice_data"]
        and stats["practice_correct_rate"] is not None
        and stats["practice_correct_rate"] >= 0.7
    ):
        strengths.append("练习表现较稳定")
    if not strengths and _has_goal_or_course_context(request):
        strengths.append("学习目标和课程计划已建立")
    if not strengths:
        strengths.append("已具备学习评估入口，可继续补充记录")
    return _dedupe(strengths)[:8]


def _infer_weaknesses(stats: dict[str, Any]) -> list[str]:
    weaknesses: list[str] = []
    if stats["data_insufficient"]:
        weaknesses.append("学习记录不足")
    if stats["total_chapters"] > 0 and stats["completion_rate"] < 0.2:
        weaknesses.append("课程完成度较低")
    if not stats["has_practice_data"]:
        weaknesses.append("缺少练习数据")
        weaknesses.append("项目实践不足")
    elif stats["practice_accuracy_low"]:
        weaknesses.append("练习正确率偏低")
    return _dedupe(weaknesses)[:8]


def _infer_risk_flags(stats: dict[str, Any]) -> list[str]:
    risk_flags: list[str] = []
    if stats["study_minutes"] < 30:
        risk_flags.append("学习投入时间不足")
    if stats["last_study_time"] is None or stats["last_study_stale"]:
        risk_flags.append("学习连续性不足")
    if stats["data_insufficient"]:
        risk_flags.append("学习记录不足")
    if stats["practice_accuracy_low"]:
        risk_flags.append("练习掌握风险")
    return _dedupe(risk_flags)[:8]


def _infer_next_actions(stats: dict[str, Any]) -> list[str]:
    actions: list[str] = []
    if stats["completion_rate"] < 0.2:
        actions.extend(
            [
                "完成第一章或下一章学习，并记录完成状态",
                "整理本章 3 个核心概念",
            ]
        )
    elif stats["completion_rate"] <= 0.7:
        actions.extend(
            [
                "复习最近两个章节",
                "继续学习下一章节",
            ]
        )
    else:
        actions.extend(
            [
                "完成剩余章节收尾",
                "整理全课知识地图",
            ]
        )

    if not stats["has_practice_data"]:
        actions.append("完成一个小练习并记录结果")
    elif stats["practice_accuracy_low"]:
        actions.append("针对错题知识点完成一次专项复习")
        actions.append("重新完成一次低正确率练习")
    else:
        actions.append("完成一个综合练习巩固当前内容")

    return _dedupe(actions)[:8]


def _build_review_suggestion(stats: dict[str, Any]) -> str:
    if stats["data_insufficient"]:
        return "建议先补充章节完成数、学习时长和练习结果，再进行下一次复盘。"
    if stats["completion_rate"] > 0.7:
        return "建议完成剩余章节后进行一次全课复盘，并整理可复用笔记。"
    return "建议每完成 2 个章节进行一次复盘。"


def _build_encouragement(stats: dict[str, Any]) -> str:
    if stats["data_insufficient"]:
        return "当前学习记录较少，先从稳定记录学习进度开始，后续评估会更准确。"
    if stats["completion_rate"] < 0.2:
        return "学习刚开始，建议先保持连续投入，完成前两个章节后再复盘节奏。"
    if stats["completion_rate"] <= 0.7:
        return "当前已经完成部分学习内容，建议保持稳定节奏。"
    return "当前已经接近完成，继续收尾并通过综合练习巩固成果。"


def _infer_rule_confidence(
    request: LearningAssessmentRequest,
    stats: dict[str, Any],
) -> float:
    if stats["data_insufficient"]:
        return 0.35

    confidence = 0.52
    if stats["total_chapters"] > 0:
        confidence += 0.08
    if stats["study_minutes"] >= 30:
        confidence += 0.06
    if stats["last_study_time"]:
        confidence += 0.04
    if stats["has_practice_data"]:
        confidence += 0.08
    if request.goal_recognition_result:
        confidence += 0.04
    if request.profile_diagnosis_result:
        confidence += 0.03
    if stats["practice_accuracy_low"]:
        confidence -= 0.03
    return round(max(0.25, min(confidence, 0.82)), 4)


def _has_goal_or_course_context(request: LearningAssessmentRequest) -> bool:
    return bool(request.course_plan or request.goal_recognition_result)


def _summarize_practice_results(value: Any) -> dict[str, Any]:
    items = _flatten_practice_results(value)
    if not items:
        return {
            "has_practice_data": False,
            "practice_count": 0,
            "practice_correct_rate": None,
            "practice_accuracy_low": False,
        }

    rates = [
        rate for item in items if (rate := _extract_practice_rate(item)) is not None
    ]
    correct_rate = round(sum(rates) / len(rates), 4) if rates else None
    return {
        "has_practice_data": True,
        "practice_count": len(items),
        "practice_correct_rate": correct_rate,
        "practice_accuracy_low": correct_rate is not None and correct_rate < 0.6,
    }


def _flatten_practice_results(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, dict):
        if not value:
            return []
        items = value.get("items") or value.get("results") or value.get("submissions")
        if isinstance(items, list):
            flattened = [item for item in items if item is not None]
            aggregate = {key: item for key, item in value.items() if key not in {"items", "results", "submissions"}}
            if aggregate:
                flattened.append(aggregate)
            return flattened
        return [value]
    if isinstance(value, list):
        return [item for item in value if item is not None]
    if isinstance(value, tuple | set):
        return [item for item in value if item is not None]
    return []


def _extract_practice_rate(item: Any) -> float | None:
    if isinstance(item, bool):
        return 1.0 if item else 0.0
    if not isinstance(item, dict):
        return None

    for key in (
        "correct_rate",
        "accuracy",
        "accuracy_rate",
        "score_rate",
        "pass_rate",
    ):
        rate = _rate_from_value(item.get(key))
        if rate is not None:
            return rate

    score = _rate_from_value(item.get("score"))
    if score is not None:
        return score

    is_correct = item.get("is_correct")
    if isinstance(is_correct, bool):
        return 1.0 if is_correct else 0.0

    for correct_key, total_key in (
        ("correct_count", "total_count"),
        ("correct", "total"),
        ("right_count", "question_count"),
    ):
        correct = _normalize_float(item.get(correct_key))
        total = _normalize_float(item.get(total_key))
        if correct is not None and total is not None and total > 0:
            return round(max(0.0, min(correct / total, 1.0)), 4)

    return None


def _rate_from_value(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        normalized = value.strip().replace("%", "")
    else:
        normalized = value
    parsed = _normalize_float(normalized)
    if parsed is None:
        return None
    if parsed > 1:
        parsed = parsed / 100
    return round(max(0.0, min(parsed, 1.0)), 4)


def _is_last_study_stale(value: str | None) -> bool:
    if not value:
        return False
    parsed = _parse_datetime(value)
    if parsed is None:
        return True
    now = datetime.now(timezone.utc)
    return (now - parsed).days >= 7


def _parse_datetime(value: str) -> datetime | None:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _required_text(value: Any, field_name: str, max_length: int) -> str:
    text = _normalize_text(value)
    if text is None:
        raise LearningAssessmentError(f"learning assessment field is empty: {field_name}")
    return text[:max_length]


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


def _normalize_list(value: Any, *, max_items: int) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    elif isinstance(value, tuple | set):
        values = list(value)
    else:
        values = [value]

    return _dedupe(
        [
            normalized
            for item in values
            if (normalized := _normalize_text(item)) is not None
        ]
    )[:max_items]


def _normalize_int(value: Any) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return 0
    return max(parsed, 0)


def _normalize_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp_float(value: Any, *, default: float | None) -> float:
    parsed = _normalize_float(value)
    if parsed is None:
        if default is None:
            raise LearningAssessmentError("learning assessment numeric field is invalid")
        parsed = default
    return round(max(0.0, min(parsed, 1.0)), 4)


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
