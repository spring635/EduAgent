from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask
from app.schemas.generation_source import (
    GenerationFailurePublicV1,
    GenerationSourceSummary,
)


CONTRACT_VERSION = "1.0"
CANONICAL_STAGE_CODES = (
    "target_recognition",
    "profile_diagnosis",
    "retrieval",
    "planning",
    "content_generation",
    "assessment",
    "review",
    "decision",
    "correction",
    "completed",
    "failed",
    "cancelled",
)
REQUIRED_LLM_STAGES = (
    "profile_diagnosis",
    "planning",
    "content_generation",
    "assessment",
    "review",
    "decision",
)

_STAGE_ALIASES = {
    "goal_recognition": "target_recognition",
    "target_recognition": "target_recognition",
    "diagnosis": "profile_diagnosis",
    "profile_diagnosis": "profile_diagnosis",
    "retrieval": "retrieval",
    "resource_recommendation": "retrieval",
    "planning": "planning",
    "course_planning": "planning",
    "course_plan": "planning",
    "course_generation": "content_generation",
    "chapter_content_generation": "content_generation",
    "content_generation": "content_generation",
    "practice_test": "assessment",
    "learning_assessment": "assessment",
    "assessment": "assessment",
    "review": "review",
    "quality_audit": "review",
    "decision": "decision",
    "quality_correction": "correction",
    "correction": "correction",
    "voice_output": "completed",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}
_DISPLAY_NAMES = {
    "target_recognition": "目标识别",
    "profile_diagnosis": "画像诊断",
    "retrieval": "知识检索",
    "planning": "课程规划",
    "content_generation": "内容生成",
    "assessment": "练习测评",
    "review": "质量审核",
    "decision": "决策",
    "correction": "质量修正",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}
_TECHNICAL_NAMES = {
    "target_recognition": "TargetRecognitionRules",
    "profile_diagnosis": "ProfileDiagnosisAgent",
    "retrieval": "MarkdownKnowledgeBase",
    "planning": "CoursePlanningAgent",
    "content_generation": "CourseContentAgent",
    "assessment": "AssessmentAgent",
    "review": "QualityAuditAgent",
    "decision": "DecisionAgent",
    "correction": "QualityCorrection",
    "completed": "GenerationFinalizer",
    "failed": "GenerationFailure",
    "cancelled": "GenerationCancellation",
}
_DENIED_KEYS = {
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "headers",
    "request_headers",
    "password",
    "prompt",
    "raw_prompt",
    "system_prompt",
    "raw_response",
    "raw_response_excerpt",
    "llm_raw_response_excerpt",
    "provider_response",
    "response_body",
    "raw_exception",
    "traceback",
    "stack_trace",
    "internal_path",
}
_INTERNAL_PATH_PATTERN = re.compile(
    r"(?:(?<![A-Za-z0-9])[A-Za-z]:[^\s,;\"']+|"
    r"\\\\[^\\\s]+\\|"
    r"(?:^|[\s\"'(=])(?:\.\.?[\\/]|/(?!/)))",
    re.IGNORECASE,
)
_SENSITIVE_VALUE_PATTERN = re.compile(
    r"(bearer\s+[a-z0-9._~+/=-]{8,}|(?:sk|pk)-[a-z0-9_-]{8,}|"
    r"authorization\s*[:=]\s*(?:(?:bearer|basic)\s+)?[a-z0-9._~+/=-]{8,}|"
    r"(?:(?:api|openai|anthropic|deepseek|provider|client)[-_ ]?key|"
    r"access[-_ ]?token|refresh[-_ ]?token|password|secret|"
    r"credential)\s*[:=]\s*[\"']?\S{4,}|"
    r"raw[-_ ]?(?:response|exception)\s*[:=]|"
    r"(?:traceback(?:\s*\([^\r\n]{0,100}\))?|stack\s*trace)\s*[:=\r\n]|"
    r"input_value\s*=)",
    re.IGNORECASE,
)
_SENSITIVE_KEY_PARTS = {
    "authorization",
    "completion",
    "cookie",
    "credential",
    "exception",
    "header",
    "headers",
    "password",
    "payload",
    "prompt",
    "secret",
    "token",
}
_SENSITIVE_KEY_PHRASES = {
    "api_key",
    "anthropic_key",
    "client_key",
    "deepseek_key",
    "error_detail",
    "exception_detail",
    "llm_response",
    "openai_key",
    "private_key",
    "provider_payload",
    "provider_output",
    "provider_response",
    "raw_exception",
    "raw_output",
    "raw_response",
    "request_body",
    "request_payload",
    "response_body",
    "response_excerpt",
}
_PUBLIC_ERROR_CODES = {
    "all_chapter_assessments_failed",
    "all_full_chapter_content_failed",
    "cancelled_by_user",
    "chapter_assessment_failed",
    "chapter_content_failed",
    "decision_missing_required_materials",
    "generation_cancelled",
    "generation_failed",
    "invalid_schema",
    "json_parse_failed",
    "knowledge_insufficient",
    "llm_empty_response",
    "llm_invalid_json",
    "llm_timeout",
    "llm_unavailable",
    "missing_config",
    "model_repair_failed",
    "model_repairs_budget_exceeded",
    "partial_output_incomplete",
    "phase4_rag_quality_rejected",
    "provider_disabled",
    "provider_requests_budget_exceeded",
    "quality_correction_failed",
    "runtime_budget_exceeded",
    "schema_validation_failed",
    "unknown_error",
}
_PUBLIC_QUALITY_REASON_CODES = frozenset(
    {
        "duplicate_core_content",
        "forbidden_evidence_field",
        "incomplete_practice",
        "inconsistent_contract_version",
        "inconsistent_learner_segment",
        "inconsistent_resource_source",
        "missing_assessment",
        "missing_assessment_dimension",
        "missing_common_rag_tag",
        "missing_handout",
        "missing_learning_path",
        "missing_persona_anchor",
        "missing_persona_completion_tag",
        "missing_practice",
        "schema_validation_failed",
    }
)
_PROVIDER_FAILURE_CODES = frozenset(
    {
        "llm_empty_response",
        "llm_timeout",
        "llm_unavailable",
        "missing_config",
        "provider_disabled",
    }
)
_CONTRACT_FAILURE_CODES = frozenset(
    {
        "all_chapter_assessments_failed",
        "chapter_assessment_failed",
        "decision_missing_required_materials",
        "invalid_schema",
        "json_parse_failed",
        "llm_invalid_json",
        "model_repair_failed",
        "model_repairs_budget_exceeded",
        "partial_output_incomplete",
        "schema_validation_failed",
    }
)
_QUALITY_FAILURE_CODES = frozenset(
    {"phase4_rag_quality_rejected", "quality_correction_failed"}
)
_EVIDENCE_FAILURE_CODES = frozenset({"knowledge_insufficient"})
_BUDGET_FAILURE_CODES = frozenset(
    {"provider_requests_budget_exceeded", "runtime_budget_exceeded"}
)
_CANCELLED_FAILURE_CODES = frozenset(
    {"cancelled_by_user", "generation_cancelled"}
)
_RETRYABLE_FAILURE_CODES = frozenset(
    {"llm_timeout", "llm_unavailable"}
)
_SAFE_CONTENT_SOURCES = {
    "real_llm",
    "mixed",
    "rule_fallback",
    "seed",
    "mock",
    "unknown",
}
_PUBLIC_RUNTIME_IDENTIFIER_FORBIDDEN = re.compile(
    r"authorization|credential|exception|header|key|payload|private|prompt|"
    r"request|response|secret|token",
    re.IGNORECASE,
)


