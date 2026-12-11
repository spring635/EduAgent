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
from app.schemas.decision import (
    AgentDecisionScore,
    DecisionArbitration,
    DecisionDispute,
    DecisionRequest,
    DecisionResponse,
    DecisionVote,
)
from app.services.llm_service import (
    build_json_prompt,
    call_model_repair,
    chat,
    fallback_reason_from_exception,
    get_last_model_repair_status,
    is_fail_closed_provider_observer_error,
    llm_finish_reason_for_content,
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

DECISION_SYSTEM_PROMPT = build_json_prompt(
    """你是智学工坊的决策 Agent。
你只负责根据前序 Agent 的画像、知识检索、规划、生成、测评和审核结果输出协同决策记录。
不要改写课程内容，不要生成推荐系统，不要新增数据库设计。
必须输出 JSON，显式包含 scores、disputes、votes、arbitration、collaboration_summary、source、fallback_used。
scores 和 votes 必须各至少包含一项；disputes 没有争议时也必须显式输出空数组。后端不会补写评分、投票或争议记录。
scores 数组的每个元素必须包含全部字段：agent_key、agent_name、dimensions（对象，至少一个维度）、overall_score（0~1 数字）、rationale（理由）。缺少任何一个字段都会导致整条记录被拒绝。
votes 数组的每个元素必须包含全部字段：agent_key、agent_name、vote、vote_label、reason、confidence（0~1 数字）。缺少任何一个字段都会导致整条记录被拒绝。
arbitration 必须包含 final_action、action_label、reason、rule_basis（数组）、evidence（数组）、quality_status、can_start_learning。
仲裁结论必须说明依据；审核不通过时要指出主要问题属于知识、难度、测评还是个性化。
输出保持简短：每个 rationale、reason、decision、evidence 项不超过 80 个中文字符，disputes 最多 2 项，
scores 最多 4 项，votes 最多 4 项。不要复述课程正文、测评正文、grounding 或用户原始长文本。"""
)

VOTE_LABELS = {
    "approve": "通过",
    "warning": "带风险通过",
    "revise": "修正后再学",
    "remediate": "先补救",
    "advance": "进入进阶",
    "hold_preview": "仅确认方向",
}
DISPUTE_EVIDENCE_ALIASES = (
    "supporting_evidence",
    "supportingEvidence",
    "evidence_basis",
    "evidenceBasis",
    "references",
    "signals",
)
DISPUTE_EVIDENCE_PLACEHOLDERS = frozenset(
    {
        "-",
        "n/a",
        "na",
        "none",
        "not available",
        "not provided",
        "unknown",
        "无",
        "无可用证据",
        "无证据",
        "暂无",
        "暂无证据",
        "待提供",
        "待补充",
    }
)

PRIVACY_CANARY_PATTERN = re.compile(
    r"(FULL_LIVE_[A-Z_]*PRIVACY_CANARY_[0-9a-f]+|FullLive-[^\s\"']+-Only!)",
    re.IGNORECASE,
)
DECISION_SHAPE_OBSERVATION_UTF8_CAP = 8192


class DecisionAgentError(Exception):
    """Raised when decision agent output cannot be trusted."""


class DecisionMissingRequiredMaterialsError(DecisionAgentError):
    """A dispute claims an arbitration outcome without the required evidence."""


class DecisionAgent:
    def __init__(
        self,
        *,
        llm_chat: LLMChat | None = None,
        use_llm: bool = False,
    ) -> None:
        self.llm_chat = llm_chat or chat
        self.use_llm = use_llm

    def decide(self, payload: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        request = DecisionRequest.model_validate(payload)
        if not self.use_llm:
            return arbitrate_generation_decision(request)

        fallback_exc: BaseException | None = None
        try:
            llm_result = _run_async_from_sync(self._decide_with_llm(request))
            return _inject_decision_truth(llm_result, request, source="llm")
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
        ):
            raise
        except DecisionMissingRequiredMaterialsError as exc:
            # A formal course must not silently replace an incomplete LLM
            # arbitration with a rule conclusion.  The caller turns this into a
            # failed stage and the final transaction remains uncommitted.
            if _decision_requires_formal_materials(request):
                raise
            fallback_exc = exc
            logger.warning(
                "Decision agent dispute materials are incomplete; retaining unresolved fallback",
                extra={"error_type": exc.__class__.__name__},
            )
        except (DecisionAgentError, ValidationError) as exc:
            if _decision_requires_formal_materials(request):
                # Formal output cannot publish a rule-made decision after an
                # LLM decision contract failure.  _decide_with_llm has already
                # used its one permitted repair attempt for parse failures.
                raise
            fallback_exc = exc
            logger.warning(
                "Decision agent LLM output failed; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )
        except Exception as exc:
            if is_fail_closed_provider_observer_error(exc):
                raise
            if _decision_requires_formal_materials(request):
                raise
            fallback_exc = exc
            logger.warning(
                "Unexpected decision agent failure; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )

        contract_failure = isinstance(
            fallback_exc,
            DecisionAgentError | ValidationError,
        )
        fallback = (
            _unresolved_decision_rule_fallback(request, fallback_exc)
            if contract_failure
            else arbitrate_generation_decision(request)
        )
        fallback["source"] = (
            "rule_fallback"
            if contract_failure
            else "fallback"
        )
        fallback["fallback_used"] = True
        _inject_decision_truth(fallback, request, source=fallback["source"])
        if fallback_exc is not None:
            fallback["fallback_reason"] = fallback_reason_from_exception(fallback_exc)
            fallback["error_message"] = _safe_decision_failure_code(fallback_exc)
        return DecisionResponse.model_validate(fallback).model_dump()

    async def _decide_with_llm(self, request: DecisionRequest) -> dict[str, Any]:
        settings = get_settings()
        rule_reference = arbitrate_generation_decision(request)
        llm_context = _decision_llm_context(request)
        compact_rule_reference = _compact_decision_reference(rule_reference)
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": DECISION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请根据以下上下文输出协同决策 JSON："
                        + json.dumps(
                            {
                                "input_summary": llm_context,
                                "rule_reference": compact_rule_reference,
                            },
                            ensure_ascii=False,
                        )
                    ),
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1800),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
        )
        if response_text is None:
            error = DecisionAgentError("decision agent LLM service returned no content")
            error.fallback_reason = "llm_empty_response"
            error.validation_metadata = _decision_validation_metadata(
                fallback_reason="llm_empty_response",
                field_paths=["$"],
                error_types=["empty_assistant_content"],
            )
            return await self._repair_decision_response(
                request=request,
                original_error=error,
                settings=settings,
            )
        try:
            return parse_decision_response(
                response_text,
                finish_reason=llm_finish_reason_for_content(response_text),
            )
        except DecisionAgentError as error:
            return await self._repair_decision_response(
                request=request,
                original_error=error,
                settings=settings,
            )

    async def _repair_decision_response(
        self,
        *,
        request: DecisionRequest,
        original_error: DecisionAgentError,
        settings: Any,
    ) -> dict[str, Any]:
        primary_metadata = getattr(original_error, "validation_metadata", None)
        if not isinstance(primary_metadata, dict):
            primary_metadata = _decision_validation_metadata(
                fallback_reason="schema_validation_failed",
                field_paths=_decision_missing_fields_from_error(original_error),
                error_types=[
                    "decision_missing_required_materials"
                    if isinstance(original_error, DecisionMissingRequiredMaterialsError)
                    else "schema_validation_failed"
                ],
            )
        primary_metadata = _decision_update_repair_metadata(
            primary_metadata,
            repair_requested=True,
            repair_eligible=True,
            repair_decision_reason="requested",
        )
        setattr(original_error, "validation_metadata", primary_metadata)
        record_structured_output_metadata(primary_metadata)

        try:
            repair_response = await call_model_repair(
                self.llm_chat,
                messages=[
                    {"role": "system", "content": DECISION_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": _decision_repair_prompt(
                            request,
                            missing_fields=_decision_missing_fields_from_error(
                                original_error
                            ),
                        ),
                    },
                ],
                max_tokens=min(settings.llm_max_tokens, 1800),
                temperature=0,
                response_format="json_object",
                raise_on_error=True,
            )
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
        ):
            raise
        except Exception as repair_exc:
            if is_fail_closed_provider_observer_error(repair_exc):
                raise
            repair_status = get_last_model_repair_status()
            error = _decision_repair_failure_error(original_error)
            metadata = _decision_update_repair_metadata(
                primary_metadata,
                repair_requested=bool(repair_status.get("repair_requested")),
                repair_eligible=True,
                repair_budget_authorized=bool(
                    repair_status.get("repair_budget_authorized")
                ),
                repair_dispatch_attempted=bool(
                    repair_status.get("repair_dispatch_attempted")
                ),
                repair_dispatch_observed=bool(
                    repair_status.get("repair_dispatch_observed")
                ),
                repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                repair_response_received=False,
                repair_response_valid=False,
                repair_decision_reason=str(
                    repair_status.get("repair_decision_reason")
                    or "repair_dispatch_failed"
                ),
            )
            setattr(error, "validation_metadata", metadata)
            record_structured_output_metadata(metadata)
            raise error from original_error
        repair_status = get_last_model_repair_status()
        if repair_response is None:
            error = _decision_repair_failure_error(original_error)
            metadata = _decision_update_repair_metadata(
                primary_metadata,
                repair_requested=bool(repair_status.get("repair_requested")),
                repair_eligible=True,
                repair_budget_authorized=bool(
                    repair_status.get("repair_budget_authorized")
                ),
                repair_dispatch_attempted=bool(
                    repair_status.get("repair_dispatch_attempted")
                ),
                repair_dispatch_observed=bool(
                    repair_status.get("repair_dispatch_observed")
                ),
                repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                repair_response_received=False,
                repair_response_valid=False,
                repair_decision_reason=str(
                    repair_status.get("repair_decision_reason") or "repair_dispatch_failed"
                ),
            )
            setattr(error, "validation_metadata", metadata)
            record_structured_output_metadata(metadata)
            raise error from original_error
        try:
            repaired = parse_decision_response(
                repair_response,
                finish_reason=llm_finish_reason_for_content(repair_response),
            )
        except DecisionAgentError as repair_error:
            error = _decision_repair_failure_error(
                original_error,
                repair_error=repair_error,
            )
            metadata = _decision_update_repair_metadata(
                primary_metadata,
                repair_requested=bool(repair_status.get("repair_requested")),
                repair_eligible=True,
                repair_budget_authorized=bool(
                    repair_status.get("repair_budget_authorized")
                ),
                repair_dispatch_attempted=bool(
                    repair_status.get("repair_dispatch_attempted")
                ),
                repair_dispatch_observed=bool(
                    repair_status.get("repair_dispatch_observed")
                ),
                repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                repair_response_received=True,
                repair_response_valid=False,
                repair_decision_reason="repair_response_invalid",
            )
            setattr(error, "validation_metadata", metadata)
            record_structured_output_metadata(metadata)
            raise error from original_error
        metadata = _decision_update_repair_metadata(
            primary_metadata,
            repair_requested=bool(repair_status.get("repair_requested")),
            repair_eligible=False,
            repair_budget_authorized=bool(repair_status.get("repair_budget_authorized")),
            repair_dispatch_attempted=bool(repair_status.get("repair_dispatch_attempted")),
            repair_dispatch_observed=bool(repair_status.get("repair_dispatch_observed")),
            repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
            repair_response_received=True,
            repair_response_valid=True,
            repair_applied=True,
            repair_decision_reason="repair_applied",
        )
        record_structured_output_metadata(metadata)
        return repaired


