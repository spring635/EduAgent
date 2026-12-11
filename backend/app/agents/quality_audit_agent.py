import asyncio
import hashlib
import json
import logging
import re
import threading
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.quality_audit import QualityAuditIssue, QualityAuditRequest, QualityAuditResponse
from app.services.llm_service import (
    build_json_prompt,
    call_model_repair,
    chat,
    fallback_reason_from_exception,
    is_fail_closed_provider_observer_error,
    llm_finish_reason_for_content,
    mark_partial_output_recovered,
    parse_and_validate_structured_output,
    record_structured_output_failure,
    record_structured_output_metadata,
    record_structured_output_result,
)
from app.services.generation_budget import (
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchClassificationError,
)
from app.services.grounding_transport_service import GroundingTransportError


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]

REQUIRED_AUDIT_FIELDS = (
    "audit_status",
    "risk_level",
    "issues",
    "revision_suggestions",
    "missing_key_points",
    "difficulty_match",
    "topic_alignment",
    "should_regenerate",
    "confidence",
)

_SAFE_QUALITY_AUDIT_FAILURE_CODES = frozenset(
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

GENERIC_TERMS = {
    "ai",
    "demo",
    "json",
    "课程",
    "学习",
    "掌握",
    "了解",
    "理解",
    "入门",
    "进阶",
    "基础",
    "目标",
    "内容",
    "知识",
    "技能",
    "实操",
    "项目",
}

UNSUPPORTED_CLAIM_TERMS = (
    "研究表明",
    "官方数据",
    "权威机构",
    "论文指出",
    "最新研究",
    "100%",
    "百分之百",
    "绝对",
    "唯一标准",
)

PRIVACY_CANARY_PATTERN = re.compile(
    r"(FULL_LIVE_[A-Z_]*PRIVACY_CANARY_[0-9a-f]+|FullLive-[^\s\"']+-Only!)",
    re.IGNORECASE,
)

QUALITY_AUDIT_SYSTEM_PROMPT = """你是智学工坊的质量审核 Agent。
你的任务是审核课程规划、章节内容、练习测评是否匹配用户目标和学习画像。
只允许输出一个 JSON 对象，不要输出 Markdown、代码块、解释或推理过程。
JSON 必须包含以下字段：
{
  "audit_status": "pass",
  "risk_level": "low",
  "issues": [
    {
      "issue_type": "",
      "severity": "low",
      "location": "",
      "description": "",
      "suggestion": "",
      "evidence": "",
      "requires_regeneration": false
    }
  ],
  "revision_suggestions": [],
  "missing_key_points": [],
  "difficulty_match": 0.0,
  "topic_alignment": 0.0,
  "should_regenerate": false,
  "confidence": 0.0
}
审核约束：
- 只给审核结论和修改建议，不要直接改写课程内容。
- 检查跑题、难度不匹配、关键知识点遗漏、内容过空、明显幻觉风险。
- 检查练习题是否与章节目标和关键知识点一致。
- 不要做人工审核后台。
- 不要接入或声称使用 RAG。
- 不要开发 TTS。"""


COMPETITION_QUALITY_AUDIT_PROMPT = """
Competition contract profile: competition_rag_compact_v1.
- Use input_summary.planning.module_count, input_summary.chapter_content.chapter_count,
  input_summary.chapter_content.full_chapters, and input_summary.assessment.coverage as
  the authoritative actual structure for this request.
- Server-bounded compaction permits 2-4 modules and 4-6 full chapters. Do not require
  one fixed module or chapter count when the actual counts are within these bounds.
- Judge planning and assessment alignment by controlled knowledge_tags first;
  free-text key_points are descriptive and may use different wording.
- A complete chapter has at least 3 sections. Do not require 3 modules.
- A single course-level assessment has full coverage when the actual
  coverage.full_chapters equals coverage.covered_chapters in input_summary.
- Treat verified canonical references as the grounding authority.
"""


class QualityAuditError(Exception):
    """Raised when quality audit output cannot be trusted."""


def _quality_audit_thinking_kwargs(*, disable_thinking: bool) -> dict[str, str]:
    if disable_thinking:
        return {"thinking_mode": "disabled_if_supported"}
    return {}


class QualityAuditAgent:
    def __init__(
        self,
        *,
        llm_chat: LLMChat | None = None,
        llm_client: Any | None = None,
        use_llm: bool = False,
        disable_thinking: bool = False,
        competition_mode: bool = False,
    ) -> None:
        self.llm_chat = llm_chat or _chat_from_legacy_client(llm_client) or chat
        self.use_llm = use_llm
        self.disable_thinking = disable_thinking
        self.competition_mode = competition_mode

    def audit(
        self,
        payload: QualityAuditRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = QualityAuditRequest.model_validate(payload)
        if self.competition_mode:
            request = _competition_quality_request(request)
        if not self.use_llm:
            return audit_quality_by_rules(
                request,
                competition_mode=self.competition_mode,
            )

        fallback_exc: BaseException | None = None
        try:
            return _run_async_from_sync(self._audit_with_llm(request))
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
        ):
            raise
        except (QualityAuditError, ValidationError) as exc:
            fallback_exc = exc
            logger.warning(
                "Quality audit LLM agent failed; falling back to rules",
                extra={
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_quality_audit_failure_code(exc),
                },
            )
        except Exception as exc:
            if is_fail_closed_provider_observer_error(exc):
                raise
            fallback_exc = exc
            logger.warning(
                "Unexpected quality audit LLM agent failure; falling back to rules",
                extra={
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_quality_audit_failure_code(exc),
                },
            )
        fallback = audit_quality_by_rules(
            request,
            source="fallback",
            fallback_used=True,
            competition_mode=self.competition_mode,
        )
        if fallback_exc is not None:
            # This payload is persisted by the orchestration/finalizer path.  It
            # must contain a fixed reason code only, never provider output or a
            # Pydantic exception rendering.
            safe_code = _safe_quality_audit_failure_code(fallback_exc)
            fallback["fallback_reason"] = safe_code
            fallback["error_message"] = safe_code
        return fallback

    async def _audit_with_llm(self, request: QualityAuditRequest) -> dict[str, Any]:
        settings = get_settings()
        request_json = json.dumps(
            _quality_audit_llm_payload(
                request,
                competition_mode=self.competition_mode,
            ),
            ensure_ascii=False,
        )
        response_text = await self.llm_chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        QUALITY_AUDIT_SYSTEM_PROMPT
                        + (
                            COMPETITION_QUALITY_AUDIT_PROMPT
                            if self.competition_mode
                            else ""
                        )
                    ),
                },
                {
                    "role": "user",
                    "content": f"请审核以下课程生成结果，并只返回 JSON：{request_json}",
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1800),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            **_quality_audit_thinking_kwargs(
                disable_thinking=self.disable_thinking,
            ),
        )
        if response_text is None:
            raise QualityAuditError("quality audit LLM service returned no content")
        try:
            return parse_quality_audit_response(
                response_text,
                finish_reason=llm_finish_reason_for_content(response_text),
            )
        except (QualityAuditError, ValidationError) as exc:
            return await self._repair_quality_audit_response(
                request=request,
                original_response=response_text,
                original_error=exc,
                settings=settings,
            )

    async def _repair_quality_audit_response(
        self,
        *,
        request: QualityAuditRequest,
        original_response: str,
        original_error: BaseException,
        settings: Any,
    ) -> dict[str, Any]:
        # Keep this only for the single in-memory repair request below.  Do not
        # attach it to an exception or send it to logging/fallback persistence.
        original_excerpt = _safe_response_excerpt(original_response)
        logger.warning(
            "Quality audit LLM response failed schema validation",
            extra=_quality_audit_safe_log_context(
                original_error,
                validation_metadata=getattr(original_error, "validation_metadata", None),
            ),
        )
        original_finish_reason = llm_finish_reason_for_content(original_response)
        repair_response = await call_model_repair(
            self.llm_chat,
            messages=[
                {
                    "role": "system",
                    "content": build_json_prompt(
                        "你是质量审核 JSON 修复器。只输出一个轻量质量审核 JSON 对象。"
                    ),
                },
                {
                    "role": "user",
                    "content": _build_quality_audit_repair_prompt(
                        request=request,
                        validation_error=_safe_quality_audit_failure_code(original_error),
                        raw_response_excerpt=original_excerpt,
                        competition_mode=self.competition_mode,
                    ),
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1800),
            temperature=0,
            response_format="json_object",
            raise_on_error=True,
            **_quality_audit_thinking_kwargs(
                disable_thinking=self.disable_thinking,
            ),
        )
        if repair_response is None:
            repair_error = QualityAuditError("quality audit repair returned no content")
            raise repair_error from original_error
        try:
            repaired = parse_quality_audit_response(
                repair_response,
                finish_reason=llm_finish_reason_for_content(repair_response),
            )
        except (QualityAuditError, ValidationError) as repair_exc:
            logger.warning(
                "Quality audit LLM schema repair failed; falling back to rules",
                extra=_quality_audit_safe_log_context(
                    repair_exc,
                    validation_metadata=getattr(repair_exc, "validation_metadata", None),
                ),
            )
            raise repair_exc from original_error
        logger.info(
            "Quality audit LLM schema repair success",
            extra={
                "agent_name": "quality_audit_agent",
                "event": "llm_schema_repair_success",
            },
        )
        if (
            original_finish_reason in {"length", "max_tokens"}
            or getattr(original_error, "partial_output", False)
        ):
            mark_partial_output_recovered()
        return repaired


def parse_quality_audit_response(
    response_text: str,
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    cleaned_text = strip_think_blocks(response_text)
    try:
        result = parse_and_validate_structured_output(
            cleaned_text,
            schema=QualityAuditResponse,
            finish_reason=finish_reason,
            normalizer=lambda parsed: _normalize_audit(
                parsed,
                source="llm",
                fallback_used=False,
            ),
        )
    except QualityAuditError as error:
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        _record_quality_audit_validation_metadata(error, response_text=cleaned_text)
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = QualityAuditError(
            f"quality audit output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        error.partial_output = result.partial_output
        metadata = _quality_audit_validation_metadata_from_failure(
            result.failure,
            fallback_reason=result.fallback_reason or "schema_validation_failed",
            response_text=cleaned_text,
        )
        if metadata:
            setattr(error, "validation_metadata", metadata)
            record_structured_output_metadata(metadata)
        raise error
    return result.value


def _build_quality_audit_repair_prompt(
    *,
    request: QualityAuditRequest,
    validation_error: str,
    raw_response_excerpt: str,
    competition_mode: bool = False,
) -> str:
    request_json = json.dumps(
        _quality_audit_llm_payload(
            request,
            competition_mode=competition_mode,
        ),
        ensure_ascii=False,
    )
    required_fields = ", ".join(REQUIRED_AUDIT_FIELDS)
    return (
        "上一次质量审核输出未通过后端 schema 校验。\n"
        f"校验错误：{validation_error}\n"
        f"必填顶层字段：{required_fields}\n"
        f"原始输出摘要（已截断）：{raw_response_excerpt}\n"
        f"审核输入：{request_json}\n\n"
        "请只返回修正后的 JSON 对象，不输出 Markdown、代码块或解释文字。"
        "保持轻量：最多 1 个 issue、1 条 revision_suggestions 和 2 个 missing_key_points。"
        "如果没有明确高风险问题，audit_status 使用 pass，risk_level 使用 low，"
        "should_regenerate 使用 false，issues 和 revision_suggestions 可为空数组。"
    )


def _quality_audit_llm_payload(
    request: QualityAuditRequest,
    *,
    competition_mode: bool = False,
) -> dict[str, Any]:
    rule_audit = audit_quality_by_rules(
        request,
        competition_mode=competition_mode,
    )
    payload = {
        "input_summary": _quality_audit_llm_context(request),
        "rule_audit_reference": _compact_quality_audit_reference(rule_audit),
    }
    if competition_mode:
        payload["contract_profile"] = "competition_rag_compact_v1"
    return payload


def _quality_audit_llm_context(request: QualityAuditRequest) -> dict[str, Any]:
    planning = request.course_planning_result or {}
    chapters = _list_of_dicts(request.chapter_content_result)
    assessment_result = request.assessment_result or {}
    assessment = _assessment_payload_for_audit_summary(assessment_result)
    goal = request.goal_recognition_result.model_dump(mode="json")
    profile = request.profile_diagnosis_result.model_dump(mode="json")
    return {
        "raw_learning_goal_summary": _short_text(request.raw_learning_goal, 160),
        "goal": {
            "domain": _short_text(goal.get("domain"), 80),
            "topic": _short_text(goal.get("topic"), 80),
            "target_depth": _short_text(goal.get("target_depth"), 80),
            "intent_type": _short_text(goal.get("intent_type"), 80),
            "confidence": goal.get("confidence"),
        },
        "profile": {
            "baseline_level": _short_text(profile.get("baseline_level"), 80),
            "recommended_difficulty": _short_text(
                profile.get("recommended_difficulty"),
                80,
            ),
            "weaknesses": _short_list(profile.get("weaknesses"), 3, 80),
            "confidence": profile.get("confidence"),
        },
        "planning": {
            "course_title": _short_text(planning.get("course_title"), 120),
            "source": _short_text(planning.get("source"), 40),
            "fallback_used": planning.get("fallback_used") is True,
            "module_count": len(planning.get("modules") or []),
            "estimated_total_minutes": planning.get("estimated_total_minutes"),
        },
        "chapter_content": {
            "chapter_count": len(chapters),
            "full_chapters": sum(
                1 for item in chapters if item.get("content_type") != "summary"
            ),
            "summary_chapters": sum(
                1 for item in chapters if item.get("content_type") == "summary"
            ),
            "sample_titles": [
                title
                for item in chapters[:4]
                if (title := _short_text(item.get("chapter_title") or item.get("title"), 80))
            ],
        },
        "assessment": {
            "source": _short_text(assessment.get("source"), 40),
            "fallback_used": assessment.get("fallback_used") is True,
            "quiz_count": len(assessment.get("quiz_questions") or []),
            "short_answer_count": len(assessment.get("short_answer_questions") or []),
            "practice_count": len(assessment.get("practice_tasks") or []),
            "coverage": _compact_mapping(
                assessment_result.get("assessment_coverage")
                or assessment.get("assessment_coverage"),
                keys=("full_chapters", "covered_chapters", "summary_chapters"),
            ),
        },
    }


def _assessment_payload_for_audit_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    nested = value.get("assessment")
    if isinstance(nested, Mapping):
        return dict(nested)
    return dict(value)


def _compact_quality_audit_reference(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "audit_status": _short_text(value.get("audit_status"), 40),
        "risk_level": _short_text(value.get("risk_level"), 40),
        "issue_count": len(value.get("issues") or []),
        "issue_types": [
            issue_type
            for issue in (value.get("issues") or [])
            if isinstance(issue, Mapping)
            and (issue_type := _short_text(issue.get("issue_type"), 64))
        ][:6],
        "missing_key_points_count": len(value.get("missing_key_points") or []),
        "difficulty_match": value.get("difficulty_match"),
        "topic_alignment": value.get("topic_alignment"),
        "should_regenerate": value.get("should_regenerate") is True,
    }


def _list_of_dicts(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        return [dict(value)]
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _compact_mapping(value: Any, *, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {key: value.get(key) for key in keys if key in value}


def _short_list(value: Any, max_items: int, max_length: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        item
        for raw in value
        if (item := _short_text(raw, max_length))
    ][:max_items]


def _short_text(value: Any, max_length: int) -> str:
    text = " ".join(str(value or "").strip().split())
    return PRIVACY_CANARY_PATTERN.sub("[redacted]", text)[:max_length]


def audit_quality_by_rules(
    payload: QualityAuditRequest | dict[str, Any],
    *,
    source: str = "rules",
    fallback_used: bool = False,
    competition_mode: bool = False,
) -> dict[str, Any]:
    request = QualityAuditRequest.model_validate(payload)
    if competition_mode:
        request = _competition_quality_request(request)
    issues: list[QualityAuditIssue] = []
    generated_results = _generated_results(request)
    generated_blob = _text_blob(generated_results)

    if not generated_results:
        issues.append(
            QualityAuditIssue(
                issue_type="insufficient_input",
                severity="medium",
                location="audit_input",
                description="未提供课程规划、章节内容或练习测评结果，无法完成上线前质量审核。",
                suggestion="至少提供一种生成结果；上线前建议同时审核课程规划、章节内容和练习测评。",
                requires_regeneration=False,
            )
        )

    topic_terms = _expected_topic_terms(request)
    alignment_terms = (
        _planning_knowledge_tags(request.course_planning_result)
        if competition_mode
        else topic_terms
    )
    topic_alignment = _topic_alignment_score(alignment_terms, generated_blob)
    if generated_results and topic_alignment < 0.25:
        issues.append(
            QualityAuditIssue(
                issue_type="topic_misalignment",
                severity="high",
                location="generated_results",
                description="生成结果与用户原始目标或目标识别主题匹配度过低，存在跑题风险。",
                suggestion="重新生成与用户目标主题一致的课程规划、章节内容和练习测评。",
                evidence=f"expected_terms={topic_terms[:6]}",
                requires_regeneration=True,
            )
        )
    elif generated_results and topic_alignment < 0.5:
        issues.append(
            QualityAuditIssue(
                issue_type="topic_misalignment",
                severity="medium",
                location="generated_results",
                description="生成结果与用户目标只有部分匹配，建议补强主题关联表达。",
                suggestion="检查课程标题、章节目标和练习题是否明确围绕用户目标展开。",
                evidence=f"expected_terms={topic_terms[:6]}",
                requires_regeneration=False,
            )
        )

    difficulty_match = _difficulty_match_score(
        request,
        generated_results,
        competition_mode=competition_mode,
    )
    if generated_results and difficulty_match < 0.45:
        issues.append(
            QualityAuditIssue(
                issue_type="difficulty_mismatch",
                severity="high",
                location="difficulty",
                description="生成结果难度与画像诊断推荐难度差异较大。",
                suggestion="重新生成难度匹配学习者画像的课程内容和测评题。",
                requires_regeneration=True,
            )
        )
    elif generated_results and difficulty_match < 0.7:
        issues.append(
            QualityAuditIssue(
                issue_type="difficulty_mismatch",
                severity="medium",
                location="difficulty",
                description="生成结果难度与画像诊断结果存在偏差。",
                suggestion="调整章节讲解深度、示例复杂度和测评题难度。",
                requires_regeneration=False,
            )
        )

    missing_key_points = _missing_key_points(request)
    if missing_key_points:
        requires_regeneration = len(missing_key_points) >= 3
        issues.append(
            QualityAuditIssue(
                issue_type="missing_key_point",
                severity="high" if requires_regeneration else "medium",
                location="chapter_content_or_assessment",
                description="部分课程规划关键知识点未在章节内容或练习测评中体现。",
                suggestion="补充遗漏的关键知识点，并让练习题能够追溯到对应章节目标。",
                evidence="、".join(missing_key_points[:6]),
                requires_regeneration=requires_regeneration,
            )
        )

    issues.extend(
        _thin_content_issues(
            request,
            competition_mode=competition_mode,
        )
    )
    issues.extend(_chapter_generation_strategy_issues(request))
    issues.extend(_hallucination_risk_issues(request))
    issues.extend(
        _assessment_alignment_issues(
            request,
            topic_terms,
            competition_mode=competition_mode,
        )
    )
    issues.extend(_assessment_coverage_issues(request))

    return _build_audit_response(
        issues=issues,
        missing_key_points=missing_key_points,
        difficulty_match=difficulty_match,
        topic_alignment=topic_alignment,
        confidence=_rule_confidence(request, generated_results=generated_results),
        source=source,
        fallback_used=fallback_used,
    )


def _competition_quality_request(
    request: QualityAuditRequest,
) -> QualityAuditRequest:
    """Exclude server-owned coverage receipts from the chapter collection.

    The orchestration layer appends one compact coverage receipt for audit
    context.  It is not a generated chapter and must not increase chapter
    counts or trigger thin-content checks in the competition profile.
    """

    chapters = request.chapter_content_result
    if not isinstance(chapters, list):
        return request
    generated_chapters = [
        item
        for item in chapters
        if not (
            isinstance(item, Mapping)
            and item.get("coverage_type") == "course_slide_outline"
        )
    ]
    if len(generated_chapters) == len(chapters):
        return request
    return request.model_copy(
        update={"chapter_content_result": generated_chapters},
    )


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _extract_json_object(text: str) -> Any:
    without_fences = _strip_code_fences(text)
    decoder = json.JSONDecoder()
    for index, char in enumerate(without_fences):
        if char != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(without_fences[index:])
        except json.JSONDecodeError:
            continue
        return parsed
    raise QualityAuditError("quality audit output is not valid JSON")


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _chat_from_legacy_client(llm_client: Any | None) -> LLMChat | None:
    if llm_client is None:
        return None

    async def legacy_chat(
        *,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float | None = None,
        **_: Any,
    ) -> str | None:
        return llm_client.chat_text(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    return legacy_chat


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
        raise QualityAuditError("quality audit async runner returned no result")
    return result


def _normalize_audit(
    parsed: dict[str, Any],
    *,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    parsed = _canonicalize_audit_fields(parsed)
    missing_fields = [field for field in REQUIRED_AUDIT_FIELDS if field not in parsed]
    if missing_fields:
        _raise_quality_audit_validation_error(
            f"quality audit output missing fields: {', '.join(missing_fields)}",
            field_paths=missing_fields,
            error_types=["missing"] * len(missing_fields),
        )
    candidate = dict(parsed)
    candidate["source"] = source
    candidate["fallback_used"] = fallback_used
    validated = QualityAuditResponse.model_validate(candidate).model_dump()
    blank_list_paths = [
        f"{field}.{index}"
        for field in ("revision_suggestions", "missing_key_points")
        for index, item in enumerate(validated[field])
        if not isinstance(item, str) or not item.strip()
    ]
    if blank_list_paths:
        _raise_quality_audit_validation_error(
            "quality audit list content cannot contain blank strings",
            field_paths=blank_list_paths,
            error_types=["blank_string"] * len(blank_list_paths),
        )
    blank_issue_paths = [
        f"issues.{index}.{field}"
        for index, issue in enumerate(validated["issues"])
        for field in ("issue_type", "description", "suggestion")
        if not isinstance(issue.get(field), str) or not issue[field].strip()
    ]
    if blank_issue_paths:
        _raise_quality_audit_validation_error(
            "quality audit issue content cannot be blank",
            field_paths=blank_issue_paths,
            error_types=["blank_string"] * len(blank_issue_paths),
        )
    return validated


def _canonicalize_audit_fields(parsed: dict[str, Any]) -> dict[str, Any]:
    normalized = _unwrap_audit_payload(parsed)

    _copy_first_present_alias(
        normalized,
        "audit_status",
        ("review_status", "auditStatus", "reviewStatus", "status", "result"),
    )
    _copy_first_present_alias(
        normalized,
        "risk_level",
        ("risk", "riskLevel", "risk_level_label", "riskLevelLabel"),
    )
    _copy_first_present_alias(
        normalized,
        "issues",
        ("problems", "findings"),
    )
    _copy_first_present_alias(
        normalized,
        "revision_suggestions",
        (
            "revision_suggestion",
            "revisionSuggestion",
            "revisionSuggestions",
            "suggestion",
            "suggestions",
            "recommendation",
            "recommendations",
        ),
    )
    _copy_first_present_alias(
        normalized,
        "missing_key_points",
        ("missing_key_point", "missingKeyPoint", "missingKeyPoints", "missing_points"),
    )
    _copy_first_present_alias(
        normalized,
        "difficulty_match",
        ("difficultyMatch", "difficulty_score", "difficultyScore"),
    )
    _copy_first_present_alias(
        normalized,
        "topic_alignment",
        ("topicAlignment", "topic_score", "topicScore", "alignment"),
    )
    _copy_first_present_alias(
        normalized,
        "should_regenerate",
        (
            "shouldRegenerate",
            "requires_regeneration",
            "requiresRegeneration",
            "regenerate_required",
            "regenerateRequired",
        ),
    )

    if "audit_status" in normalized:
        normalized["audit_status"] = _normalize_audit_status_value(
            normalized["audit_status"]
        )
    if "risk_level" in normalized:
        normalized["risk_level"] = _normalize_risk_level_value(normalized["risk_level"])
    if "issues" in normalized:
        normalized["issues"] = _normalize_audit_issues(normalized["issues"])
    if "revision_suggestions" in normalized:
        normalized["revision_suggestions"] = _coerce_string_list(
            normalized["revision_suggestions"]
        )
    elif isinstance(normalized.get("issues"), list):
        issue_suggestions = [
            str(issue.get("suggestion") or "").strip()
            for issue in normalized["issues"]
            if isinstance(issue, Mapping) and str(issue.get("suggestion") or "").strip()
        ]
        if issue_suggestions:
            normalized["revision_suggestions"] = issue_suggestions
    if "missing_key_points" in normalized:
        normalized["missing_key_points"] = _coerce_string_list(
            normalized["missing_key_points"]
        )
    for field in ("difficulty_match", "topic_alignment", "confidence"):
        if field in normalized:
            normalized[field] = _normalize_ratio_value(normalized[field])
    if "should_regenerate" in normalized:
        normalized["should_regenerate"] = _normalize_bool_value(
            normalized["should_regenerate"]
        )

    return normalized


def _unwrap_audit_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    if len(parsed) == 1 and isinstance(parsed.get("result"), dict):
        return _unwrap_audit_payload(parsed["result"])
    if _looks_like_audit_payload(parsed):
        return dict(parsed)

    for key in ("data", "output", "audit", "quality_audit", "review", "result"):
        value = parsed.get(key)
        if isinstance(value, dict):
            unwrapped = _unwrap_audit_payload(value)
            if _looks_like_audit_payload(unwrapped):
                merged = dict(parsed)
                merged.update(unwrapped)
                return merged
    return dict(parsed)


def _looks_like_audit_payload(value: dict[str, Any]) -> bool:
    keys = {
        *REQUIRED_AUDIT_FIELDS,
        "review_status",
        "reviewStatus",
        "auditStatus",
        "status",
        "result",
        "risk",
        "riskLevel",
        "problems",
        "findings",
        "revision_suggestion",
        "revisionSuggestion",
        "revisionSuggestions",
        "suggestion",
        "suggestions",
        "recommendation",
        "recommendations",
        "missing_key_point",
        "missingKeyPoint",
        "missingKeyPoints",
        "shouldRegenerate",
    }
    return any(key in value for key in keys)


def _copy_first_present_alias(
    normalized: dict[str, Any],
    canonical: str,
    aliases: tuple[str, ...],
) -> None:
    if canonical in normalized:
        return
    for alias in aliases:
        if alias in normalized:
            normalized[canonical] = normalized[alias]
            return


def _normalize_audit_status_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().lower()
    if normalized in {"pass", "passed", "approved", "ok", "okay", "success"}:
        return "pass"
    if normalized in {"warning", "warn", "needs_review", "needs review"}:
        return "warning"
    if normalized in {"failed", "fail", "rejected", "reject", "error"}:
        return "failed"
    return value


def _normalize_risk_level_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().lower()
    if normalized in {"low", "safe", "minor"}:
        return "low"
    if normalized in {"medium", "moderate", "mid", "warning"}:
        return "medium"
    if normalized in {"high", "severe", "critical"}:
        return "high"
    return value


def _normalize_audit_issues(value: Any) -> Any:
    if isinstance(value, Mapping):
        return [_canonicalize_audit_issue(value)]
    if not isinstance(value, list):
        return value
    return [
        _canonicalize_audit_issue(item) if isinstance(item, Mapping) else item
        for item in value
    ]


def _canonicalize_audit_issue(value: Mapping[str, Any]) -> dict[str, Any]:
    issue = dict(value)
    _copy_first_present_alias(
        issue,
        "issue_type",
        ("type", "issueType", "problem_type", "problemType", "category"),
    )
    _copy_first_present_alias(
        issue,
        "description",
        ("detail", "details", "message", "summary"),
    )
    _copy_first_present_alias(
        issue,
        "suggestion",
        ("recommendation", "fix", "revision_suggestion", "revisionSuggestion"),
    )
    _copy_first_present_alias(
        issue,
        "requires_regeneration",
        (
            "requiresRegeneration",
            "should_regenerate",
            "shouldRegenerate",
            "regenerate_required",
            "regenerateRequired",
        ),
    )
    if "severity" in issue:
        issue["severity"] = _normalize_risk_level_value(issue["severity"])
    if "requires_regeneration" in issue:
        issue["requires_regeneration"] = _normalize_bool_value(
            issue["requires_regeneration"]
        )
    return issue


def _coerce_string_list(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, list):
        return value
    return value


def _normalize_ratio_value(value: Any) -> Any:
    raw = value
    if isinstance(raw, str):
        raw = raw.strip()
        if raw.endswith("%"):
            raw = raw[:-1]
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return value
    if 1.0 < number <= 100.0:
        return number / 100.0
    return number


def _normalize_bool_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "y", "1", "required", "需要", "是"}:
            return True
        if normalized in {"false", "no", "n", "0", "not_required", "不需要", "否"}:
            return False
    return value


def _raise_quality_audit_validation_error(
    message: str,
    *,
    field_paths: list[str],
    error_types: list[str],
) -> None:
    error = QualityAuditError(message)
    setattr(
        error,
        "validation_metadata",
        _quality_audit_validation_metadata(
            fallback_reason="schema_validation_failed",
            field_paths=field_paths,
            error_types=error_types,
        ),
    )
    raise error


def _record_quality_audit_validation_metadata(
    error: BaseException,
    *,
    response_text: str,
) -> None:
    metadata = getattr(error, "validation_metadata", None)
    if not isinstance(metadata, dict):
        metadata = _quality_audit_validation_metadata(
            fallback_reason=getattr(error, "fallback_reason", None)
            or "schema_validation_failed",
            field_paths=[],
            error_types=[error.__class__.__name__],
            response_text=response_text,
        )
    else:
        metadata = {
            **metadata,
            **_quality_audit_response_observation(response_text),
        }
    setattr(error, "validation_metadata", metadata)
    record_structured_output_metadata(metadata)


def _quality_audit_validation_metadata_from_failure(
    failure: Any,
    *,
    fallback_reason: str,
    response_text: str,
) -> dict[str, Any]:
    field_paths: list[str] = []
    error_types: list[str] = []
    issues = getattr(failure, "issues", ()) if failure is not None else ()
    for issue in issues or ():
        path = getattr(issue, "field_path", ())
        field_paths.append(_field_path_to_string(path))
        error_types.append(str(getattr(issue, "error_type", "") or "validation_error"))
    classification = str(getattr(failure, "classification", "") or "schema_validation_error")
    error_count = int(getattr(failure, "error_count", 0) or len(field_paths) or 1)
    if not error_types:
        error_types = [classification]
    metadata = _quality_audit_validation_metadata(
        fallback_reason=fallback_reason,
        field_paths=field_paths,
        error_types=error_types,
        error_count=error_count,
        response_text=response_text,
    )
    metadata["classification"] = classification
    return metadata


def _quality_audit_validation_metadata(
    *,
    fallback_reason: str,
    field_paths: list[str],
    error_types: list[str],
    error_count: int | None = None,
    response_text: str | None = None,
) -> dict[str, Any]:
    bounded_paths = [path for path in field_paths if path][:20]
    bounded_types = [error_type for error_type in error_types if error_type][:20]
    error_type_counts: dict[str, int] = {}
    for error_type in bounded_types:
        error_type_counts[error_type] = error_type_counts.get(error_type, 0) + 1
    metadata = {
        "contract_version": "quality_audit.validation.v1",
        "validation_status": "failed",
        "fallback_reason": _safe_quality_audit_fallback_reason(fallback_reason),
        "error_count": error_count if error_count is not None else len(bounded_types),
        "error_types": error_type_counts,
        "field_paths": bounded_paths,
    }
    if response_text is not None:
        metadata.update(_quality_audit_response_observation(response_text))
    return metadata


def _quality_audit_response_observation(response_text: str) -> dict[str, Any]:
    response_bytes = response_text.encode("utf-8")
    return {
        "assistant_content_bytes": len(response_bytes),
        "assistant_content_sha256": hashlib.sha256(response_bytes).hexdigest(),
    }


def _field_path_to_string(path: Any) -> str:
    if isinstance(path, tuple):
        return ".".join(str(item) for item in path)
    if isinstance(path, list):
        return ".".join(str(item) for item in path)
    return str(path or "")


def _build_audit_response(
    *,
    issues: list[QualityAuditIssue],
    missing_key_points: list[str],
    difficulty_match: float,
    topic_alignment: float,
    confidence: float,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    should_regenerate = any(issue.requires_regeneration for issue in issues)
    risk_level = _risk_level_from_issues(issues)
    if should_regenerate and risk_level == "high":
        audit_status = "failed"
    elif issues:
        audit_status = "warning"
    else:
        audit_status = "pass"

    revision_suggestions = _dedupe([issue.suggestion for issue in issues])[:10]
    result = {
        "audit_status": audit_status,
        "risk_level": risk_level,
        "issues": [issue.model_dump() for issue in issues],
        "revision_suggestions": revision_suggestions,
        "missing_key_points": missing_key_points,
        "difficulty_match": round(difficulty_match, 4),
        "topic_alignment": round(topic_alignment, 4),
        "should_regenerate": should_regenerate,
        "confidence": round(confidence, 4),
        "source": source,
        "fallback_used": fallback_used,
    }
    return QualityAuditResponse.model_validate(result).model_dump()


def _generated_results(request: QualityAuditRequest) -> list[Any]:
    results: list[Any] = []
    if request.course_planning_result:
        results.append(request.course_planning_result)
    if request.chapter_content_result:
        results.append(request.chapter_content_result)
    if request.assessment_result:
        results.append(request.assessment_result)
    return results


def _expected_topic_terms(request: QualityAuditRequest) -> list[str]:
    goal = request.goal_recognition_result
    values = [
        goal.topic,
        goal.domain,
        request.raw_learning_goal,
    ]
    terms: list[str] = []
    for value in values:
        terms.extend(_extract_terms(value))
    return _dedupe(terms)[:12]


def _extract_terms(value: Any) -> list[str]:
    text = _normalize_text(value)
    if not text:
        return []

    candidates: list[str] = []
    candidates.extend(re.findall(r"[A-Za-z][A-Za-z0-9_+#.-]{1,30}", text))
    for part in re.split(r"[\s，。；、,.!?;:/\\|()\[\]{}\"“”《》<>-]+", text):
        term = _clean_term(part)
        if term:
            candidates.append(term)
    return [
        term
        for term in _dedupe(candidates)
        if not _is_generic_term(term)
    ]


def _clean_term(value: str) -> str:
    term = value.strip()
    for prefix in ("我想学习", "想学习", "想要学习", "希望学习", "请帮我", "学习", "了解", "掌握"):
        if term.startswith(prefix):
            term = term[len(prefix) :].strip()
    for suffix in ("课程", "内容", "知识", "技能"):
        if term.endswith(suffix) and len(term) > len(suffix) + 1:
            term = term[: -len(suffix)].strip()
    return term


def _is_generic_term(value: str) -> bool:
    normalized = value.strip().lower()
    return len(normalized) < 2 or normalized in GENERIC_TERMS


def _topic_alignment_score(topic_terms: list[str], generated_blob: str) -> float:
    if not generated_blob:
        return 0.0
    if not topic_terms:
        return 0.6

    normalized_blob = generated_blob.lower()
    matched = 0
    for term in topic_terms:
        if term.lower() in normalized_blob:
            matched += 1
    return round(matched / len(topic_terms), 4)


def _difficulty_match_score(
    request: QualityAuditRequest,
    generated_results: list[Any],
    *,
    competition_mode: bool = False,
) -> float:
    expected_text = (
        request.profile_diagnosis_result.recommended_difficulty
        or request.profile_diagnosis_result.baseline_level
        or request.profile_diagnosis_result.current_level
        or request.goal_recognition_result.target_depth
        or ""
    )
    expected_level = _difficulty_level(expected_text)
    if competition_mode and expected_level is None:
        expected_level = _competition_planning_difficulty_level(
            request.course_planning_result
        )
    actual_values: list[str] = []
    for result in generated_results:
        actual_values.extend(_find_values_by_key(result, {"difficulty", "difficulty_progression"}))
    actual_levels = [
        level for value in actual_values if (level := _difficulty_level(value)) is not None
    ]

    if expected_level is None:
        return 0.65 if actual_levels else 0.55
    if not actual_levels:
        return 0.65

    max_gap = max(abs(expected_level - actual_level) for actual_level in actual_levels)
    if competition_mode and max_gap <= 1:
        # The fixed demo intentionally progresses by one adjacent level while
        # retaining profile anchors; that progression is not a mismatch.
        return 0.82
    return round(max(0.0, min(1.0, 1 - max_gap / 2)), 4)


def _competition_planning_difficulty_level(value: Any) -> float | None:
    if not isinstance(value, Mapping):
        return None
    learner_segment = (_normalize_text(value.get("learner_segment")) or "").lower()
    return {
        "beginner": 1.0,
        "backend_developer": 2.0,
        "knowledge_operator": 2.0,
    }.get(learner_segment)


def _difficulty_level(value: Any) -> float | None:
    text = (_normalize_text(value) or "").lower()
    if not text:
        return None

    levels: list[int] = []
    if any(keyword in text for keyword in ("入门", "基础", "beginner", "easy", "starter", "概念", "foundational", "introductory")):
        levels.append(1)
    if any(keyword in text for keyword in ("中级", "medium", "intermediate", "实操", "demo", "项目")):
        levels.append(2)
    if any(keyword in text for keyword in ("进阶", "高级", "深入", "advanced", "hard", "独立", "生产")):
        levels.append(3)
    if not levels:
        return None
    return sum(levels) / len(levels)


def _missing_key_points(request: QualityAuditRequest) -> list[str]:
    planning_points = _planning_key_points(request.course_planning_result)
    if not planning_points:
        return []

    coverage_targets: list[Any] = []
    if request.chapter_content_result:
        coverage_targets.append(request.chapter_content_result)
    if request.assessment_result:
        coverage_targets.append(request.assessment_result)
    if not coverage_targets:
        return []

    coverage_blob = _text_blob(coverage_targets).lower()
    missing = [
        point
        for point in planning_points
        if point.lower() not in coverage_blob
    ]
    return _dedupe(missing)[:20]


def _planning_key_points(value: Any) -> list[str]:
    if not value:
        return []
    points: list[str] = []
    for raw_value in _find_values_by_key(value, {"key_points", "knowledge_points"}):
        points.extend(_normalize_list(raw_value, max_items=20))
    return _dedupe(points)[:20]


def _planning_knowledge_tags(value: Any) -> list[str]:
    if not value:
        return []
    tags: list[str] = []
    for raw_value in _find_values_by_key(value, {"knowledge_tags"}):
        tags.extend(_normalize_list(raw_value, max_items=20))
    return _dedupe(tags)[:20]


def _thin_content_issues(
    request: QualityAuditRequest,
    *,
    competition_mode: bool = False,
) -> list[QualityAuditIssue]:
    issues: list[QualityAuditIssue] = []

    if request.course_planning_result:
        plan_blob = _text_blob(request.course_planning_result)
        modules = _first_list_by_keys(request.course_planning_result, {"modules", "outline"})
        planning_is_thin = (
            (modules is not None and len(modules) < (2 if competition_mode else 3))
            or (modules is None and len(plan_blob) < 180)
            or (modules is not None and len(modules) >= 3 and len(plan_blob) < 120)
        )
        if planning_is_thin:
            issues.append(
                QualityAuditIssue(
                    issue_type="thin_content",
                    severity="medium",
                    location="course_planning_result",
                    description="课程规划结构或文本信息偏少，可能无法支撑后续章节与测评生成。",
                    suggestion="补充课程模块、章节目标、关键知识点、学习路径和难度递进说明。",
                    requires_regeneration=False,
                )
            )

    if request.chapter_content_result:
        for index, content in enumerate(_chapter_content_items(request.chapter_content_result), start=1):
            content_blob = _text_blob(content)
            sections = _first_list_by_keys(content, {"sections"})
            objectives = _first_list_by_keys(content, {"learning_objectives", "objectives"})
            if len(content_blob) < 120:
                issues.append(
                    QualityAuditIssue(
                        issue_type="thin_content",
                        severity="high",
                        location=f"chapter_content_result[{index}]",
                        description="章节内容过短，存在内容过空风险。",
                        suggestion="重新生成包含学习目标、分节讲解、案例、总结和常见误解的章节内容。",
                        requires_regeneration=True,
                    )
                )
            elif sections is not None and len(sections) < 2:
                issues.append(
                    QualityAuditIssue(
                        issue_type="thin_content",
                        severity="medium",
                        location=f"chapter_content_result[{index}].sections",
                        description="章节分节讲解数量不足，学习内容支撑偏弱。",
                        suggestion="补充至少三个小节讲解，并覆盖本章关键知识点、案例和实操检查。",
                        requires_regeneration=False,
                    )
                )
            if objectives is not None and len(objectives) < 2:
                issues.append(
                    QualityAuditIssue(
                        issue_type="thin_content",
                        severity="medium",
                        location=f"chapter_content_result[{index}].learning_objectives",
                        description="章节学习目标数量不足，难以判断内容是否达成目标。",
                        suggestion="补充 2 到 4 条可检查的学习目标。",
                        requires_regeneration=False,
                    )
                )

    if request.assessment_result:
        quiz_count = len(_first_list_by_keys(request.assessment_result, {"quiz_questions", "items"}) or [])
        short_count = len(_first_list_by_keys(request.assessment_result, {"short_answer_questions"}) or [])
        practice_count = len(_first_list_by_keys(request.assessment_result, {"practice_tasks"}) or [])
        if quiz_count < 3 or short_count < 1 or practice_count < 1:
            issues.append(
                QualityAuditIssue(
                    issue_type="thin_content",
                    severity="medium",
                    location="assessment_result",
                    description="练习测评题量或题型不完整，无法覆盖章节目标。",
                    suggestion="补充至少 3 道选择题、1 道简答题和 1 个实操任务。",
                    requires_regeneration=False,
                )
            )

    return issues


def _chapter_generation_strategy_issues(request: QualityAuditRequest) -> list[QualityAuditIssue]:
    if not request.chapter_content_result:
        return []

    chapter_items = [
        item
        for item in _chapter_content_items(request.chapter_content_result)
        if isinstance(item, dict)
    ]
    if not chapter_items:
        return []

    full_count = sum(1 for item in chapter_items if item.get("content_type") != "summary")
    summary_count = sum(1 for item in chapter_items if item.get("content_type") == "summary")
    raw_goal = _normalize_text(request.raw_learning_goal) or ""
    is_project_goal = any(
        keyword in raw_goal.lower()
        for keyword in (
            "demo",
            "rag",
            "项目",
            "实战",
            "实操",
            "爬虫",
            "知识库问答",
            "测试",
        )
    )
    if summary_count >= 3 and full_count <= 1:
        return [
            QualityAuditIssue(
                issue_type="summary_chapters_too_many",
                severity="high",
                location="chapter_content_result",
                description="摘要章节过多，课程仍接近“1 章完整正文 + 多章摘要”的预览形态。",
                suggestion="将项目闭环关键节点扩展为完整正文，至少补齐 3 到 4 个完整章节。",
                evidence=f"full_chapters={full_count}, summary_chapters={summary_count}",
                requires_regeneration=True,
            )
        ]
    if is_project_goal and full_count < 3:
        return [
            QualityAuditIssue(
                issue_type="project_full_chapters_insufficient",
                severity="high",
                location="chapter_content_result",
                description="项目实操类课程完整章节不足，无法支撑从环境、实现到验收的学习闭环。",
                suggestion="使用 project_fast 策略，至少生成 3 个完整章节并覆盖关键项目节点。",
                evidence=f"full_chapters={full_count}",
                requires_regeneration=True,
            )
        ]
    return []


def _assessment_coverage_issues(request: QualityAuditRequest) -> list[QualityAuditIssue]:
    if not request.assessment_result:
        return []

    coverage = _first_dict_by_keys(request.assessment_result, {"assessment_coverage"})
    if isinstance(coverage, dict):
        full_chapters = _safe_int(coverage.get("full_chapters"), 0)
        covered_chapters = _safe_int(coverage.get("covered_chapters"), 0)
        summary_chapters = _safe_int(coverage.get("summary_chapters"), 0)
        if full_chapters > 0 and covered_chapters < full_chapters:
            return [
                QualityAuditIssue(
                    issue_type="assessment_coverage_incomplete",
                    severity="high",
                    location="assessment_result.assessment_coverage",
                    description="练习测评未覆盖所有完整章节，学习效果检查不完整。",
                    suggestion="为每个 content_type=full 的章节生成选择题、简答题和实操任务。",
                    evidence=(
                        f"full_chapters={full_chapters}, covered_chapters={covered_chapters}, "
                        f"summary_chapters={summary_chapters}"
                    ),
                    requires_regeneration=True,
                )
            ]
        if full_chapters > 0 and covered_chapters >= full_chapters:
            return []

    chapter_items = [
        item
        for item in _chapter_content_items(request.chapter_content_result)
        if isinstance(item, dict)
    ]
    if not chapter_items:
        return []
    full_count = sum(1 for item in chapter_items if item.get("content_type") != "summary")
    assessment_chapters = _first_list_by_keys(request.assessment_result, {"chapter_assessments"})
    covered_count = len(assessment_chapters or [])
    if full_count > 1 and covered_count <= 1:
        return [
            QualityAuditIssue(
                issue_type="practice_only_covers_first_chapter",
                severity="high",
                location="assessment_result",
                description="练习题和实操任务疑似仅覆盖第一章，缺少对其他完整章节的测评。",
                suggestion="按完整章节逐章生成测评，并在 review-report 中记录覆盖范围。",
                evidence=f"full_chapters={full_count}, covered_chapters={covered_count}",
                requires_regeneration=True,
            )
        ]
    return []


def _hallucination_risk_issues(request: QualityAuditRequest) -> list[QualityAuditIssue]:
    generated_blob = _text_blob(_generated_results(request))
    if not generated_blob:
        return []
    if _has_reference_data(_generated_results(request)):
        return []

    matched_terms = [
        term for term in UNSUPPORTED_CLAIM_TERMS if term.lower() in generated_blob.lower()
    ]
    if not matched_terms:
        return []

    return [
        QualityAuditIssue(
            issue_type="hallucination_risk",
            severity="medium",
            location="generated_results",
            description="生成内容包含较强断言或疑似外部事实，但未看到可追溯依据。",
            suggestion="删除或弱化无依据断言，或补充明确来源后再发布。",
            evidence="、".join(matched_terms[:6]),
            requires_regeneration=False,
        )
    ]


def _assessment_alignment_issues(
    request: QualityAuditRequest,
    topic_terms: list[str],
    *,
    competition_mode: bool = False,
) -> list[QualityAuditIssue]:
    if not request.assessment_result:
        return []

    expected_terms = (
        _planning_knowledge_tags(request.course_planning_result)
        if competition_mode
        else _planning_key_points(request.course_planning_result)
    ) or topic_terms
    if not expected_terms:
        return []

    items = _assessment_items(request.assessment_result)
    if not items:
        return []

    weak_items = []
    for item in items:
        item_blob = _text_blob(item).lower()
        if not any(term.lower() in item_blob for term in expected_terms):
            weak_items.append(item)

    weak_ratio = len(weak_items) / len(items)
    if weak_ratio >= 0.5:
        return [
            QualityAuditIssue(
                issue_type="assessment_misalignment",
                severity="high" if weak_ratio >= 0.75 else "medium",
                location="assessment_result",
                description="较多练习题没有体现课程关键知识点或用户目标，存在测评与章节目标不一致风险。",
                suggestion="围绕章节目标和关键知识点重新生成或调整练习测评。",
                evidence=f"weak_items={len(weak_items)}/{len(items)}",
                requires_regeneration=weak_ratio >= 0.75,
            )
        ]
    return []


def _rule_confidence(
    request: QualityAuditRequest,
    *,
    generated_results: list[Any],
) -> float:
    confidence = 0.45
    if request.goal_recognition_result:
        confidence += 0.1
    if request.profile_diagnosis_result:
        confidence += 0.1
    if request.course_planning_result:
        confidence += 0.1
    if request.chapter_content_result:
        confidence += 0.1
    if request.assessment_result:
        confidence += 0.1
    if _expected_topic_terms(request):
        confidence += 0.05
    if not generated_results:
        confidence -= 0.1
    return max(0.0, min(confidence, 0.9))


def _chapter_content_items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [value]


def _assessment_items(value: Any) -> list[Any]:
    items: list[Any] = []
    if isinstance(value, dict) and isinstance(value.get("assessment"), dict):
        items.extend(_assessment_items(value["assessment"]))
    for key in ("quiz_questions", "short_answer_questions", "practice_tasks", "items"):
        raw_items = value.get(key) if isinstance(value, dict) else None
        if isinstance(raw_items, list):
            items.extend(raw_items)
    return items


def _has_reference_data(values: list[Any]) -> bool:
    reference_keys = {"references", "retrieved_chunks", "used_chunk_ids", "chunk_id", "source_url"}
    return any(_find_values_by_key(value, reference_keys) for value in values)


def _find_values_by_key(value: Any, keys: set[str]) -> list[Any]:
    results: list[Any] = []
    if isinstance(value, dict):
        for key, raw_value in value.items():
            if str(key) in keys:
                results.append(raw_value)
            results.extend(_find_values_by_key(raw_value, keys))
    elif isinstance(value, list):
        for item in value:
            results.extend(_find_values_by_key(item, keys))
    return results


def _first_list_by_keys(value: Any, keys: set[str]) -> list[Any] | None:
    for raw_value in _find_values_by_key(value, keys):
        if isinstance(raw_value, list):
            return raw_value
    return None


def _first_dict_by_keys(value: Any, keys: set[str]) -> dict[str, Any] | None:
    for raw_value in _find_values_by_key(value, keys):
        if isinstance(raw_value, dict):
            return raw_value
    return None


def _normalize_issues(value: Any) -> list[QualityAuditIssue]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []

    issues: list[QualityAuditIssue] = []
    for raw_issue in value[:20]:
        if isinstance(raw_issue, str):
            text = _limit_text(raw_issue, 600)
            if not text:
                continue
            issues.append(
                QualityAuditIssue(
                    issue_type="quality_finding",
                    severity="medium",
                    location="quality_audit",
                    description=text,
                    suggestion="根据该问题补充课程内容或测评，并重新审核。",
                    requires_regeneration=False,
                )
            )
            continue
        if not isinstance(raw_issue, dict):
            continue
        issue_type = _limit_text(
            raw_issue.get("issue_type")
            or raw_issue.get("type")
            or raw_issue.get("category")
            or raw_issue.get("problem_type"),
            64,
        )
        severity = _normalize_severity(raw_issue.get("severity"))
        description = _limit_text(
            raw_issue.get("description")
            or raw_issue.get("message")
            or raw_issue.get("problem"),
            600,
        )
        suggestion = _limit_text(
            raw_issue.get("suggestion")
            or raw_issue.get("recommendation")
            or raw_issue.get("fix"),
            600,
        )
        if not issue_type or not description or not suggestion:
            continue
        issues.append(
            QualityAuditIssue(
                issue_type=issue_type,
                severity=severity,
                location=_limit_text(raw_issue.get("location"), 128) or "",
                description=description,
                suggestion=suggestion,
                evidence=_limit_text(raw_issue.get("evidence"), 600),
                requires_regeneration=bool(raw_issue.get("requires_regeneration", False)),
            )
        )
    return issues


def _default_audit_score(risk_level: str, issues: list[QualityAuditIssue]) -> float:
    if risk_level == "high":
        return 0.35
    if risk_level == "medium" or issues:
        return 0.62
    return 0.82


def _normalize_audit_status(value: Any, issues: list[QualityAuditIssue]) -> str:
    status = _normalize_text(value)
    if status in {"pass", "passed"}:
        return "pass"
    if status in {"warning", "warn"}:
        return "warning"
    if status in {"failed", "fail", "rejected", "reject"}:
        return "failed"
    if any(issue.requires_regeneration and issue.severity == "high" for issue in issues):
        return "failed"
    return "warning" if issues else "pass"


def _coerce_audit_status(
    audit_status: str,
    *,
    risk_level: str,
    should_regenerate: bool,
) -> str:
    if risk_level == "high" and should_regenerate:
        return "failed"
    if risk_level in {"medium", "high"} and audit_status == "pass":
        return "warning"
    return audit_status


def _normalize_risk_level(value: Any, issues: list[QualityAuditIssue]) -> str:
    risk_level = _normalize_text(value)
    if risk_level in {"low", "medium", "high"}:
        return risk_level
    return _risk_level_from_issues(issues)


def _risk_level_from_issues(issues: list[QualityAuditIssue]) -> str:
    severities = {issue.severity for issue in issues}
    if "high" in severities:
        return "high"
    if "medium" in severities:
        return "medium"
    return "low"


def _normalize_severity(value: Any) -> str:
    severity = _normalize_text(value)
    if severity in {"low", "medium", "high"}:
        return severity
    return "medium"


def _text_blob(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_text_blob(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_text_blob(item) for item in value)
    if isinstance(value, tuple | set):
        return " ".join(_text_blob(item) for item in value)
    if isinstance(value, int | float):
        return str(value)
    return ""


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


def _limit_text(value: Any, max_length: int) -> str | None:
    text = _normalize_text(value)
    if text is None:
        return None
    return text[:max_length]


def _safe_quality_audit_fallback_reason(value: Any) -> str:
    candidate = str(value or "").strip()
    return (
        candidate
        if candidate in _SAFE_QUALITY_AUDIT_FAILURE_CODES
        else "schema_validation_failed"
    )


def _safe_quality_audit_failure_code(error: BaseException) -> str:
    return _safe_quality_audit_fallback_reason(fallback_reason_from_exception(error))


def _quality_audit_safe_log_context(
    error: BaseException,
    *,
    validation_metadata: Any,
) -> dict[str, Any]:
    """Build observability fields without provider bodies or exception text."""

    metadata = validation_metadata if isinstance(validation_metadata, Mapping) else {}
    content_hash = str(metadata.get("assistant_content_sha256") or "").lower()
    content_bytes = metadata.get("assistant_content_bytes")
    error_count = metadata.get("error_count")
    return {
        "agent_name": "quality_audit_agent",
        "fallback_reason": _safe_quality_audit_failure_code(error),
        "error_type": error.__class__.__name__,
        "validation_contract": (
            "quality_audit.validation.v1"
            if metadata.get("contract_version") == "quality_audit.validation.v1"
            else ""
        ),
        "validation_status": (
            metadata.get("validation_status")
            if metadata.get("validation_status") in {"failed", "passed"}
            else "failed"
        ),
        "validation_error_count": (
            max(0, int(error_count))
            if isinstance(error_count, int | float)
            else 0
        ),
        "assistant_content_bytes": (
            max(0, int(content_bytes))
            if isinstance(content_bytes, int | float)
            else 0
        ),
        "assistant_content_sha256": (
            content_hash if re.fullmatch(r"[0-9a-f]{64}", content_hash) else ""
        ),
    }


def _safe_response_excerpt(value: Any, *, max_length: int = 1000) -> str:
    if value is None:
        return ""
    text = strip_think_blocks(str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_length]


def _normalize_list(value: Any, *, max_items: int) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = [str(item) for item in value if item is not None]
    elif isinstance(value, tuple | set):
        values = [str(item) for item in value if item is not None]
    else:
        values = [str(value)]
    return _dedupe(
        [
            normalized
            for item in values
            if (normalized := _normalize_text(item)) is not None
        ]
    )[:max_items]


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        key = normalized.lower()
        if not normalized or key in seen:
            continue
        result.append(normalized)
        seen.add(key)
    return result


def _clamp_float(value: Any, *, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    return round(max(0.0, min(parsed, 1.0)), 4)


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