def canonical_stage_code(value: Any, *, default: str = "failed") -> str:
    normalized = str(value or "").strip().lower()
    mapped = _STAGE_ALIASES.get(normalized)
    if mapped is not None:
        return mapped
    return default if default in CANONICAL_STAGE_CODES else "failed"


def stage_display_name(stage_code: Any) -> str:
    return _DISPLAY_NAMES[canonical_stage_code(stage_code)]


def sanitize_public_metadata(value: Any) -> Any:
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            normalized_key = _normalized_metadata_key(key)
            if _is_sensitive_metadata_key(normalized_key):
                continue
            clean_item = sanitize_public_metadata(item)
            if clean_item is _OMIT:
                continue
            sanitized[key] = clean_item
        return sanitized
    if isinstance(value, (list, tuple, set)):
        return [
            cleaned
            for item in value
            if (cleaned := sanitize_public_metadata(item)) is not _OMIT
        ]
    if isinstance(value, str):
        text = value.strip()
        parsed = _parse_json_container(text)
        if parsed is not _NOT_JSON:
            cleaned = sanitize_public_metadata(parsed)
            if cleaned is _OMIT or cleaned != parsed:
                return _OMIT
        if _INTERNAL_PATH_PATTERN.search(text) or _SENSITIVE_VALUE_PATTERN.search(text):
            return _OMIT
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


class _Omit:
    pass


_OMIT = _Omit()


class _NotJson:
    pass


_NOT_JSON = _NotJson()


def _parse_json_container(value: str) -> Any:
    if not value or value[0] not in "[{" or value[-1] not in "]}":
        return _NOT_JSON
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return _NOT_JSON
    return parsed if isinstance(parsed, (dict, list)) else _NOT_JSON


def _normalized_metadata_key(value: str) -> str:
    with_boundaries = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value.strip())
    return re.sub(r"[^a-z0-9]+", "_", with_boundaries.lower()).strip("_")