def _decision_llm_context(request: DecisionRequest) -> dict[str, Any]:
    planning = request.course_planning_result
    generation = request.course_generation_result
    assessment = request.assessment_result
    audit = request.audit_result
    quality_correction = request.quality_correction
    retrieval = request.knowledge_retrieval_result
    diagnosis = request.profile_diagnosis_result
    goal = request.goal_recognition_result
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
            "baseline_level": _short_text(diagnosis.get("baseline_level"), 80),
            "recommended_difficulty": _short_text(
                diagnosis.get("recommended_difficulty"),
                80,
            ),
            "weaknesses": _short_list(diagnosis.get("weaknesses"), 3, 80),
            "confidence": diagnosis.get("confidence"),
        },
        "retrieval": {
            "retrieved_chunks": len(retrieval.get("retrieved_chunks") or []),
            "supported_required_points": len(
                retrieval.get("supported_required_points") or []
            ),
            "missing_required_points": len(
                retrieval.get("missing_required_points") or []
            ),
        },
        "planning": {
            "source": _short_text(planning.get("source"), 40),
            "fallback_used": planning.get("fallback_used") is True,
            "module_count": len(planning.get("modules") or []),
            "estimated_total_minutes": planning.get("estimated_total_minutes"),
        },
        "course_generation": {
            "source": _short_text(generation.get("source"), 40),
            "fallback_used": generation.get("fallback_used") is True,
            "generation_mode": _short_text(generation.get("generation_mode"), 40),
            "course_variant": _short_text(generation.get("course_variant"), 40),
            "content_generation_stats": _compact_mapping(
                generation.get("content_generation_stats"),
                keys=(
                    "full_chapters",
                    "summary_chapters",
                    "fallback_content",
                    "knowledge_reference_count",
                ),
            ),
            "chapter_count": len(generation.get("chapter_contents") or []),
        },
        "assessment": {
            "source": _assessment_source_summary(assessment),
            "fallback_used": _assessment_fallback_used(assessment),
            "coverage": _compact_mapping(
                assessment.get("assessment_coverage"),
                keys=("full_chapters", "covered_chapters", "summary_chapters"),
            ),
            "generation_stats": _compact_mapping(
                assessment.get("assessment_generation_stats"),
                keys=(
                    "assessment_resource_calls",
                    "llm_success_chapters",
                    "fallback_chapters",
                    "timeout_chapters",
                ),
            ),
        },
        "audit": {
            "audit_status": _short_text(audit.get("audit_status"), 40),
            "risk_level": _short_text(audit.get("risk_level"), 40),
            "should_regenerate": audit.get("should_regenerate") is True,
            "difficulty_match": audit.get("difficulty_match"),
            "topic_alignment": audit.get("topic_alignment"),
            "issues": [
                {
                    "issue_type": _short_text(issue.get("issue_type"), 64),
                    "severity": _short_text(issue.get("severity"), 32),
                    "location": _short_text(issue.get("location"), 80),
                    "requires_regeneration": issue.get("requires_regeneration")
                    is True,
                }
                for issue in (audit.get("issues") or [])
                if isinstance(issue, dict)
            ][:4],
        },
        "review": {
            "review_status": _short_text(request.review_status, 40),
            "risk_level": _short_text(request.risk_level, 40),
            "quality_status": _short_text(request.quality_status, 40),
            "quality_message": _short_text(request.quality_message, 160),
            "can_start_learning": request.can_start_learning,
        },
        "quality_correction": {
            "triggered": quality_correction.get("triggered") is True,
            "status": _short_text(quality_correction.get("status"), 40),
            "fallback_used": quality_correction.get("fallback_used") is True,
            "fallback_reason": _short_text(
                quality_correction.get("fallback_reason"),
                80,
            ),
            "summary": _short_text(quality_correction.get("summary"), 160),
        },
    }


def _assessment_source_summary(assessment: Mapping[str, Any]) -> str:
    nested = assessment.get("assessment")
    if isinstance(nested, Mapping):
        return _short_text(nested.get("source"), 40)
    return _short_text(assessment.get("source"), 40)


def _assessment_fallback_used(assessment: Mapping[str, Any]) -> bool:
    nested = assessment.get("assessment")
    return assessment.get("fallback_used") is True or (
        isinstance(nested, Mapping) and nested.get("fallback_used") is True
    )


def _compact_decision_reference(value: Mapping[str, Any]) -> dict[str, Any]:
    arbitration = (
        value.get("arbitration") if isinstance(value.get("arbitration"), Mapping) else {}
    )
    return {
        "scores": [
            {
                "agent_key": _short_text(item.get("agent_key"), 64),
                "overall_score": item.get("overall_score"),
            }
            for item in (value.get("scores") or [])
            if isinstance(item, Mapping)
        ][:4],
        "dispute_count": len(value.get("disputes") or []),
        "votes": [
            {
                "agent_key": _short_text(item.get("agent_key"), 64),
                "vote": _short_text(item.get("vote"), 32),
            }
            for item in (value.get("votes") or [])
            if isinstance(item, Mapping)
        ][:4],
        "arbitration": {
            "final_action": _short_text(arbitration.get("final_action"), 80),
            "quality_status": _short_text(arbitration.get("quality_status"), 64),
            "can_start_learning": arbitration.get("can_start_learning") is True,
        },
    }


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


def _empty_decision_shape_observation() -> dict[str, Any]:
    return {
        "observation_version": "decision.shape.v1",
        "metadata_utf8_cap": DECISION_SHAPE_OBSERVATION_UTF8_CAP,
        "metadata_utf8_bytes": 0,
        "metadata_truncated": False,
        "disputes_present": False,
        "disputes_type": "missing",
        "disputes_count": 0,
        "disputes_truncated": False,
        "disputes": [],
    }


