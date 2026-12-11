import asyncio
import json
import logging
import re
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.data.default_learning_resources import DEFAULT_LEARNING_RESOURCES
from app.schemas.resource_recommendation import (
    LearningResource,
    ResourceRecommendationRequest,
    ResourceRecommendationResult,
)
from app.services.llm_service import build_json_prompt, chat, safe_json_loads


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]

MAX_LLM_RESPONSE_CHARS = 5000
MAX_RECOMMENDATIONS = 5
MIN_FALLBACK_RECOMMENDATIONS = 3

REQUIRED_RECOMMENDATION_FIELDS = (
    "recommendations",
    "recommendation_summary",
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)

RESOURCE_RECOMMENDATION_SYSTEM_PROMPT = build_json_prompt(
    """你是“智学工坊”的资源推荐 Agent。
你只能从 candidate_resources 中选择资源。
不能编造 candidate_resources 之外的资源。
不能编造真实链接。
不要输出 url 字段。
请根据用户学习目标、画像诊断结果和课程计划，从候选资源中选择最合适的资源。
模型只负责排序候选资源，并为推荐结果生成理由。
请只输出合法 JSON。
不要输出 markdown。
不要输出解释文字。

JSON 必须包含以下字段：
{
  "recommendations": [
    {
      "resource_id": "python_basic_001",
      "reason": "该资源适合当前用户补齐 Python 基础语法。",
      "matched_tags": ["Python", "编程基础"],
      "priority": 1
    }
  ],
  "recommendation_summary": "优先推荐基础资料和练习型资源，帮助用户完成入门阶段学习。",
  "source": "llm"
}

约束：
- recommendations 只能包含 candidate_resources 中已经存在的 resource_id。
- 不要输出候选资源以外的 title、resource_type、difficulty 或 url。
- priority 从 1 开始，数字越小优先级越高。
- matched_tags 只能来自对应候选资源的 topic_tags。
- 信息不足时，也只能从 candidate_resources 中保守选择通用资源。"""
)


class ResourceRecommendationError(Exception):
    """Raised when resource recommendation output cannot be trusted."""