def _is_sensitive_metadata_key(normalized_key: str) -> bool:
    if normalized_key in _DENIED_KEYS:
        return True
    parts = {part for part in normalized_key.split("_") if part}
    if parts & _SENSITIVE_KEY_PARTS:
        return True
    return any(
        phrase == normalized_key
        or normalized_key.startswith(f"{phrase}_")
        or normalized_key.endswith(f"_{phrase}")
        or f"_{phrase}_" in normalized_key
        for phrase in _SENSITIVE_KEY_PHRASES
    )


def update_task_meta(task: Any, metadata: Mapping[str, Any]) -> dict[str, Any]:
    options = dict(task.generation_options or {})
    existing = options.get("_task_meta")
    merged = dict(existing) if isinstance(existing, Mapping) else {}
    merged.update(dict(metadata))
    merged["contract_version"] = CONTRACT_VERSION
    options["_task_meta"] = merged
    task.generation_options = options
    return merged


def update_agent_meta(log: Any, metadata: Mapping[str, Any]) -> dict[str, Any]:
    output = dict(log.output_data or {})
    existing = output.get("_agent_meta")
    merged = dict(existing) if isinstance(existing, Mapping) else {}
    merged.update(dict(metadata))
    merged["contract_version"] = CONTRACT_VERSION
    output["_agent_meta"] = merged
    log.output_data = output
    return merged


def validate_generation_source_summary_for_write(
    value: GenerationSourceSummary | Mapping[str, Any],
) -> dict[str, Any]:
    return GenerationSourceSummary.model_validate(value).model_dump(mode="json")


def build_generation_source_summary(
    *,
    stage_records: Iterable[Mapping[str, Any]],
    profile_source: str = "unknown",
    current_stage: str = "target_recognition",
    execution_mode: str = "live",
    output_complete: bool = False,
    profile_seed_family: str | None = None,
    profile_seed_key: str | None = None,
    profile_seed_version: str | None = None,
    origin_task_id: int | None = None,
    origin_source: str | None = None,
    origin_content_sha256: str | None = None,
    metrics_status: str = "not_measured",
    error_code: str | None = None,
    recoverable: bool = False,
    resource_contract_version: str | None = None,
    quality_gate_version: str | None = None,
) -> dict[str, Any]:
    normalized_mode = _execution_mode(execution_mode)
    normalized_origin_task_id = _optional_int(origin_task_id)
    normalized_origin_source = _safe_content_source(origin_source)
    normalized_origin_hash = _safe_content_sha256(origin_content_sha256)
    records: dict[str, dict[str, Any]] = {}
    for raw_record in stage_records:
        record = _normalize_stage_record(raw_record, default_mode=normalized_mode)
        previous = records.get(record["stage_code"])
        if previous is not None:
            record = _merge_stage_telemetry(previous, record)
        records[record["stage_code"]] = record

    contributing = [
        item for item in records.values() if item["contributes_to_result"]
    ]
    fallback_records = [item for item in records.values() if item["fallback_used"]]
    fallback_reasons = _unique_strings(
        item.get("fallback_reason") for item in fallback_records
    )
    seed_records = [item for item in contributing if item["source"] == "seed"]
    synthetic_trace = any(item["synthetic_trace"] for item in records.values())
    final_complete = _strict_bool(output_complete) and all(
        item["output_complete"]
        and not (
            item["source"] in {"llm", "deterministic"}
            and item["partial_output"]
            and not item["partial_recovered"]
        )
        for item in contributing
    )
    if normalized_mode == "live":
        final_complete = final_complete and all(
            records.get(stage) is not None
            and records[stage]["contributes_to_result"] is True
            and records[stage]["output_complete"] is True
            for stage in REQUIRED_LLM_STAGES
        )

    content_source = _aggregate_content_source(
        records=records,
        contributing=contributing,
        execution_mode=normalized_mode,
        output_complete=final_complete,
        synthetic_trace=synthetic_trace,
        origin_task_id=normalized_origin_task_id,
        origin_source=normalized_origin_source,
        origin_content_sha256=normalized_origin_hash,
    )
    seed_involved = bool(seed_records) or content_source == "seed"
    seed_family = _first_string(item.get("seed_family") for item in seed_records)
    seed_key = _first_string(item.get("seed_key") for item in seed_records)
    seed_version = _first_string(item.get("seed_version") for item in seed_records)
    providers = _unique_strings(item.get("provider") for item in records.values())
    models = _unique_strings(item.get("model") for item in records.values())
    partial_output = any(item["partial_output"] for item in records.values())
    partial_recovered = partial_output and final_complete and any(
        item["partial_recovered"] for item in records.values()
    )
    source_notice = None
    if seed_involved:
        source_notice = "最终课程包含 Seed 演示内容"
        if seed_version:
            source_notice = f"{source_notice}（{seed_version}）"

    summary = GenerationSourceSummary(
        contract_version=CONTRACT_VERSION,
        content_source=content_source,
        execution_mode=normalized_mode,
        profile_source=_profile_source(profile_source),
        profile_seed_family=profile_seed_family,
        profile_seed_key=profile_seed_key,
        profile_seed_version=profile_seed_version,
        required_llm_stages=list(REQUIRED_LLM_STAGES),
        current_stage=canonical_stage_code(current_stage),
        source_breakdown=records,
        fallback_used=bool(fallback_records),
        fallback_stages=[item["stage_code"] for item in fallback_records],
        fallback_reason=fallback_reasons[0] if fallback_reasons else None,
        fallback_reasons=fallback_reasons,
        provider=providers[0] if len(providers) == 1 else None,
        model=models[0] if len(models) == 1 else None,
        attempt_count=sum(item["attempt_count"] for item in records.values()),
        retry_count=sum(item["retry_count"] for item in records.values()),
        repair_count=sum(item["repair_count"] for item in records.values()),
        partial_output=partial_output,
        partial_recovered=partial_recovered,
        output_complete=final_complete,
        seed_involved=seed_involved,
        seed_family=seed_family,
        seed_key=seed_key,
        seed_version=seed_version,
        source_notice=source_notice,
        metrics_status=_metrics_status(metrics_status),
        synthetic_trace=synthetic_trace,
        origin_task_id=normalized_origin_task_id,
        origin_source=normalized_origin_source,
        origin_content_sha256=normalized_origin_hash,
        error_code=_safe_public_code(
            error_code,
            default="generation_failed" if error_code else None,
        ),
        recoverable=_strict_bool(recoverable),
        resource_contract_version=resource_contract_version,
        quality_gate_version=quality_gate_version,
    ).model_dump()
    return sanitize_public_metadata(summary)