def _decision_shape_observation(
    parsed: Mapping[str, Any],
    *,
    normalized: Mapping[str, Any],
) -> dict[str, Any]:
    source_payload = _unwrap_decision_payload(dict(parsed))
    source_disputes = source_payload.get("disputes")
    if source_disputes is None:
        for alias in ("dispute", "conflicts", "conflict_points", "dispute_points"):
            if alias in source_payload:
                source_disputes = source_payload[alias]
                break
    normalized_disputes = normalized.get("disputes")
    source_items = source_disputes if isinstance(source_disputes, list) else []
    normalized_items = (
        normalized_disputes if isinstance(normalized_disputes, list) else []
    )
    observation: dict[str, Any] = {
        "observation_version": "decision.shape.v1",
        "metadata_utf8_cap": DECISION_SHAPE_OBSERVATION_UTF8_CAP,
        "metadata_utf8_bytes": 0,
        "metadata_truncated": False,
        "disputes_present": "disputes" in source_payload
        or any(
            alias in source_payload
            for alias in ("dispute", "conflicts", "conflict_points", "dispute_points")
        ),
        "disputes_type": _safe_json_type(source_disputes),
        "disputes_count": len(source_items),
        "disputes_truncated": max(len(source_items), len(normalized_items)) > 10,
        "disputes": [],
    }
    for index in range(min(max(len(source_items), len(normalized_items)), 10)):
        record = _decision_dispute_shape_record(
            raw_item=source_items[index] if index < len(source_items) else None,
            normalized_item=(
                normalized_items[index] if index < len(normalized_items) else None
            ),
            index=index,
        )
        candidate = {**observation, "disputes": [*observation["disputes"], record]}
        candidate_bytes = len(
            json.dumps(candidate, ensure_ascii=False, sort_keys=True).encode("utf-8")
        )
        if candidate_bytes > DECISION_SHAPE_OBSERVATION_UTF8_CAP:
            observation["metadata_truncated"] = True
            observation["disputes_truncated"] = True
            break
        observation["disputes"].append(record)
    observation["metadata_utf8_bytes"] = len(
        json.dumps(observation, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    return observation


def _decision_dispute_shape_record(
    *,
    raw_item: Any,
    normalized_item: Any,
    index: int,
) -> dict[str, Any]:
    raw = raw_item if isinstance(raw_item, Mapping) else {}
    normalized = normalized_item if isinstance(normalized_item, Mapping) else {}
    decision_present = "decision" in raw
    raw_decision = raw.get("decision")
    source_field = "decision"
    if not _decision_value_present(raw_decision):
        for alias in ("resolution", "final_decision"):
            if _decision_value_present(raw.get(alias)):
                source_field = alias
                break
    normalized_decision = normalized.get("decision")
    transformations: list[str] = []
    if source_field != "decision":
        transformations.append(f"copy_alias:{source_field}")
    elif (
        not _decision_value_present(raw_decision)
        and _decision_value_present(normalized_decision)
    ):
        transformations.append("default_decision_from_context")
    return {
        "index": index,
        "object_present": isinstance(raw_item, Mapping),
        "raw_object_type": _safe_json_type(raw_item),
        "field_names": _safe_field_names(raw),
        "field_names_truncated": len(raw) > 20,
        "topic_present": "topic" in raw,
        "topic_type": _safe_field_json_type(raw, "topic"),
        "topic_trimmed_length": _safe_string_length(raw.get("topic")),
        "severity_present": "severity" in raw,
        "severity_type": _safe_field_json_type(raw, "severity"),
        "decision_present": decision_present,
        "decision_raw_type": (
            _safe_json_type(raw_decision) if decision_present else "missing"
        ),
        "decision_raw_length": len(raw_decision) if isinstance(raw_decision, str) else 0,
        "decision_trimmed_length": _safe_string_length(raw_decision),
        "decision_is_blank": isinstance(raw_decision, str)
        and bool(raw_decision)
        and not raw_decision.strip(),
        "decision_is_null": decision_present and raw_decision is None,
        "evidence_present": "evidence" in raw,
        "evidence_type": _safe_field_json_type(raw, "evidence"),
        "evidence_count": _safe_container_count(raw.get("evidence")),
        "participants_present": "participants" in raw,
        "participants_type": _safe_field_json_type(raw, "participants"),
        "participants_count": _safe_container_count(raw.get("participants")),
        "opinions_present": "opinions" in raw,
        "opinions_type": _safe_field_json_type(raw, "opinions"),
        "opinions_count": _safe_container_count(raw.get("opinions")),
        "decision_before_type": (
            _safe_json_type(raw_decision) if decision_present else "missing"
        ),
        "decision_before_length": _safe_string_length(raw_decision),
        "decision_after_type": _safe_json_type(normalized_decision),
        "decision_after_length": _safe_string_length(normalized_decision),
        "decision_source_field": source_field,
        "normalizer_source_field": source_field,
        "normalizer_created_field": not decision_present
        and _decision_value_present(normalized_decision),
        "normalizer_replaced_field": decision_present
        and (
            _safe_json_type(raw_decision) != _safe_json_type(normalized_decision)
            or _safe_string_length(raw_decision)
            != _safe_string_length(normalized_decision)
        ),
        "normalizer_applied": bool(transformations),
        "normalizer_transformations": transformations,
    }


def _safe_json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list | tuple | set):
        return "list"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "unknown"


def _safe_string_length(value: Any) -> int:
    return len(value.strip()) if isinstance(value, str) else 0


def _safe_field_json_type(value: Mapping[str, Any], field: str) -> str:
    return _safe_json_type(value.get(field)) if field in value else "missing"


def _safe_container_count(value: Any) -> int:
    if isinstance(value, Mapping | list | tuple | set):
        return len(value)
    return 0


def _safe_field_names(value: Mapping[str, Any]) -> list[str]:
    return sorted(str(key) for key in value)[:20]


def parse_decision_response(
    response_text: str,
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    observation = _empty_decision_shape_observation()

    def normalize(parsed: Any) -> dict[str, Any]:
        nonlocal observation
        if not isinstance(parsed, dict):
            _raise_decision_validation_error(
                "decision agent output is not a JSON object",
                field_paths=["$"],
                error_types=["type_error"],
            )
        normalized = _canonicalize_decision_payload(parsed)
        observation = _decision_shape_observation(parsed, normalized=normalized)
        missing_fields = [
            field
            for field in ("scores", "disputes", "votes")
            if field not in normalized
        ]
        if missing_fields:
            _raise_decision_validation_error(
                "decision agent output missing fields: " + ", ".join(missing_fields),
                field_paths=missing_fields,
                error_types=["missing"] * len(missing_fields),
            )
        if not isinstance(normalized["scores"], list) or not normalized["scores"]:
            _raise_decision_validation_error(
                "decision scores must contain at least one item",
                field_paths=["scores"],
                error_types=["list_empty"],
            )
        if not isinstance(normalized["disputes"], list):
            _raise_decision_validation_error(
                "decision disputes must be a list",
                field_paths=["disputes"],
                error_types=["list_type"],
            )
        if not isinstance(normalized["votes"], list) or not normalized["votes"]:
            _raise_decision_validation_error(
                "decision votes must contain at least one item",
                field_paths=["votes"],
                error_types=["list_empty"],
            )
        _validate_decision_semantics(normalized)
        return {
            **normalized,
            **_decision_collaboration_state(normalized),
            "source": "llm",
            "fallback_used": False,
        }

    try:
        result = parse_and_validate_structured_output(
            response_text,
            schema=DecisionResponse,
            finish_reason=finish_reason,
            normalizer=normalize,
        )
    except DecisionAgentError as error:
        error.fallback_reason = (
            "decision_missing_required_materials"
            if isinstance(error, DecisionMissingRequiredMaterialsError)
            else "schema_validation_failed"
        )
        error.partial_output = True
        _record_decision_validation_metadata(
            error,
            response_text=response_text,
            observation=observation,
        )
        record_structured_output_failure(
            fallback_reason=error.fallback_reason,
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = DecisionAgentError(
            f"decision output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        metadata = _decision_validation_metadata_from_failure(
            result.failure,
            fallback_reason=result.fallback_reason or "schema_validation_failed",
            response_text=response_text,
            observation=observation,
        )
        if metadata:
            setattr(error, "validation_metadata", metadata)
            record_structured_output_metadata(metadata)
        raise error
    record_structured_output_metadata(
        _decision_validation_metadata(
            fallback_reason="",
            field_paths=[],
            error_types=[],
            validation_status="passed",
            observation=observation,
        )
    )
    return result.value


def _canonicalize_decision_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    normalized = _unwrap_decision_payload(parsed)
    _copy_first_present_alias(
        normalized,
        "scores",
        ("agent_scores", "agentScores", "scorecards", "score_cards"),
    )
    _copy_first_present_alias(
        normalized,
        "votes",
        ("agent_votes", "agentVotes", "vote_results", "voteResults"),
    )
    _copy_decision_disputes_alias(normalized)
    _copy_first_present_alias(
        normalized,
        "collaboration_summary",
        ("collaborationSummary", "decision_summary", "summary"),
    )
    if "scores" in normalized:
        normalized["scores"] = _normalize_decision_scores(normalized["scores"])
    if "votes" in normalized:
        normalized["votes"] = _normalize_decision_votes(normalized["votes"])
    if "disputes" in normalized:
        normalized["disputes"] = _normalize_decision_disputes(normalized["disputes"])
    if isinstance(normalized.get("arbitration"), Mapping):
        normalized["arbitration"] = _normalize_decision_arbitration(
            normalized["arbitration"]
        )
    return normalized


def _unwrap_decision_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    if _looks_like_decision_payload(parsed):
        return dict(parsed)
    for key in ("decision", "result", "output", "data", "arbitration_result"):
        value = parsed.get(key)
        if isinstance(value, dict):
            unwrapped = _unwrap_decision_payload(value)
            if _looks_like_decision_payload(unwrapped):
                merged = dict(parsed)
                merged.update(unwrapped)
                return merged
    return dict(parsed)


def _looks_like_decision_payload(value: dict[str, Any]) -> bool:
    keys = {
        "scores",
        "agent_scores",
        "agentScores",
        "votes",
        "agent_votes",
        "agentVotes",
        "disputes",
        "conflicts",
        "arbitration",
        "collaboration_summary",
        "collaborationSummary",
        "decision_summary",
    }
    return any(key in value for key in keys)


def _normalize_decision_scores(value: Any) -> Any:
    if isinstance(value, Mapping):
        return [_normalize_decision_score(value)]
    if not isinstance(value, list):
        return value
    return [
        _normalize_decision_score(item) if isinstance(item, Mapping) else item
        for item in value
    ]


def _normalize_decision_score(value: Mapping[str, Any]) -> dict[str, Any]:
    score = dict(value)
    _copy_first_present_alias(score, "agent_key", ("agentKey", "agent", "key"))
    _copy_first_present_alias(score, "agent_name", ("agentName", "name"))
    # 审查修复（阶段 3 遗留）：Provider 常省略 agent_name（仅有 agent_key）。
    # agent_key 是合同身份字段，agent_name 为可显示名——缺失时用 agent_key
    # 回填，避免整个决策因显示名缺失而 fail（fail-closed 语义不变：身份、
    # 分数、理由仍然全部强校验）。
    if not (str(score.get("agent_name") or "").strip()) and str(
        score.get("agent_key") or ""
    ).strip():
        score["agent_name"] = str(score["agent_key"]).strip()
    _copy_first_present_alias(
        score,
        "dimensions",
        ("dimension_scores", "dimensionScores", "scores_by_dimension"),
    )
    _copy_first_present_alias(score, "overall_score", ("overallScore", "score"))
    _copy_first_present_alias(score, "rationale", ("reason", "justification"))
    if isinstance(score.get("dimensions"), Mapping):
        score["dimensions"] = {
            str(key): _normalize_decision_ratio(raw)
            for key, raw in score["dimensions"].items()
        }
    elif isinstance(score.get("dimensions"), list):
        dimensions: dict[str, Any] = {}
        for item in score["dimensions"]:
            if not isinstance(item, Mapping):
                continue
            key = item.get("dimension") or item.get("name") or item.get("key")
            raw = item.get("score", item.get("value"))
            if key is None or raw is None:
                continue
            dimensions[str(key)] = _normalize_decision_ratio(raw)
        score["dimensions"] = dimensions
    if "overall_score" in score:
        score["overall_score"] = _normalize_decision_ratio(score["overall_score"])
    return score


def _normalize_decision_votes(value: Any) -> Any:
    if isinstance(value, Mapping):
        return [_normalize_decision_vote(value)]
    if not isinstance(value, list):
        return value
    return [
        _normalize_decision_vote(item) if isinstance(item, Mapping) else item
        for item in value
    ]


def _normalize_decision_vote(value: Mapping[str, Any]) -> dict[str, Any]:
    vote = dict(value)
    _copy_first_present_alias(vote, "agent_key", ("agentKey", "agent", "key"))
    _copy_first_present_alias(vote, "agent_name", ("agentName", "name"))
    # 审查修复（阶段 3 遗留）：与 scores 一致，agent_name 缺失时用 agent_key 回填
    if not (str(vote.get("agent_name") or "").strip()) and str(
        vote.get("agent_key") or ""
    ).strip():
        vote["agent_name"] = str(vote["agent_key"]).strip()
    _copy_first_present_alias(vote, "vote_label", ("voteLabel", "label"))
    _copy_first_present_alias(vote, "reason", ("rationale", "justification"))
    if "vote" in vote:
        vote["vote"] = _normalize_decision_vote_value(vote["vote"])
    if "confidence" in vote:
        vote["confidence"] = _normalize_decision_ratio(vote["confidence"])
    return vote


def _normalize_decision_disputes(value: Any) -> Any:
    if isinstance(value, Mapping):
        return [_normalize_decision_dispute(value)]
    if not isinstance(value, list):
        return value
    return [
        _normalize_decision_dispute(item) if isinstance(item, Mapping) else item
        for item in value
    ]


def _normalize_decision_dispute(value: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(value)
    _copy_first_present_alias(dispute, "participants", ("agents", "agent_keys"))
    _copy_first_present_alias(dispute, "decision", ("resolution", "final_decision"))
    _copy_first_present_alias(dispute, "topic", ("title", "subject", "issue"))
    if "severity" in dispute:
        dispute["severity"] = _normalize_decision_severity(dispute["severity"])
    if "participants" in dispute:
        dispute["participants"] = _coerce_decision_string_list(
            dispute["participants"]
        )
    normalized_evidence = _normalize_dispute_evidence(dispute)
    if normalized_evidence is not None:
        dispute["evidence"] = normalized_evidence
    return dispute


def _normalize_dispute_evidence(dispute: Mapping[str, Any]) -> list[str] | None:
    evidence: list[str] = []
    canonical_present = "evidence" in dispute
    canonical = _normalized_decision_text_items(dispute.get("evidence"))
    if canonical_present and canonical is None:
        return None
    evidence.extend(canonical or ())

    for alias in DISPUTE_EVIDENCE_ALIASES:
        if alias not in dispute:
            continue
        alias_items = _normalized_decision_text_items(dispute.get(alias))
        if alias_items:
            evidence.extend(alias_items)

    evidence = _dedupe_decision_evidence(evidence)
    if evidence:
        return evidence[:4]

    # Opinions are not evidence.  A missing evidence field must remain missing
    # so the decision contract can report an unresolved arbitration instead of
    # manufacturing a supporting record from participant prose.
    return [] if canonical_present else None


def _normalized_decision_text_items(value: Any) -> list[str] | None:
    if value is None:
        return []
    if isinstance(value, str):
        text = _short_text(value, 80)
        return [text] if text and not _is_dispute_evidence_placeholder(text) else []
    if not isinstance(value, list):
        return None
    if any(not isinstance(item, str) for item in value):
        return None
    return [
        text
        for item in value
        if (text := _short_text(item, 80))
        and not _is_dispute_evidence_placeholder(text)
    ]


def _is_dispute_evidence_placeholder(value: str) -> bool:
    normalized = " ".join(value.strip().split()).casefold()
    normalized = normalized.strip(" .。:：;；")
    if normalized in DISPUTE_EVIDENCE_PLACEHOLDERS:
        return True
    remainder = normalized
    for placeholder in sorted(
        DISPUTE_EVIDENCE_PLACEHOLDERS,
        key=len,
        reverse=True,
    ):
        remainder = remainder.replace(placeholder, "")
    return not re.sub(r"[\W_]+", "", remainder, flags=re.UNICODE)


def _dedupe_decision_evidence(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.casefold()
        if normalized in seen:
            continue
        result.append(value)
        seen.add(normalized)
    return result


def _normalize_decision_arbitration(value: Mapping[str, Any]) -> dict[str, Any]:
    arbitration = dict(value)
    _copy_first_present_alias(
        arbitration,
        "final_action",
        ("finalAction", "action", "decision"),
    )
    _copy_first_present_alias(
        arbitration,
        "action_label",
        ("actionLabel", "label", "decision_label", "decisionLabel"),
    )
    _copy_first_present_alias(arbitration, "reason", ("rationale", "summary"))
    _copy_first_present_alias(
        arbitration,
        "rule_basis",
        ("ruleBasis", "basis", "rules", "criteria", "decisionBasis"),
    )
    _copy_first_present_alias(arbitration, "quality_status", ("qualityStatus",))
    _copy_first_present_alias(
        arbitration,
        "evidence",
        (
            "supporting_evidence",
            "supportingEvidence",
            "evidenceBasis",
            "references",
            "signals",
        ),
    )
    _copy_first_present_alias(
        arbitration,
        "can_start_learning",
        ("canStartLearning", "can_start", "canStart"),
    )
    if "rule_basis" in arbitration:
        arbitration["rule_basis"] = _coerce_decision_string_list(
            arbitration["rule_basis"]
        )
    if "evidence" in arbitration:
        arbitration["evidence"] = _coerce_decision_string_list(arbitration["evidence"])
    if "can_start_learning" in arbitration:
        arbitration["can_start_learning"] = _normalize_decision_bool(
            arbitration["can_start_learning"]
        )
    return arbitration


def _copy_first_present_alias(
    normalized: dict[str, Any],
    canonical: str,
    aliases: tuple[str, ...],
) -> None:
    if _decision_value_present(normalized.get(canonical)):
        return
    for alias in aliases:
        if _decision_value_present(normalized.get(alias)):
            normalized[canonical] = normalized[alias]
            return


def _copy_decision_disputes_alias(normalized: dict[str, Any]) -> None:
    if "disputes" in normalized and normalized["disputes"] is not None:
        return
    for alias in ("dispute", "conflicts", "conflict_points", "dispute_points"):
        if alias in normalized and normalized[alias] is not None:
            normalized["disputes"] = normalized[alias]
            return


def _decision_value_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list | tuple | set | dict):
        return bool(value)
    return True


def _normalize_decision_vote_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().lower()
    if normalized in {"approve", "approved", "pass", "passed", "start_learning"}:
        return "approve"
    if normalized in {
        "warning",
        "warn",
        "approve_with_warning",
        "approve_with_condition",
        "pass_with_warning",
    }:
        return "warning"
    if normalized in {"revise", "revision", "revise_before_learning", "reject", "rejected", "deny", "denied"}:
        return "revise"
    if normalized in {"remediate", "remediation", "remediate_first"}:
        return "remediate"
    if normalized in {"advance", "advanced", "next_level"}:
        return "advance"
    if normalized in {"hold_preview", "preview", "confirm_direction"}:
        return "hold_preview"
    # 审查修复（阶段 3 遗留）：LLM 常输出中文标签——映射到枚举
    if normalized in {"通过", "同意", "放行"}:
        return "approve"
    if normalized in {"带风险通过", "有条件通过", "警告"}:
        return "warning"
    if normalized in {"修正后再学", "需修正", "修正", "拒绝", "驳回"}:
        return "revise"
    if normalized in {"先补救", "补救", "需补救"}:
        return "remediate"
    if normalized in {"进入进阶", "进阶"}:
        return "advance"
    if normalized in {"仅确认方向", "预览"}:
        return "hold_preview"
    return value


def _normalize_decision_severity(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().lower()
    if normalized in {"low", "minor", "safe"}:
        return "low"
    if normalized in {"medium", "moderate", "warning"}:
        return "medium"
    if normalized in {"high", "severe", "critical"}:
        return "high"
    return value


def _normalize_decision_ratio(value: Any) -> Any:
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


def _normalize_decision_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "y", "1", "allow", "allowed", "是"}:
            return True
        if normalized in {"false", "no", "n", "0", "deny", "denied", "否"}:
            return False
    return value


def _coerce_decision_string_list(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, list):
        return value
    return value


def _raise_decision_validation_error(
    message: str,
    *,
    field_paths: list[str],
    error_types: list[str],
) -> None:
    error = DecisionAgentError(message)
    setattr(
        error,
        "validation_metadata",
        _decision_validation_metadata(
            fallback_reason="schema_validation_failed",
            field_paths=field_paths,
            error_types=error_types,
        ),
    )
    raise error


def _record_decision_validation_metadata(
    error: BaseException,
    *,
    response_text: str,
    observation: Mapping[str, Any] | None = None,
) -> None:
    metadata = getattr(error, "validation_metadata", None)
    if not isinstance(metadata, dict):
        metadata = _decision_validation_metadata(
            fallback_reason=getattr(error, "fallback_reason", None)
            or "schema_validation_failed",
            field_paths=[],
            error_types=[error.__class__.__name__],
            response_text=response_text,
            observation=observation,
        )
    else:
        metadata = {
            **metadata,
            **_decision_response_observation(response_text),
            **_decision_observation_metadata(observation),
            **_decision_validation_shape_summary(
                observation,
                list(metadata.get("field_paths") or ()),
            ),
        }
    setattr(error, "validation_metadata", metadata)
    record_structured_output_metadata(metadata)


def _decision_validation_metadata_from_failure(
    failure: Any,
    *,
    fallback_reason: str,
    response_text: str,
    observation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    field_paths: list[str] = []
    error_types: list[str] = []
    issues = getattr(failure, "issues", ()) if failure is not None else ()
    for issue in issues or ():
        path = getattr(issue, "field_path", ())
        field_paths.append(_field_path_to_string(path))
        error_types.append(str(getattr(issue, "error_type", "") or "validation_error"))
    classification = str(
        getattr(failure, "classification", "") or "schema_validation_error"
    )
    error_count = int(getattr(failure, "error_count", 0) or len(field_paths) or 1)
    if not error_types:
        error_types = [classification]
    metadata = _decision_validation_metadata(
        fallback_reason=fallback_reason,
        field_paths=field_paths,
        error_types=error_types,
        error_count=error_count,
        response_text=response_text,
        observation=observation,
    )
    metadata["classification"] = classification
    return metadata


def _decision_validation_metadata(
    *,
    fallback_reason: str,
    field_paths: list[str],
    error_types: list[str],
    error_count: int | None = None,
    response_text: str | None = None,
    validation_status: str = "failed",
    observation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    bounded_paths = [path for path in field_paths if path][:20]
    bounded_types = [error_type for error_type in error_types if error_type][:20]
    error_type_counts: dict[str, int] = {}
    for error_type in bounded_types:
        error_type_counts[error_type] = error_type_counts.get(error_type, 0) + 1
    metadata = {
        "contract_version": "decision.validation.v1",
        "validation_status": validation_status,
        "fallback_reason": fallback_reason,
        "error_count": error_count if error_count is not None else len(bounded_types),
        "error_types": error_type_counts,
        "field_paths": bounded_paths,
    }
    if response_text is not None:
        metadata.update(_decision_response_observation(response_text))
    metadata.update(_decision_observation_metadata(observation))
    metadata.update(_decision_validation_shape_summary(observation, bounded_paths))
    return metadata


def _decision_observation_metadata(
    observation: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "decision_shape": dict(observation or _empty_decision_shape_observation()),
        "repair_supported": True,
        "repair_eligible": False,
        "repair_requested": False,
        "repair_budget_authorized": False,
        "repair_dispatch_attempted": False,
        "repair_dispatch_observed": False,
        "repair_invoked": False,
        "repair_decision_reason": "not_requested",
    }


def _decision_update_repair_metadata(
    metadata: Mapping[str, Any],
    **updates: Any,
) -> dict[str, Any]:
    allowed = {
        "repair_eligible",
        "repair_requested",
        "repair_budget_authorized",
        "repair_dispatch_attempted",
        "repair_dispatch_observed",
        "repair_response_received",
        "repair_response_valid",
        "repair_applied",
        "repair_invoked",
        "repair_decision_reason",
    }
    merged = dict(metadata)
    merged["repair_supported"] = True
    for key, value in updates.items():
        if key in allowed:
            merged[key] = value
    return merged


def _decision_validation_shape_summary(
    observation: Mapping[str, Any] | None,
    field_paths: list[str],
) -> dict[str, Any]:
    if not any(path.endswith("decision") for path in field_paths):
        return {}
    disputes = (observation or {}).get("disputes")
    if not isinstance(disputes, list) or not disputes:
        return {}
    first = disputes[0]
    if not isinstance(first, Mapping):
        return {}
    return {
        "validation_expected_type": "string",
        "validation_actual_type": str(first.get("decision_raw_type") or "unknown"),
        "validation_observed_length": int(first.get("decision_raw_length") or 0),
        "validation_trimmed_length": int(
            first.get("decision_trimmed_length") or 0
        ),
    }


def _decision_response_observation(response_text: str) -> dict[str, Any]:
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


def _validate_decision_semantics(parsed: dict[str, Any]) -> None:
    for score_index, score in enumerate(parsed["scores"]):
        if not isinstance(score, dict):
            _raise_decision_validation_error(
                "decision score must be an object",
                field_paths=[f"scores.{score_index}"],
                error_types=["type_error"],
            )
        for field in ("agent_key", "agent_name", "rationale"):
            _require_decision_text(
                score.get(field),
                field=field,
                field_path=f"scores.{score_index}.{field}",
            )
        dimensions = score.get("dimensions")
        if not isinstance(dimensions, dict) or not dimensions:
            _raise_decision_validation_error(
                "decision score dimensions cannot be empty",
                field_paths=[f"scores.{score_index}.dimensions"],
                error_types=["list_empty"],
            )
        for key, value in dimensions.items():
            _require_decision_text(
                key,
                field="score dimension",
                field_path=f"scores.{score_index}.dimensions",
            )
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not 0 <= float(value) <= 1
            ):
                _raise_decision_validation_error(
                    "score dimension must be between 0 and 1",
                    field_paths=[f"scores.{score_index}.dimensions.{key}"],
                    error_types=["value_range"],
                )

    for vote_index, vote in enumerate(parsed["votes"]):
        if not isinstance(vote, dict):
            _raise_decision_validation_error(
                "decision vote must be an object",
                field_paths=[f"votes.{vote_index}"],
                error_types=["type_error"],
            )
        for field in ("agent_key", "agent_name", "vote_label", "reason"):
            _require_decision_text(
                vote.get(field),
                field=field,
                field_path=f"votes.{vote_index}.{field}",
            )

    for dispute_index, dispute in enumerate(parsed["disputes"]):
        if not isinstance(dispute, dict):
            _raise_decision_validation_error(
                "decision dispute must be an object",
                field_paths=[f"disputes.{dispute_index}"],
                error_types=["type_error"],
            )
        _validate_decision_dispute_materials(dispute, dispute_index=dispute_index)

    arbitration = parsed.get("arbitration")
    if not isinstance(arbitration, dict):
        _raise_decision_validation_error(
            "decision arbitration must be an object",
            field_paths=["arbitration"],
            error_types=["type_error"],
        )
    for field in ("final_action", "action_label", "reason"):
        _require_decision_text(
            arbitration.get(field),
            field=field,
            field_path=f"arbitration.{field}",
        )
    _require_decision_text_list(
        arbitration.get("rule_basis"),
        field="arbitration rule_basis",
        field_path="arbitration.rule_basis",
    )
    _require_decision_text_list(
        arbitration.get("evidence"),
        field="arbitration evidence",
        field_path="arbitration.evidence",
    )
    _require_decision_text(
        parsed.get("collaboration_summary"),
        field="collaboration_summary",
        field_path="collaboration_summary",
    )


def _validate_decision_dispute_materials(
    dispute: Mapping[str, Any],
    *,
    dispute_index: int,
) -> None:
    base = f"disputes.{dispute_index}"
    missing_fields: list[str] = []
    for field in ("topic", "severity", "decision"):
        if not isinstance(dispute.get(field), str) or not dispute[field].strip():
            missing_fields.append(f"{base}.{field}")

    raw_participants = dispute.get("participants")
    participants: list[str] = []
    if not isinstance(raw_participants, list) or not raw_participants:
        missing_fields.append(f"{base}.participants")
    else:
        for participant in raw_participants:
            if not isinstance(participant, str) or not participant.strip():
                missing_fields.append(f"{base}.participants.*")
                continue
            normalized = participant.strip()
            if normalized not in participants:
                participants.append(normalized)
        if not participants:
            missing_fields.append(f"{base}.participants")

    opinions = dispute.get("opinions")
    if not isinstance(opinions, Mapping) or not opinions:
        missing_fields.append(f"{base}.opinions")
    else:
        for participant in participants:
            opinion = opinions.get(participant)
            if not isinstance(opinion, str) or not opinion.strip():
                missing_fields.append(f"{base}.opinions.*")
        for participant, opinion in opinions.items():
            if not isinstance(participant, str) or not participant.strip():
                missing_fields.append(f"{base}.opinions.*")
            if not isinstance(opinion, str) or not opinion.strip():
                missing_fields.append(f"{base}.opinions.*")

    evidence = dispute.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        missing_fields.append(f"{base}.evidence")
    elif any(not isinstance(item, str) or not item.strip() for item in evidence):
        missing_fields.append(f"{base}.evidence.*")

    if missing_fields:
        _raise_decision_missing_materials(missing_fields)


def _raise_decision_missing_materials(missing_fields: list[str]) -> None:
    raise _decision_missing_materials_error(missing_fields)


def _decision_missing_materials_error(
    missing_fields: list[str],
) -> DecisionMissingRequiredMaterialsError:
    sanitized = _decision_missing_fields(missing_fields)
    error = DecisionMissingRequiredMaterialsError("decision_missing_required_materials")
    error.fallback_reason = "decision_missing_required_materials"
    error.missing_fields = sanitized
    error.validation_metadata = _decision_validation_metadata(
        fallback_reason="decision_missing_required_materials",
        field_paths=sanitized,
        error_types=["decision_missing_required_materials"] * max(1, len(sanitized)),
    )
    error.validation_metadata["reason_code"] = "decision_missing_required_materials"
    error.validation_metadata["missing_fields"] = sanitized
    return error


def _decision_repair_failure_error(
    original_error: DecisionAgentError,
    *,
    repair_error: DecisionAgentError | None = None,
) -> DecisionAgentError:
    """Return a stable, non-fabricated terminal error after one repair.

    Missing dispute materials retain their specific public reason code.  Other
    decision-contract failures remain schema failures rather than being falsely
    relabelled as an evidence dispute.
    """

    material_error = next(
        (
            error
            for error in (repair_error, original_error)
            if isinstance(error, DecisionMissingRequiredMaterialsError)
        ),
        None,
    )
    if isinstance(material_error, DecisionMissingRequiredMaterialsError):
        return _decision_missing_materials_error(
            _decision_missing_fields_from_error(material_error)
            or _decision_missing_fields_from_error(original_error)
        )

    error = DecisionAgentError("decision_schema_repair_failed")
    error.fallback_reason = "schema_validation_failed"
    return error


def _decision_missing_fields(value: Any) -> list[str]:
    if not isinstance(value, list | tuple | set):
        return []
    result: list[str] = []
    for raw in value:
        path = _decision_missing_field_path(raw)
        if path and path not in result:
            result.append(path)
        if len(result) >= 20:
            break
    return result


def _decision_missing_field_path(value: Any) -> str:
    parts = str(value or "").split(".")
    safe_parts: list[str] = []
    for part in parts:
        text = str(part or "").strip()
        if text.isdigit() or text == "*":
            safe_parts.append("*")
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", text):
            safe_parts.append(text)
        elif text:
            safe_parts.append("*")
    return ".".join(safe_parts[:12])


def _require_decision_text(
    value: Any,
    *,
    field: str,
    field_path: str,
) -> str:
    if not isinstance(value, str) or not value.strip():
        _raise_decision_validation_error(
            f"{field} cannot be blank",
            field_paths=[field_path],
            error_types=["blank"],
        )
    return value.strip()


def _require_decision_text_list(
    value: Any,
    *,
    field: str,
    field_path: str,
) -> list[str]:
    if not isinstance(value, list) or not value:
        _raise_decision_validation_error(
            f"{field} cannot be empty",
            field_paths=[field_path],
            error_types=["list_empty"],
        )
    return [
        _require_decision_text(
            item,
            field=field,
            field_path=f"{field_path}.{index}",
        )
        for index, item in enumerate(value)
    ]


def _decision_collaboration_state(value: Mapping[str, Any]) -> dict[str, Any]:
    disputes = value.get("disputes")
    if not isinstance(disputes, list) or not disputes:
        return {
            "decision_status": "not_applicable",
            "evidence_status": "complete",
            "missing_fields": [],
        }
    missing_fields: list[str] = []
    for index, dispute in enumerate(disputes):
        if not isinstance(dispute, Mapping):
            missing_fields.append(f"disputes.{index}")
            continue
        try:
            _validate_decision_dispute_materials(dispute, dispute_index=index)
        except DecisionMissingRequiredMaterialsError as error:
            missing_fields.extend(_decision_missing_fields_from_error(error))
    missing_fields = _decision_missing_fields(missing_fields)
    return {
        "decision_status": "unresolved" if missing_fields else "resolved",
        "evidence_status": "incomplete" if missing_fields else "complete",
        "missing_fields": missing_fields,
    }


def _decision_missing_fields_from_error(error: BaseException) -> list[str]:
    direct = getattr(error, "missing_fields", None)
    if isinstance(direct, list):
        return _decision_missing_fields(direct)
    metadata = getattr(error, "validation_metadata", None)
    if isinstance(metadata, Mapping):
        fields = metadata.get("missing_fields") or metadata.get("field_paths")
        if isinstance(fields, list):
            return _decision_missing_fields(fields)
    return []


def _decision_requires_formal_materials(request: DecisionRequest) -> bool:
    explicit = getattr(request, "formal_generation", None)
    if isinstance(explicit, bool):
        return explicit
    extras = getattr(request, "model_extra", None)
    return isinstance(extras, Mapping) and extras.get("formal_generation") is True


def _unresolved_decision_rule_fallback(
    request: DecisionRequest,
    error: BaseException | None,
) -> dict[str, Any]:
    fallback = arbitrate_generation_decision(request)
    missing_fields = _decision_missing_fields_from_error(error) if error else []
    fallback.update(
        {
            "decision_status": "unresolved",
            "evidence_status": "incomplete",
            "missing_fields": missing_fields,
            "fallback_reason": "schema_validation_failed",
            "error_message": "decision_missing_required_materials",
        }
    )
    return fallback


def _safe_decision_failure_code(error: BaseException) -> str:
    if isinstance(error, DecisionMissingRequiredMaterialsError):
        return "decision_missing_required_materials"
    reason = fallback_reason_from_exception(error)
    return (
        reason
        if reason
        in {
            "schema_validation_failed",
            "llm_empty_response",
            "llm_invalid_json",
            "llm_timeout",
            "llm_unavailable",
            "provider_disabled",
            "unknown_error",
        }
        else "schema_validation_failed"
    )


def _decision_repair_prompt(
    request: DecisionRequest,
    *,
    missing_fields: list[str],
) -> str:
    return (
        "The previous decision JSON declared a dispute without the required "
        "arbitration materials. Return one corrected JSON object only. "
        "For every dispute include topic, severity, participants, an opinion for "
        "each participant, evidence, and decision. Do not invent missing facts; "
        "if the available context has no evidence, return an empty disputes list.\n"
        f"Missing fields: {','.join(missing_fields) or 'disputes'}\n"
        "Safe context: "
        + json.dumps(
            {
                "input_summary": _decision_llm_context(request),
                "rule_reference": _compact_decision_reference(
                    arbitrate_generation_decision(request)
                ),
            },
            ensure_ascii=False,
        )
    )


def _decision_truth_fields(
    request: DecisionRequest,
    *,
    source: str,
) -> dict[str, Any]:
    """11A: 按实际执行形态映射真值四维 + 协同形态 + 人类可读标签。

    rules -> 规则推导（offline_rule，非独立辩论）
    llm   -> 单一 LLM 综合（real_provider + generation 角色）
    fallback / rule_fallback -> 规则兜底（fallback）
    """
    if source == "llm":
        execution_mode = "real_provider"
        provider_role = "generation"
        collaboration_mode = "single_llm_synthesis"
        truth_label = "单模型综合·协同决策记录"
        formal_gate_refs = ["REAL_LLM"]
    elif source in ("fallback", "rule_fallback"):
        execution_mode = "fallback"
        provider_role = "none"
        collaboration_mode = "rule_derived"
        truth_label = (
            "规则推导·合同失败兜底"
            if source == "rule_fallback"
            else "规则推导·异常兜底"
        )
        formal_gate_refs = []
    else:
        execution_mode = "offline_rule"
        provider_role = "none"
        collaboration_mode = "rule_derived"
        truth_label = "规则推导·协同决策记录"
        formal_gate_refs = []
    return {
        "execution_mode": execution_mode,
        "provider_role": provider_role,
        "data_scope": request.data_scope,
        "collaboration_mode": collaboration_mode,
        "formal_gate_refs": formal_gate_refs,
        "truth_label": truth_label,
    }


def _inject_decision_truth(
    result: dict[str, Any],
    request: DecisionRequest,
    *,
    source: str,
) -> dict[str, Any]:
    """就地注入真值标签并返回同一 dict，便于链式返回。"""
    result.update(_decision_truth_fields(request, source=source))
    return result


def arbitrate_generation_decision(
    payload: DecisionRequest | dict[str, Any],
) -> dict[str, Any]:
    request = DecisionRequest.model_validate(payload)
    scores = _build_scores(request)
    votes = _build_votes(request, scores)
    disputes = _build_disputes(request, scores=scores)
    arbitration = _build_arbitration(request, scores=scores, disputes=disputes, votes=votes)
    result = {
        "scores": [score.model_dump() for score in scores],
        "disputes": [dispute.model_dump() for dispute in disputes],
        "votes": [vote.model_dump() for vote in votes],
        "arbitration": arbitration.model_dump(),
        "collaboration_summary": _collaboration_summary(
            arbitration=arbitration,
            disputes=disputes,
            votes=votes,
        ),
        "source": "rules",
        "fallback_used": False,
    }
    _inject_decision_truth(result, request, source="rules")
    result.update(_decision_collaboration_state(result))
    _validate_decision_semantics(result)
    return DecisionResponse.model_validate(result).model_dump()


def _build_scores(request: DecisionRequest) -> list[AgentDecisionScore]:
    retrieval = request.knowledge_retrieval_result
    course_generation = request.course_generation_result
    assessment = request.assessment_result
    audit = request.audit_result
    profile = request.profile_diagnosis_result
    planning = request.course_planning_result
    coverage = _assessment_coverage(assessment)
    chapter_counts = _chapter_counts(course_generation)
    knowledge_coverage = _ratio(
        audit.get("knowledge_source_coverage"),
        default=_ratio(retrieval.get("knowledge_coverage"), default=0.72),
    )
    difficulty_match = _ratio(audit.get("difficulty_match"), default=0.76)
    hallucination_safety = 1 - _risk_weight(request.risk_level or audit.get("risk_level"))

    return [
        _score(
            "diagnosis",
            "画像诊断 Agent",
            {
                "profile_match": _profile_match_score(profile),
                "evidence_completeness": min(
                    len(_list(profile.get("profile_evidence_sources"))) / 4,
                    1.0,
                )
                or 0.62,
                "difficulty_readiness": 0.68
                if _list(profile.get("weaknesses") or profile.get("knowledge_gaps"))
                else 0.82,
            },
            "画像已用于难度和薄弱点判断。",
        ),
        _score(
            "retrieval",
            "知识检索 Agent",
            {
                "knowledge_coverage": knowledge_coverage,
                "source_traceability": 0.45
                if retrieval.get("knowledge_insufficient")
                else min(len(_list(retrieval.get("retrieved_chunks"))) / 4, 1.0) or 0.7,
            },
            "知识库覆盖率和引用片段决定知识可信度。",
        ),
        _score(
            "planning",
            "课程规划 Agent",
            {
                "structure_completeness": min(
                    len(_list(planning.get("modules"))) / 3,
                    1.0,
                )
                or 0.62,
                "difficulty_alignment": difficulty_match,
            },
            "规划结构和推荐难度需要与画像保持一致。",
        ),
        _score(
            "course_generation",
            "课程内容生成 Agent",
            {
                "resource_completeness": _resource_completeness(chapter_counts),
                "knowledge_traceability": _chapter_traceability(course_generation),
                "fallback_stability": 0.58
                if _contains_truthy(course_generation, "fallback_used")
                else 0.86,
            },
            "课程正文、摘要比例和知识引用决定资源可学习性。",
        ),
        _score(
            "practice_test",
            "练习测评 Agent",
            {
                "assessment_coverage": _coverage_ratio(coverage),
                "item_completeness": min(len(_list(assessment.get("test_item_ids"))) / 4, 1.0)
                or 0.72,
            },
            "测评应覆盖完整章节并包含可检查题目。",
        ),
        _score(
            "review",
            "质量审核 Agent",
            {
                "knowledge_coverage": knowledge_coverage,
                "difficulty_match": difficulty_match,
                "hallucination_safety": hallucination_safety,
                "issue_control": _issue_control_score(audit),
            },
            "审核结论约束最终是否允许直接学习。",
        ),
    ]


def _build_votes(
    request: DecisionRequest,
    scores: list[AgentDecisionScore],
) -> list[DecisionVote]:
    score_map = {score.agent_key: score for score in scores}
    review_status = (request.review_status or "").lower()
    risk_level = (request.risk_level or request.audit_result.get("risk_level") or "").lower()
    coverage = _assessment_coverage(request.assessment_result)
    knowledge_insufficient = bool(request.knowledge_retrieval_result.get("knowledge_insufficient"))
    has_weaknesses = bool(
        _list(
            request.profile_diagnosis_result.get("weaknesses")
            or request.profile_diagnosis_result.get("knowledge_gaps")
        )
    )

    votes = [
        _vote(
            "diagnosis",
            "画像诊断 Agent",
            "remediate" if has_weaknesses else "approve",
            "学习者仍有薄弱点，建议课程保留补救路径。"
            if has_weaknesses
            else "画像风险较低，可以按当前路径推进。",
            score_map["diagnosis"].overall_score,
        ),
        _vote(
            "retrieval",
            "知识检索 Agent",
            "revise" if knowledge_insufficient else "approve",
            "知识库依据不足，需要补充来源后再进入正式学习。"
            if knowledge_insufficient
            else "知识片段可支撑当前课程生成。",
            score_map["retrieval"].overall_score,
        ),
        _vote(
            "course_generation",
            "课程内容生成 Agent",
            _vote_from_score(score_map["course_generation"].overall_score),
            "课程资源完整度由完整章节、摘要章节和知识引用共同决定。",
            score_map["course_generation"].overall_score,
        ),
        _vote(
            "practice_test",
            "练习测评 Agent",
            "revise" if _coverage_ratio(coverage) < 0.8 else "approve",
            "测评覆盖不完整，需要按完整章节补齐。"
            if _coverage_ratio(coverage) < 0.8
            else "测评覆盖当前完整章节。",
            score_map["practice_test"].overall_score,
        ),
        _vote(
            "review",
            "质量审核 Agent",
            "revise"
            if review_status in {"rejected", "failed"} or risk_level == "high"
            else "warning"
            if review_status in {"warning", "preview_warning"} or risk_level == "medium"
            else "hold_preview"
            if review_status.startswith("preview")
            else "approve",
            _review_vote_reason(review_status=review_status, risk_level=risk_level),
            score_map["review"].overall_score,
        ),
    ]
    return votes


def _build_disputes(
    request: DecisionRequest,
    *,
    scores: list[AgentDecisionScore],
) -> list[DecisionDispute]:
    disputes: list[DecisionDispute] = []
    retrieval = request.knowledge_retrieval_result
    audit = request.audit_result
    coverage = _assessment_coverage(request.assessment_result)
    chapter_counts = _chapter_counts(request.course_generation_result)
    score_map = {score.agent_key: score for score in scores}
    review_status = (request.review_status or "").lower()
    retrieval_evidence = _retrieval_dispute_evidence(retrieval, audit=audit)

    if review_status.startswith("preview"):
        disputes.append(
            DecisionDispute(
                topic="预览课程是否可以直接学习",
                severity="low",
                participants=["质量审核 Agent", "决策 Agent"],
                opinions={
                    "质量审核 Agent": "预览可用于确认方向。",
                    "决策 Agent": "预览不应直接学习，确认后生成正式课程。",
                },
                decision="保留预览态，提示用户生成正式课程。",
                evidence=[f"review_status={request.review_status}"],
            )
        )

    if retrieval_evidence and (
        retrieval.get("knowledge_insufficient")
        or score_map["retrieval"].overall_score < 0.6
    ):
        disputes.append(
            DecisionDispute(
                topic="知识依据是否足够",
                severity="high" if retrieval.get("knowledge_insufficient") else "medium",
                participants=["知识检索 Agent", "质量审核 Agent", "决策 Agent"],
                opinions={
                    "知识检索 Agent": "当前检索证据不足或覆盖偏低。",
                    "质量审核 Agent": "知识覆盖不足会增加幻觉风险。",
                    "决策 Agent": "正式学习前应补充知识来源或标记风险。",
                },
                decision="优先补充知识来源，不能把无来源内容伪装为有依据。",
                evidence=retrieval_evidence,
            )
        )

    if _ratio(audit.get("difficulty_match"), default=0.76) < 0.7:
        disputes.append(
            DecisionDispute(
                topic="课程难度是否匹配画像",
                severity="medium",
                participants=["画像诊断 Agent", "课程规划 Agent", "质量审核 Agent"],
                opinions={
                    "画像诊断 Agent": "学习者基础需要补救或降阶。",
                    "课程规划 Agent": "课程仍按目标路径推进。",
                    "质量审核 Agent": "难度匹配偏低，建议调整讲解深度和测评。",
                },
                decision="保持目标方向，但降低早期章节密度并补充前置解释。",
                evidence=[f"difficulty_match={audit.get('difficulty_match')}"],
            )
        )

    if coverage and _coverage_ratio(coverage) < 0.8:
        disputes.append(
            DecisionDispute(
                topic="测评是否覆盖完整章节",
                severity="high",
                participants=["练习测评 Agent", "质量审核 Agent", "决策 Agent"],
                opinions={
                    "练习测评 Agent": "已生成基础测评。",
                    "质量审核 Agent": "测评覆盖不完整会削弱学习闭环。",
                    "决策 Agent": "需要按完整章节补齐测评后再降低风险。",
                },
                decision="补齐完整章节对应测评，记录覆盖率。",
                evidence=[
                    f"covered_chapters={coverage.get('covered_chapters')}",
                    f"full_chapters={coverage.get('full_chapters')}",
                ],
            )
        )

    if chapter_counts["total"] > 0 and _resource_completeness(chapter_counts) < 0.65:
        disputes.append(
            DecisionDispute(
                topic="课程资源完整度是否足够",
                severity="medium",
                participants=["课程内容生成 Agent", "质量审核 Agent"],
                opinions={
                    "课程内容生成 Agent": "已生成可预览章节结构。",
                    "质量审核 Agent": "摘要章节过多时不应视为完整可学习正文。",
                },
                decision="将预览和正式课程区分展示，正式学习前补齐关键完整章节。",
                evidence=[
                    f"full_chapters={chapter_counts['full']}",
                    f"summary_chapters={chapter_counts['summary']}",
                ],
            )
        )

    return disputes[:6]


def _retrieval_dispute_evidence(
    retrieval: Mapping[str, Any],
    *,
    audit: Mapping[str, Any],
) -> list[str]:
    evidence: list[str] = []
    for field in (
        "missing_points",
        "missing_required_points",
        "insufficiency_reasons",
    ):
        for value in _list(retrieval.get(field)):
            text = _short_text(value, 80)
            if text and not _is_dispute_evidence_placeholder(text):
                evidence.append(f"knowledge_retrieval_result.{field}: {text}"[:80])
    if retrieval.get("knowledge_insufficient") is True:
        evidence.append("knowledge_retrieval_result.knowledge_insufficient=true")
    for field in ("knowledge_coverage", "coverage"):
        value = retrieval.get(field)
        if isinstance(value, int | float) and not isinstance(value, bool):
            evidence.append(f"knowledge_retrieval_result.{field}={value}")
    audit_coverage = audit.get("knowledge_source_coverage")
    if isinstance(audit_coverage, int | float) and not isinstance(
        audit_coverage, bool
    ):
        evidence.append(
            f"audit_result.knowledge_source_coverage={audit_coverage}"
        )
    return _dedupe_decision_evidence(evidence)[:4]


def _build_arbitration(
    request: DecisionRequest,
    *,
    scores: list[AgentDecisionScore],
    disputes: list[DecisionDispute],
    votes: list[DecisionVote],
) -> DecisionArbitration:
    review_status = (request.review_status or "").lower()
    risk_level = (request.risk_level or request.audit_result.get("risk_level") or "").lower()
    quality_status = request.quality_status or request.review_status
    rule_basis: list[str] = []
    evidence = [vote.reason for vote in votes[:4]]

    if review_status.startswith("preview"):
        rule_basis.append("预览课程不直接进入学习；确认方向后生成正式课程。")
        failed = review_status == "preview_failed" or risk_level == "high"
        return DecisionArbitration(
            final_action="revise_preview" if failed else "generate_formal_course",
            action_label="修正预览" if failed else "生成正式课程",
            reason=(
                "预览检查未通过，需要先调整目标或补充依据。"
                if failed
                else "当前结果是预览版，可用于确认方向；正式学习前应生成正式课程。"
            ),
            rule_basis=rule_basis,
            evidence=evidence,
            quality_status=quality_status,
            can_start_learning=False,
        )

    if (
        review_status in {"rejected", "failed"}
        or risk_level == "high"
        or any(vote.vote == "revise" for vote in votes)
    ):
        rule_basis.append("高风险、审核不通过或关键 Agent 投票要求修正时，不建议直接学习。")
        return DecisionArbitration(
            final_action="revise_before_learning",
            action_label="修正后再学习",
            reason=_rejection_reason(request, disputes=disputes),
            rule_basis=rule_basis,
            evidence=evidence,
            quality_status=quality_status,
            can_start_learning=False,
        )

    if review_status == "warning" or risk_level == "medium" or disputes:
        rule_basis.append("中风险内容允许学习，但必须展示风险和优化建议。")
        return DecisionArbitration(
            final_action="allow_with_warnings",
            action_label="带风险通过",
            reason="未触发高风险拦截，但仍存在需要用户知情的协同争议或优化建议。",
            rule_basis=rule_basis,
            evidence=evidence,
            quality_status=quality_status,
            can_start_learning=bool(
                request.can_start_learning if request.can_start_learning is not None else True
            ),
        )

    rule_basis.append("低风险且审核通过时允许进入学习。")
    return DecisionArbitration(
        final_action="approve_learning",
        action_label="通过并开始学习",
        reason="各 Agent 评分和审核结论未发现阻断项。",
        rule_basis=rule_basis,
        evidence=evidence,
        quality_status=quality_status,
        can_start_learning=bool(
            request.can_start_learning if request.can_start_learning is not None else True
        ),
    )


def _collaboration_summary(
    *,
    arbitration: DecisionArbitration,
    disputes: list[DecisionDispute],
    votes: list[DecisionVote],
) -> str:
    dispute_text = (
        f"记录 {len(disputes)} 个争议点"
        if disputes
        else "未发现阻断性争议"
    )
    vote_text = "、".join(f"{vote.agent_name}:{vote.vote_label}" for vote in votes[:4])
    return (
        f"{dispute_text}；投票摘要：{vote_text}；"
        f"仲裁结论：{arbitration.action_label}，{arbitration.reason}"
    )


def _score(
    agent_key: str,
    agent_name: str,
    dimensions: dict[str, float],
    rationale: str,
) -> AgentDecisionScore:
    normalized = {key: _ratio(value, default=0.0) for key, value in dimensions.items()}
    overall = sum(normalized.values()) / len(normalized) if normalized else 0.0
    return AgentDecisionScore(
        agent_key=agent_key,
        agent_name=agent_name,
        dimensions=normalized,
        overall_score=round(overall, 4),
        rationale=rationale,
    )


def _vote(
    agent_key: str,
    agent_name: str,
    vote: str,
    reason: str,
    confidence: float,
) -> DecisionVote:
    return DecisionVote(
        agent_key=agent_key,
        agent_name=agent_name,
        vote=vote,  # type: ignore[arg-type]
        vote_label=VOTE_LABELS[vote],
        reason=reason,
        confidence=round(max(0.0, min(confidence, 1.0)), 4),
    )


def _vote_from_score(score: float) -> str:
    if score < 0.55:
        return "revise"
    if score < 0.72:
        return "warning"
    return "approve"


def _review_vote_reason(*, review_status: str, risk_level: str) -> str:
    if review_status.startswith("preview"):
        return "当前为预览检查，只能确认方向，不能直接进入正式学习。"
    if review_status in {"rejected", "failed"} or risk_level == "high":
        return "审核存在高风险或不通过项，需要先修正。"
    if review_status == "warning" or risk_level == "medium":
        return "审核存在中等风险，可展示风险后学习。"
    return "审核未发现阻断项。"


def _rejection_reason(
    request: DecisionRequest,
    *,
    disputes: list[DecisionDispute],
) -> str:
    issue_types = [
        str(issue.get("issue_type") or "")
        for issue in _list(request.audit_result.get("issues"))
        if isinstance(issue, dict)
    ]
    if any("knowledge" in issue for issue in issue_types) or any(
        dispute.topic == "知识依据是否足够" for dispute in disputes
    ):
        return "审核不通过主要与知识依据不足或知识覆盖风险有关。"
    if any("difficulty" in issue for issue in issue_types):
        return "审核不通过主要与课程难度和学习画像不匹配有关。"
    if any("assessment" in issue or "practice" in issue for issue in issue_types):
        return "审核不通过主要与测评覆盖或实操闭环不足有关。"
    if any("personal" in issue or "profile" in issue for issue in issue_types):
        return "审核不通过主要与个性化依据不足有关。"
    return "审核不通过或存在高风险，建议先补齐关键问题后再学习。"


def _profile_match_score(profile: dict[str, Any]) -> float:
    confidence = _ratio(profile.get("confidence"), default=0.68)
    weak_points = _list(profile.get("weaknesses") or profile.get("knowledge_gaps"))
    summary_bonus = 0.08 if profile.get("profile_summary") or profile.get("diagnosis_summary") else 0
    weakness_penalty = min(len(weak_points) * 0.04, 0.16)
    return max(0.45, min(confidence + summary_bonus - weakness_penalty, 0.95))


def _resource_completeness(counts: dict[str, int]) -> float:
    total = counts["total"]
    if total <= 0:
        return 0.0
    return round((counts["full"] + counts["summary"] * 0.35) / total, 4)


def _chapter_traceability(course_generation: dict[str, Any]) -> float:
    chapters = _list(course_generation.get("chapter_contents"))
    if not chapters:
        return 0.0
    referenced = 0
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        if _list(chapter.get("used_chunk_ids")) or _list(chapter.get("knowledge_references")):
            referenced += 1
    return round(referenced / len(chapters), 4)


def _assessment_coverage(assessment: dict[str, Any]) -> dict[str, Any]:
    direct = assessment.get("assessment_coverage")
    if isinstance(direct, dict):
        return direct
    nested = assessment.get("assessment")
    if isinstance(nested, dict) and isinstance(nested.get("assessment_coverage"), dict):
        return nested["assessment_coverage"]
    return {}


def _coverage_ratio(coverage: dict[str, Any]) -> float:
    full = _safe_int(coverage.get("full_chapters"), 0)
    covered = _safe_int(coverage.get("covered_chapters"), 0)
    if full <= 0:
        return 1.0
    return round(max(0.0, min(covered / full, 1.0)), 4)


def _chapter_counts(course_generation: dict[str, Any]) -> dict[str, int]:
    chapters = _list(course_generation.get("chapter_contents"))
    full = 0
    summary = 0
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        if chapter.get("content_type") == "summary":
            summary += 1
        else:
            full += 1
    return {"full": full, "summary": summary, "total": full + summary}


def _issue_control_score(audit: dict[str, Any]) -> float:
    issues = [issue for issue in _list(audit.get("issues")) if isinstance(issue, dict)]
    high = sum(1 for issue in issues if issue.get("severity") == "high")
    medium = sum(1 for issue in issues if issue.get("severity") == "medium")
    return max(0.2, min(1.0 - high * 0.28 - medium * 0.12, 1.0))


def _risk_weight(value: Any) -> float:
    risk = str(value or "").strip().lower()
    if risk == "high":
        return 0.72
    if risk == "medium":
        return 0.38
    return 0.12


def _contains_truthy(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        if value.get(key):
            return True
        return any(_contains_truthy(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_contains_truthy(item, key) for item in value)
    return False


def _extract_json_object(text: str) -> Any:
    cleaned = _strip_code_fences(_strip_think_blocks(text))
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(cleaned[index:])
        except json.JSONDecodeError:
            continue
        return parsed
    raise DecisionAgentError("decision agent output is not valid JSON")


def _strip_think_blocks(text: str) -> str:
    without_closed_blocks = re.sub(
        r"<think\b[^>]*>.*?</think>",
        "",
        str(text or ""),
        flags=re.IGNORECASE | re.DOTALL,
    )
    return re.sub(
        r"<think\b[^>]*>.*",
        "",
        without_closed_blocks,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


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
        raise DecisionAgentError("decision async runner returned no result")
    return result


def _ratio(value: Any, *, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    return round(max(0.0, min(parsed, 1.0)), 4)


def _list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple | set):
        return list(value)
    return []


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