class ResourceRecommendationAgent:
    def __init__(self, *, llm_chat: LLMChat | None = None) -> None:
        self.llm_chat = llm_chat or chat

    def recommend(
        self,
        payload: ResourceRecommendationRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = ResourceRecommendationRequest.model_validate(payload)
        return _run_async_from_sync(self.recommend_async(request))

    async def recommend_async(
        self,
        payload: ResourceRecommendationRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = ResourceRecommendationRequest.model_validate(payload)
        try:
            return await self._recommend_with_llm(request)
        except (ResourceRecommendationError, ValidationError) as exc:
            logger.warning(
                "Resource recommendation LLM agent failed; falling back to rules",
                extra={
                    "agent_name": "resource_recommendation_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )
        except Exception as exc:
            logger.exception(
                "Unexpected resource recommendation LLM agent failure; falling back to rules",
                extra={
                    "agent_name": "resource_recommendation_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )

        fallback = recommend_resources_by_rules(request)
        logger.info(
            "Resource recommendation agent completed",
            extra={
                "agent_name": "resource_recommendation_agent",
                "input": request.model_dump(),
                "source": fallback.get("source"),
                "output": fallback,
                "error_message": "",
            },
        )
        return fallback

    async def _recommend_with_llm(
        self,
        request: ResourceRecommendationRequest,
    ) -> dict[str, Any]:
        settings = get_settings()
        candidates = _resolve_candidate_resources(request)
        prompt_context = _build_prompt_context(request, candidates)
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": RESOURCE_RECOMMENDATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请根据以下上下文从 candidate_resources 中选择资源并排序，"
                        "只返回 JSON："
                        f"{json.dumps(prompt_context, ensure_ascii=False)}"
                    ),
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1200),
            temperature=settings.llm_temperature,
            response_format="json_object",
        )
        if response_text is None:
            raise ResourceRecommendationError(
                "resource recommendation LLM service returned no content"
            )

        parsed = parse_resource_recommendation_response(
            response_text,
            candidate_resources=candidates,
        )
        logger.info(
            "Resource recommendation agent completed",
            extra={
                "agent_name": "resource_recommendation_agent",
                "input": request.model_dump(),
                "source": parsed.get("source"),
                "output": parsed,
                "error_message": "",
            },
        )
        return parsed


def parse_resource_recommendation_response(
    response_text: str | None,
    *,
    candidate_resources: list[LearningResource | dict[str, Any]],
) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise ResourceRecommendationError("resource recommendation output is empty")
    if len(response_text) > MAX_LLM_RESPONSE_CHARS:
        raise ResourceRecommendationError("resource recommendation output is too long")

    cleaned_text = strip_think_blocks(response_text)
    parsed = safe_json_loads(cleaned_text)
    if not isinstance(parsed, dict):
        raise ResourceRecommendationError(
            "resource recommendation output is not a JSON object"
        )
    return _normalize_recommendation_result(
        parsed,
        candidate_resources=_normalize_candidate_resources(candidate_resources),
        source="llm",
    )


def recommend_resources_by_rules(
    payload: ResourceRecommendationRequest | dict[str, Any],
) -> dict[str, Any]:
    request = ResourceRecommendationRequest.model_validate(payload)
    candidates = _resolve_candidate_resources(request)
    if not candidates:
        result = {
            "recommendations": [],
            "recommendation_summary": "暂无可用候选资源，请先接入资源库或补充候选资源。",
            "source": "fallback",
        }
        return ResourceRecommendationResult.model_validate(result).model_dump()

    context = _build_matching_context(request)
    scored: list[tuple[float, int, LearningResource, list[str]]] = []
    for index, resource in enumerate(candidates):
        score, matched_tags = _score_resource(resource, context)
        scored.append((score, index, resource, matched_tags))

    scored.sort(key=lambda item: (-item[0], item[1]))
    limit = min(MAX_RECOMMENDATIONS, len(scored))
    if len(scored) >= MIN_FALLBACK_RECOMMENDATIONS:
        limit = max(MIN_FALLBACK_RECOMMENDATIONS, limit)
    selected = scored[:limit]

    recommendations = []
    for priority, (_, _, resource, matched_tags) in enumerate(selected, start=1):
        effective_tags = matched_tags or resource.topic_tags[:2]
        recommendations.append(
            {
                "resource_id": resource.resource_id,
                "title": resource.title,
                "resource_type": resource.resource_type,
                "difficulty": resource.difficulty,
                "reason": _build_rule_reason(
                    resource=resource,
                    matched_tags=effective_tags,
                    topic=context["topic"],
                    recommended_difficulty=context["recommended_difficulty"],
                ),
                "matched_tags": effective_tags,
                "priority": priority,
            }
        )

    result = {
        "recommendations": recommendations,
        "recommendation_summary": _build_rule_summary(
            topic=context["topic"],
            recommended_difficulty=context["recommended_difficulty"],
            recommendations=recommendations,
        ),
        "source": "fallback",
    }
    return ResourceRecommendationResult.model_validate(result).model_dump()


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
        raise ResourceRecommendationError(
            "resource recommendation async runner returned no result"
        )
    return result


def _normalize_recommendation_result(
    parsed: dict[str, Any],
    *,
    candidate_resources: list[LearningResource],
    source: str,
) -> dict[str, Any]:
    missing_fields = [
        field for field in REQUIRED_RECOMMENDATION_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise ResourceRecommendationError(
            f"resource recommendation output missing fields: {', '.join(missing_fields)}"
        )

    raw_recommendations = parsed.get("recommendations")
    if not isinstance(raw_recommendations, list):
        raise ResourceRecommendationError(
            "resource recommendation recommendations must be a list"
        )

    candidate_by_id = {resource.resource_id: resource for resource in candidate_resources}
    recommendations = []
    seen_resource_ids: set[str] = set()
    for order, item in enumerate(raw_recommendations, start=1):
        if not isinstance(item, dict):
            continue
        resource_id = _normalize_text(item.get("resource_id"))
        if not resource_id or resource_id in seen_resource_ids:
            continue
        resource = candidate_by_id.get(resource_id)
        if resource is None:
            continue

        reason = _normalize_text(item.get("reason"))
        if not reason:
            raise ResourceRecommendationError(
                "resource recommendation item reason is empty"
            )
        matched_tags = _restrict_matched_tags(item.get("matched_tags"), resource)
        priority = _normalize_priority(item.get("priority"), default=order)
        recommendations.append(
            {
                "resource_id": resource.resource_id,
                "title": resource.title,
                "resource_type": resource.resource_type,
                "difficulty": resource.difficulty,
                "reason": reason[:240],
                "matched_tags": matched_tags,
                "priority": priority,
            }
        )
        seen_resource_ids.add(resource_id)
        if len(recommendations) >= MAX_RECOMMENDATIONS:
            break

    if not recommendations:
        raise ResourceRecommendationError(
            "resource recommendation output contains no valid candidate resource"
        )

    recommendations.sort(key=lambda item: item["priority"])
    for priority, item in enumerate(recommendations, start=1):
        item["priority"] = priority

    result = {
        "recommendations": recommendations,
        "recommendation_summary": _required_text(
            parsed.get("recommendation_summary"),
            "recommendation_summary",
            300,
        ),
        "source": source,
    }
    return ResourceRecommendationResult.model_validate(result).model_dump()


def _resolve_candidate_resources(
    request: ResourceRecommendationRequest,
) -> list[LearningResource]:
    if request.candidate_resources:
        return _dedupe_resources(list(request.candidate_resources))
    return _normalize_candidate_resources(DEFAULT_LEARNING_RESOURCES)


def _normalize_candidate_resources(
    resources: list[LearningResource | dict[str, Any]],
) -> list[LearningResource]:
    normalized: list[LearningResource] = []
    for item in resources:
        try:
            resource = (
                item
                if isinstance(item, LearningResource)
                else LearningResource.model_validate(item)
            )
        except ValidationError:
            continue
        normalized.append(resource)
    return _dedupe_resources(normalized)


def _dedupe_resources(resources: list[LearningResource]) -> list[LearningResource]:
    result: list[LearningResource] = []
    seen: set[str] = set()
    for resource in resources:
        if resource.resource_id in seen:
            continue
        result.append(resource)
        seen.add(resource.resource_id)
    return result


def _build_prompt_context(
    request: ResourceRecommendationRequest,
    candidates: list[LearningResource],
) -> dict[str, Any]:
    return {
        "goal_recognition_result": request.goal_recognition_result,
        "profile_diagnosis_result": request.profile_diagnosis_result,
        "course_plan": request.course_plan,
        "current_chapter": request.current_chapter or {},
        "candidate_resources": [
            {
                "resource_id": resource.resource_id,
                "title": resource.title,
                "resource_type": resource.resource_type,
                "topic_tags": resource.topic_tags,
                "difficulty": resource.difficulty,
                "description": resource.description,
                "source_type": resource.source_type,
            }
            for resource in candidates
        ],
    }


def _build_matching_context(request: ResourceRecommendationRequest) -> dict[str, Any]:
    raw_texts = _collect_context_texts(request)
    keywords = _expand_keywords(raw_texts)
    topic = _infer_topic(request, raw_texts)
    recommended_difficulty = _infer_recommended_difficulty(request)
    return {
        "texts": raw_texts,
        "keywords": keywords,
        "topic": topic,
        "recommended_difficulty": recommended_difficulty,
        "difficulty_levels": _difficulty_levels_from_text(recommended_difficulty),
        "prefers_practice": _contains_any(
            raw_texts,
            ["练习", "实操", "项目", "demo", "Demo", "应用", "题型", "训练"],
        ),
    }


def _collect_context_texts(request: ResourceRecommendationRequest) -> list[str]:
    texts: list[str] = []
    texts.extend(_iter_text_values(request.goal_recognition_result, max_depth=3))
    texts.extend(_iter_text_values(request.profile_diagnosis_result, max_depth=3))
    texts.extend(_iter_text_values(request.course_plan, max_depth=5))
    if request.current_chapter:
        texts.extend(_iter_text_values(request.current_chapter, max_depth=3))
    return _dedupe_texts(texts)


def _iter_text_values(value: Any, *, max_depth: int) -> list[str]:
    if max_depth < 0 or value is None:
        return []
    if isinstance(value, str):
        normalized = _normalize_text(value)
        return [normalized] if normalized else []
    if isinstance(value, int | float | bool):
        return []
    if isinstance(value, dict):
        texts: list[str] = []
        for item in value.values():
            texts.extend(_iter_text_values(item, max_depth=max_depth - 1))
        return texts
    if isinstance(value, list | tuple | set):
        texts = []
        for item in value:
            texts.extend(_iter_text_values(item, max_depth=max_depth - 1))
        return texts
    return []


def _score_resource(
    resource: LearningResource,
    context: dict[str, Any],
) -> tuple[float, list[str]]:
    score = 0.0
    matched_tags = _matched_tags(resource.topic_tags, context["keywords"], context["texts"])
    score += len(matched_tags) * 12

    searchable_text = " ".join(
        [resource.title, resource.description, " ".join(resource.topic_tags)]
    )
    for keyword in context["keywords"]:
        if _fuzzy_contains(searchable_text, keyword):
            score += 2.0

    difficulty_score = _difficulty_score(
        resource.difficulty,
        context["difficulty_levels"],
    )
    score += difficulty_score

    if context["prefers_practice"] and resource.resource_type in {
        "practice",
        "project",
        "case",
        "example",
    }:
        score += 4.0

    if resource.source_type == "internal_mock":
        score += 0.1

    return score, matched_tags


def _matched_tags(
    tags: list[str],
    keywords: list[str],
    texts: list[str],
) -> list[str]:
    matched: list[str] = []
    for tag in tags:
        if any(_fuzzy_contains(tag, keyword) for keyword in keywords) or any(
            _fuzzy_contains(text, tag) for text in texts
        ):
            matched.append(tag)
    return _dedupe_texts(matched)[:6]


def _restrict_matched_tags(value: Any, resource: LearningResource) -> list[str]:
    raw_tags = _normalize_string_list(value, max_items=12)
    if not raw_tags:
        return resource.topic_tags[:3]
    allowed = {tag: tag for tag in resource.topic_tags}
    allowed_lower = {tag.lower(): tag for tag in resource.topic_tags}
    result: list[str] = []
    for tag in raw_tags:
        if tag in allowed:
            result.append(allowed[tag])
        elif tag.lower() in allowed_lower:
            result.append(allowed_lower[tag.lower()])
    return _dedupe_texts(result)[:6] or resource.topic_tags[:3]


def _build_rule_reason(
    *,
    resource: LearningResource,
    matched_tags: list[str],
    topic: str,
    recommended_difficulty: str,
) -> str:
    tag_text = "、".join(matched_tags[:3]) if matched_tags else topic
    if resource.resource_type in {"practice", "project", "case"}:
        return (
            f"该资源围绕{tag_text}提供练习或项目化材料，适合按"
            f"{recommended_difficulty}难度巩固当前学习目标。"
        )
    return (
        f"该资源与{topic}目标中的{tag_text}内容匹配，适合按"
        f"{recommended_difficulty}阶段补齐基础理解。"
    )


def _build_rule_summary(
    *,
    topic: str,
    recommended_difficulty: str,
    recommendations: list[dict[str, Any]],
) -> str:
    has_practice = any(
        item.get("resource_type") in {"practice", "project", "case"}
        for item in recommendations
    )
    if has_practice:
        return (
            f"优先推荐与{topic}相关的基础资料和练习型资源，帮助用户按"
            f"{recommended_difficulty}节奏完成理解、练习和阶段产出。"
        )
    return (
        f"优先推荐与{topic}相关的基础资料，帮助用户按"
        f"{recommended_difficulty}节奏建立学习入口。"
    )


def _infer_topic(request: ResourceRecommendationRequest, texts: list[str]) -> str:
    goal = request.goal_recognition_result
    for key in ("topic", "domain", "raw_learning_goal", "target_depth"):
        value = _normalize_text(goal.get(key))
        if value:
            return value[:80]
    course_title = _normalize_text(request.course_plan.get("course_title"))
    if course_title:
        return course_title[:80]
    return texts[0][:80] if texts else "当前学习目标"


def _infer_recommended_difficulty(request: ResourceRecommendationRequest) -> str:
    profile = request.profile_diagnosis_result
    for key in ("recommended_difficulty", "baseline_level", "base_level"):
        value = _normalize_text(profile.get(key))
        if value:
            return value[:64]
    difficulty = _normalize_text(request.course_plan.get("difficulty"))
    return difficulty[:64] if difficulty else "入门"


def _difficulty_score(
    resource_difficulty: str,
    preferred_levels: set[int],
) -> float:
    resource_levels = _difficulty_levels_from_text(resource_difficulty)
    if not resource_levels:
        return 0.0
    if resource_levels & preferred_levels:
        return 6.0
    if any(abs(resource_level - preferred_level) == 1 for resource_level in resource_levels for preferred_level in preferred_levels):
        return 2.0
    return 0.0


def _difficulty_levels_from_text(text: str | None) -> set[int]:
    normalized = (text or "").strip().lower()
    levels: set[int] = set()
    if any(keyword in normalized for keyword in ["beginner", "easy", "入门", "基础", "初学"]):
        levels.add(1)
    if any(keyword in normalized for keyword in ["intermediate", "medium", "中级", "进阶", "提高"]):
        levels.add(2)
    if any(keyword in normalized for keyword in ["advanced", "hard", "高级", "困难", "拔高"]):
        levels.add(3)
    return levels or {1}


def _expand_keywords(texts: list[str]) -> list[str]:
    keywords = _dedupe_texts(
        token
        for text in texts
        for token in _split_keywords(text)
    )
    joined = " ".join(texts)
    aliases: list[str] = []
    if _contains_any([joined], ["Python", "python", "编程"]):
        aliases.extend(["Python", "编程基础", "语法基础"])
    if _contains_any([joined], ["数据分析", "pandas"]):
        aliases.extend(["数据分析", "pandas"])
    if _contains_any([joined], ["AI", "人工智能", "大模型", "LLM", "llm", "RAG", "智能体", "Agent", "应用开发"]):
        aliases.extend(["AI应用开发", "LLM", "RAG", "智能体", "应用开发"])
    if _contains_any([joined], ["考研数学", "高等数学", "线性代数", "数学"]):
        aliases.extend(["考研数学", "高等数学", "线性代数", "题型训练"])
    if _contains_any([joined], ["练习", "实操", "项目", "训练"]):
        aliases.extend(["练习", "项目", "题型训练"])
    return _dedupe_texts([*keywords, *aliases])[:40]


def _split_keywords(text: str) -> list[str]:
    normalized = _normalize_text(text)
    if not normalized:
        return []
    parts = re.split(r"[\s,，。；;、/|:：()（）\[\]【】]+", normalized)
    return [part for part in parts if len(part) >= 2][:12]


def _contains_any(texts: list[str], keywords: list[str]) -> bool:
    return any(
        keyword.lower() in text.lower()
        for text in texts
        for keyword in keywords
        if keyword
    )


def _fuzzy_contains(text: str, keyword: str) -> bool:
    normalized_text = text.lower()
    normalized_keyword = keyword.lower()
    return (
        normalized_keyword in normalized_text
        or normalized_text in normalized_keyword
    )


def _normalize_priority(value: Any, *, default: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        parsed = default
    return max(parsed, 1)


def _required_text(value: Any, field_name: str, max_length: int) -> str:
    text = _normalize_text(value)
    if text is None:
        raise ResourceRecommendationError(
            f"resource recommendation field is empty: {field_name}"
        )
    return text[:max_length]


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return " ".join(stripped.split()) or None
    return " ".join(str(value).strip().split()) or None


def _normalize_string_list(value: Any, *, max_items: int) -> list[str]:
    if value is None:
        values: list[Any] = []
    elif isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    elif isinstance(value, tuple | set):
        values = list(value)
    else:
        values = [value]

    return _dedupe_texts(
        normalized
        for item in values
        if (normalized := _normalize_text(item)) is not None
    )[:max_items]


def _dedupe_texts(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _normalize_text(value)
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result