def normalize_generation_source_summary(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    clean = sanitize_public_metadata(dict(value))
    if not isinstance(clean, dict):
        clean = {}
    if clean.get("contract_version") != CONTRACT_VERSION:
        return build_generation_source_summary(
            stage_records=[],
            profile_source="unknown",
            current_stage=canonical_stage_code(
                clean.get("current_stage"), default="target_recognition"
            ),
            execution_mode="live",
            output_complete=False,
            error_code=_safe_public_code(
                clean.get("error_code"),
                default="generation_failed" if clean.get("error_code") else None,
            ),
            recoverable=_strict_bool(clean.get("recoverable")),
        )
    clean["contract_version"] = CONTRACT_VERSION
    clean["required_llm_stages"] = list(REQUIRED_LLM_STAGES)
    clean["current_stage"] = canonical_stage_code(
        clean.get("current_stage"), default="target_recognition"
    )
    breakdown = clean.get("source_breakdown")
    normalized_breakdown: dict[str, Any] = {}
    if isinstance(breakdown, Mapping):
        for stage, record in breakdown.items():
            if isinstance(record, Mapping):
                normalized = _normalize_stage_record(record, stage_code=stage)
                normalized_breakdown[normalized["stage_code"]] = normalized
    return build_generation_source_summary(
        stage_records=normalized_breakdown.values(),
        profile_source=str(clean.get("profile_source") or "unknown"),
        current_stage=str(clean.get("current_stage") or "target_recognition"),
        execution_mode=str(clean.get("execution_mode") or "live"),
        output_complete=_strict_bool(clean.get("output_complete")),
        profile_seed_family=_optional_string(clean.get("profile_seed_family")),
        profile_seed_key=_optional_string(clean.get("profile_seed_key")),
        profile_seed_version=_optional_string(clean.get("profile_seed_version")),
        origin_task_id=_optional_int(clean.get("origin_task_id")),
        origin_source=_optional_string(clean.get("origin_source")),
        origin_content_sha256=_safe_content_sha256(clean.get("origin_content_sha256")),
        metrics_status=str(clean.get("metrics_status") or "not_measured"),
        resource_contract_version=(
            "phase4.rag.v1"
            if clean.get("resource_contract_version") == "phase4.rag.v1"
            else None
        ),
        quality_gate_version=(
            "phase4.rag.quality.v1"
            if clean.get("quality_gate_version") == "phase4.rag.quality.v1"
            else None
        ),
        error_code=_safe_public_code(
            clean.get("error_code"),
            default="generation_failed" if clean.get("error_code") else None,
        ),
        recoverable=_strict_bool(clean.get("recoverable")),
    )


def generation_source_for_task(
    db: Session,
    task: GenerationTask,
    *,
    output_complete: bool | None = None,
) -> dict[str, Any]:
    options = task.generation_options if isinstance(task.generation_options, dict) else {}
    stored = options.get("_task_meta")
    logs = db.scalars(
        select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
    ).all()
    if (
        output_complete is None
        and isinstance(stored, Mapping)
        and stored.get("contract_version") == CONTRACT_VERSION
        and stored.get("content_source")
    ):
        summary = normalize_generation_source_summary(stored)
        failure = generation_failure_for_task(
            task,
            logs=logs,
            fallback_used=bool(summary.get("fallback_used")),
        )
        return _synchronize_source_failure(summary, failure)

    records = [_stage_record_from_log(log) for log in logs]
    stored_meta = (
        stored
        if isinstance(stored, Mapping)
        and stored.get("contract_version") == CONTRACT_VERSION
        else {}
    )
    status_stage = task.status if task.status in {"completed", "failed", "cancelled"} else task.current_stage
    summary = build_generation_source_summary(
        stage_records=records,
        profile_source=str(
            stored_meta.get("profile_source")
            or ("diagnosed" if any(item["stage_code"] == "profile_diagnosis" for item in records) else "unknown")
        ),
        current_stage=str(status_stage or "target_recognition"),
        execution_mode=str(stored_meta.get("execution_mode") or "live"),
        output_complete=(
            task.status == "completed" and task.result_course_id is not None
            if output_complete is None
            else bool(output_complete)
        ),
        profile_seed_family=_optional_string(stored_meta.get("profile_seed_family")),
        profile_seed_key=_optional_string(stored_meta.get("profile_seed_key")),
        profile_seed_version=_optional_string(stored_meta.get("profile_seed_version")),
        origin_task_id=_optional_int(stored_meta.get("origin_task_id")),
        origin_source=_optional_string(stored_meta.get("origin_source")),
        origin_content_sha256=_optional_string(
            stored_meta.get("origin_content_sha256")
        ),
        metrics_status=str(stored_meta.get("metrics_status") or "not_measured"),
        resource_contract_version=(
            "phase4.rag.v1"
            if stored_meta.get("resource_contract_version") == "phase4.rag.v1"
            else None
        ),
        quality_gate_version=(
            "phase4.rag.quality.v1"
            if stored_meta.get("quality_gate_version")
            == "phase4.rag.quality.v1"
            else None
        ),
        error_code=None,
        recoverable=False,
    )
    failure = generation_failure_for_task(
        task,
        logs=logs,
        fallback_used=bool(summary.get("fallback_used")),
    )
    return _synchronize_source_failure(summary, failure)


def generation_failure_for_task(
    task: GenerationTask,
    *,
    logs: Iterable[AgentLog] | None = None,
    fallback_used: bool = False,
) -> dict[str, Any] | None:
    """Return a public, code-only receipt for a failed or cancelled task.

    The task's persisted error text is treated as an untrusted internal value:
    only a fixed allowlist can become a public reason.  Detailed validation
    observations deliberately stay out of this DTO.
    """

    if task.status not in {"failed", "cancelled"}:
        return None
    log_items = list(logs or [])
    reason_code = _safe_error_code(task.error_message, task.status)
    if reason_code is None:
        reason_code = _failure_reason_from_logs(log_items, status=task.status)
    if reason_code not in _PUBLIC_ERROR_CODES or reason_code == "unknown_error":
        reason_code = "generation_failed"
    if task.status == "cancelled":
        reason_code = "cancelled_by_user"

    observability = _failure_observability(log_items)
    stage_code = _failure_stage_code(
        task,
        logs=log_items,
        reason_code=reason_code,
        observability=observability,
    )
    category = _failure_category(reason_code)
    retryable = reason_code in _RETRYABLE_FAILURE_CODES
    recommended_action = _failure_recommended_action(
        category=category,
        retryable=retryable,
    )
    result = GenerationFailurePublicV1(
        category=category,
        stage_code=stage_code,
        reason_code=reason_code,
        retryable=retryable,
        recommended_action=recommended_action,
        fallback_used=bool(fallback_used),
        quality_reason_codes=observability["quality_reason_codes"],
        rollback_completed=observability["rollback_completed"],
        artifacts_persisted=task.result_course_id is not None,
    )
    return result.model_dump(mode="json")


def _synchronize_source_failure(
    summary: Mapping[str, Any],
    failure: Mapping[str, Any] | None,
) -> dict[str, Any]:
    synchronized = dict(summary)
    if failure is None:
        synchronized["error_code"] = None
        synchronized["recoverable"] = False
    else:
        synchronized["error_code"] = failure["reason_code"]
        synchronized["recoverable"] = failure["retryable"]
    return sanitize_public_metadata(
        GenerationSourceSummary.model_validate(synchronized).model_dump(mode="json")
    )


def _failure_reason_from_logs(
    logs: Iterable[AgentLog],
    *,
    status: str,
) -> str:
    if status == "cancelled":
        return "cancelled_by_user"
    for log in reversed(list(logs)):
        candidates: list[Any] = [log.error_message]
        output = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = output.get("_agent_meta") if isinstance(output, Mapping) else None
        if isinstance(meta, Mapping):
            candidates.append(meta.get("error_message"))
        for candidate in candidates:
            safe = _safe_public_code(candidate)
            if safe and safe != "unknown_error":
                return safe
    return "generation_failed"


def _failure_observability(logs: Iterable[AgentLog]) -> dict[str, Any]:
    quality_reason_codes: list[str] = []
    rollback_completed = False
    for log in reversed(list(logs)):
        output = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = output.get("_agent_meta") if isinstance(output, Mapping) else None
        if not isinstance(meta, Mapping):
            continue
        candidates: list[Mapping[str, Any]] = [meta]
        validation = meta.get("validation_observability")
        if isinstance(validation, Mapping):
            candidates.append(validation)
            quality = validation.get("quality")
            if isinstance(quality, Mapping):
                candidates.append(quality)
            quality_gate = validation.get("quality_gate_observability")
            if isinstance(quality_gate, Mapping):
                candidates.append(quality_gate)
        quality = meta.get("quality_observability")
        if isinstance(quality, Mapping):
            candidates.append(quality)
        for candidate in candidates:
            rollback_completed = rollback_completed or candidate.get(
                "rollback_completed"
            ) is True
            for key in ("quality_reason_codes", "error_codes"):
                values = candidate.get(key)
                if not isinstance(values, list):
                    continue
                for value in values:
                    if (
                        isinstance(value, str)
                        and value in _PUBLIC_QUALITY_REASON_CODES
                        and value not in quality_reason_codes
                    ):
                        quality_reason_codes.append(value)
    return {
        "quality_reason_codes": quality_reason_codes[:16],
        "rollback_completed": rollback_completed,
    }


def _failure_stage_code(
    task: GenerationTask,
    *,
    logs: Iterable[AgentLog],
    reason_code: str,
    observability: Mapping[str, Any],
) -> str:
    if reason_code == "phase4_rag_quality_rejected":
        return "quality_gate"
    if reason_code == "decision_missing_required_materials":
        return "decision"
    if task.status == "cancelled":
        return "cancelled"
    if observability.get("quality_reason_codes"):
        return "quality_gate"
    for log in reversed(list(logs)):
        if log.status not in {"failed", "cancelled"}:
            continue
        output = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = output.get("_agent_meta") if isinstance(output, Mapping) else None
        raw_stage = (
            meta.get("stage_code")
            if isinstance(meta, Mapping)
            else log.agent_key
        )
        stage = _public_failure_stage(raw_stage)
        if stage not in {"failed", "unknown"}:
            return stage
    return _public_failure_stage(task.current_stage)


def _public_failure_stage(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"package_build", "quality_gate", "persistence"}:
        return normalized
    if normalized in {
        "phase4_package_build",
        "phase4_rag_package_build",
        "phase4_rag_package_build_complete",
    }:
        return "package_build"
    if normalized in {
        "phase4_quality_gate_evaluate",
        "phase4_rag_quality_gate",
        "phase4_rag_quality_rejected",
    }:
        return "quality_gate"
    if normalized in {
        "phase4_package_persist",
        "phase4_rag_package_persist",
    }:
        return "persistence"
    stage = canonical_stage_code(normalized, default="unknown")
    return stage if stage in CANONICAL_STAGE_CODES else "unknown"


def _failure_category(reason_code: str) -> str:
    if reason_code in _PROVIDER_FAILURE_CODES:
        return "provider"
    if reason_code in _CONTRACT_FAILURE_CODES:
        return "contract"
    if reason_code in _QUALITY_FAILURE_CODES:
        return "quality"
    if reason_code in _EVIDENCE_FAILURE_CODES:
        return "evidence"
    if reason_code in _BUDGET_FAILURE_CODES:
        return "budget"
    if reason_code in _CANCELLED_FAILURE_CODES:
        return "cancelled"
    return "internal"


def _failure_recommended_action(*, category: str, retryable: bool) -> str:
    if retryable:
        return "retry_later"
    if category in {"contract", "budget"}:
        return "edit_goal"
    if category == "evidence":
        return "review_sources"
    if category == "cancelled":
        return "none"
    return "contact_admin"


def generation_source_for_course(db: Session, course: Course) -> dict[str, Any]:
    if course.generation_task_id is None:
        return build_generation_source_summary(
            stage_records=[],
            current_stage="completed" if course.status == "published" else "target_recognition",
            output_complete=False,
        )
    task = db.get(GenerationTask, course.generation_task_id)
    if task is None:
        return build_generation_source_summary(
            stage_records=[],
            current_stage="completed",
            output_complete=False,
        )
    return generation_source_for_task(db, task)


def _normalize_stage_record(
    raw: Mapping[str, Any],
    *,
    stage_code: Any | None = None,
    default_mode: str = "live",
) -> dict[str, Any]:
    canonical = canonical_stage_code(
        stage_code if stage_code is not None else raw.get("stage_code") or raw.get("agent_key")
    )
    source = _stage_source(raw.get("source") or raw.get("content_source"))
    fallback_used = _strict_bool(raw.get("fallback_used")) or source == "rule_fallback"
    if fallback_used:
        source = "rule_fallback"
    execution_mode = _execution_mode(
        raw.get("execution_mode")
        if raw.get("execution_mode") is not None
        else default_mode
    )
    is_reused = execution_mode == "reused"
    attempt_count = _nonnegative_int(raw.get("attempt_count"))
    return {
        "stage_code": canonical,
        "agent_name": _TECHNICAL_NAMES[canonical],
        "display_name": _DISPLAY_NAMES[canonical],
        "source": source,
        "execution_mode": execution_mode,
        "provider": _safe_runtime_identifier(
            raw.get("provider") or raw.get("model_provider")
        ),
        "model": _safe_runtime_identifier(raw.get("model") or raw.get("model_name")),
        "attempt_count": attempt_count,
        "final_attempt_count": (
            _nonnegative_int(raw.get("final_attempt_count"))
            if "final_attempt_count" in raw
            else attempt_count
        ),
        "retry_count": _nonnegative_int(raw.get("retry_count")),
        "repair_count": _nonnegative_int(raw.get("repair_count")),
        "fallback_used": fallback_used,
        "fallback_reason": _safe_public_code(
            raw.get("fallback_reason"),
            default="unknown_error" if fallback_used else None,
        ),
        "partial_output": _strict_bool(raw.get("partial_output")),
        "partial_recovered": _strict_bool(raw.get("partial_recovered")),
        "output_complete": _strict_bool(raw.get("output_complete")),
        "contributes_to_result": _strict_bool(
            raw.get("contributes_to_result", raw.get("contributes_content", False))
        ),
        "synthetic_trace": _strict_bool(raw.get("synthetic_trace")),
        "seed_family": _optional_string(raw.get("seed_family")),
        "seed_key": _optional_string(raw.get("seed_key")),
        "seed_version": _optional_string(raw.get("seed_version")),
        "origin_task_id": (
            _optional_int(raw.get("origin_task_id")) if is_reused else None
        ),
        "origin_source": (
            _safe_content_source(raw.get("origin_source")) if is_reused else None
        ),
        "origin_content_sha256": (
            _safe_content_sha256(raw.get("origin_content_sha256"))
            if is_reused
            else None
        ),
        "error_code": _safe_public_code(
            raw.get("error_code"),
            default="generation_failed" if raw.get("error_code") else None,
        ),
    }


def _stage_record_from_log(log: AgentLog) -> dict[str, Any]:
    output = log.output_data if isinstance(log.output_data, dict) else {}
    meta = output.get("_agent_meta")
    if not isinstance(meta, Mapping):
        meta = {}
    stage_code = canonical_stage_code(meta.get("stage_code") or log.agent_key)
    if meta.get("contract_version") != CONTRACT_VERSION:
        return _normalize_stage_record(
            {
                "stage_code": stage_code,
                "source": "unknown",
                "execution_mode": "deterministic",
                "output_complete": False,
                "contributes_to_result": stage_code in REQUIRED_LLM_STAGES,
                "error_code": (
                    "generation_failed" if log.status == "failed" else None
                ),
            }
        )
    source = meta.get("source")
    if not source:
        source = "rule_fallback" if log.status == "fallback" else "unknown"
    return _normalize_stage_record(
        {
            **dict(meta),
            "stage_code": stage_code,
            "agent_name": meta.get("agent_name") or log.agent_name,
            "display_name": meta.get("display_name") or _DISPLAY_NAMES[stage_code],
            "source": source,
            "fallback_used": _strict_bool(meta.get("fallback_used"))
            or log.status == "fallback",
            "fallback_reason": meta.get("fallback_reason"),
            "output_complete": meta.get(
                "output_complete", log.status in {"success", "fallback"}
            ),
            "contributes_to_result": meta.get(
                "contributes_to_result", stage_code in REQUIRED_LLM_STAGES
            ),
            "error_code": meta.get("error_code")
            or ("stage_failed" if log.status == "failed" else None),
        }
    )


def _merge_stage_telemetry(
    previous: Mapping[str, Any],
    current: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(current)
    merged["attempt_count"] = _nonnegative_int(previous.get("attempt_count")) + current[
        "attempt_count"
    ]
    merged["retry_count"] = _nonnegative_int(previous.get("retry_count")) + current[
        "retry_count"
    ]
    merged["repair_count"] = _nonnegative_int(previous.get("repair_count")) + current[
        "repair_count"
    ]
    previous_partial = previous.get("partial_output") is True
    merged["partial_output"] = previous_partial or current["partial_output"]
    merged["partial_recovered"] = current["output_complete"] and (
        previous_partial
        or previous.get("partial_recovered") is True
        or current["partial_recovered"]
    )
    merged["synthetic_trace"] = (
        previous.get("synthetic_trace") is True or current["synthetic_trace"]
    )
    return merged


def _aggregate_content_source(
    *,
    records: Mapping[str, Mapping[str, Any]],
    contributing: list[Mapping[str, Any]],
    execution_mode: str,
    output_complete: bool,
    synthetic_trace: bool,
    origin_task_id: int | None,
    origin_source: str | None,
    origin_content_sha256: str | None,
) -> str:
    if execution_mode == "test_double":
        return "mock"
    if execution_mode == "seed_fixture":
        return "seed"
    if not output_complete:
        return "unknown"
    if execution_mode == "reused":
        if (
            origin_task_id is not None
            and origin_content_sha256
            and origin_source in _SAFE_CONTENT_SOURCES - {"mixed", "unknown"}
        ):
            return str(origin_source)
        return "unknown"
    required_records = [records.get(stage) for stage in REQUIRED_LLM_STAGES]
    if all(
        record is not None
        and record.get("contributes_to_result") is True
        and _has_live_llm_evidence(record)
        for record in required_records
    ) and not synthetic_trace:
        if all(
            item["source"] == "deterministic"
            or _has_live_llm_evidence(item)
            for item in contributing
        ):
            return "real_llm"

    if any(item["source"] == "unknown" for item in contributing):
        return "unknown"

    normalized_sources = {
        str(item["source"])
        for item in contributing
        if item["source"] not in {"deterministic", "unknown"}
    }
    if not normalized_sources:
        return "unknown"
    mapped = {_content_source_for_stage_source(item) for item in normalized_sources}
    mapped.discard("unknown")
    if len(mapped) > 1:
        return "mixed"
    only_source = next(iter(mapped), "unknown")
    return "unknown" if only_source == "real_llm" else only_source


def _has_live_llm_evidence(record: Mapping[str, Any]) -> bool:
    return (
        record.get("source") == "llm"
        and record.get("execution_mode") == "live"
        and _nonnegative_int(record.get("final_attempt_count")) > 0
        and bool(record.get("provider"))
        and bool(record.get("model"))
        and record.get("fallback_used") is False
        and record.get("output_complete") is True
        and record.get("synthetic_trace") is not True
    )


def _content_source_for_stage_source(source: str) -> str:
    return {
        "llm": "real_llm",
        "rule_fallback": "rule_fallback",
        "seed": "seed",
        "mock": "mock",
    }.get(source, "unknown")


def _stage_source(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"llm", "real_llm"}:
        return "llm"
    if normalized in {"deterministic"}:
        return "deterministic"
    if normalized in {"fallback", "rule", "rules", "rule_context", "rule_fallback"}:
        return "rule_fallback"
    if normalized in {"seed", "seed_fixture"}:
        return "seed"
    if normalized in {"mock", "mocked", "test_double", "local-simulated"}:
        return "mock"
    return "unknown"


def _execution_mode(value: Any) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "live"
    normalized = str(value).strip().lower()
    return (
        normalized
        if normalized in {"live", "seed_fixture", "test_double", "reused", "deterministic"}
        else "deterministic"
    )


def _profile_source(value: Any) -> str:
    normalized = str(value or "unknown").strip().lower()
    return normalized if normalized in {"questionnaire", "diagnosed", "seed"} else "unknown"


def _metrics_status(value: Any) -> str:
    normalized = str(value or "not_measured").strip().lower()
    return normalized if normalized in {"measured", "not_measured", "unavailable"} else "unavailable"


def _unique_strings(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = _optional_string(value)
        if text and text not in result:
            result.append(text)
    return result


def _first_string(values: Iterable[Any]) -> str | None:
    return next((item for item in (_optional_string(value) for value in values) if item), None)


def _optional_string(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _safe_content_source(value: Any) -> str | None:
    text = _optional_string(value)
    if text is None:
        return None
    normalized = text.lower()
    return normalized if normalized in _SAFE_CONTENT_SOURCES else None


def _safe_runtime_identifier(value: Any) -> str | None:
    text = _optional_string(value)
    if text is None:
        return None
    if (
        "://" in text
        or _INTERNAL_PATH_PATTERN.search(text)
        or _SENSITIVE_VALUE_PATTERN.search(text)
    ):
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", text):
        return None
    return None if _PUBLIC_RUNTIME_IDENTIFIER_FORBIDDEN.search(text) else text


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _nonnegative_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _safe_error_code(error_message: str | None, status: str) -> str | None:
    if not error_message:
        return None
    if status == "cancelled":
        return "cancelled_by_user"
    if error_message in _PUBLIC_ERROR_CODES:
        return error_message
    return "generation_failed"


def _strict_bool(value: Any) -> bool:
    return value if isinstance(value, bool) else False


def _safe_content_sha256(value: Any) -> str | None:
    text = _optional_string(value)
    if text is None or not re.fullmatch(r"[0-9a-fA-F]{64}", text):
        return None
    return text.lower()


def _safe_public_code(value: Any, *, default: str | None = None) -> str | None:
    text = _optional_string(value)
    return text if text in _PUBLIC_ERROR_CODES else default
