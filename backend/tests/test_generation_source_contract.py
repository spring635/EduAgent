from importlib import import_module
from types import SimpleNamespace

import pytest
from pydantic import ValidationError


CONTRACT_KEYS = {
    "contract_version",
    "content_source",
    "execution_mode",
    "profile_source",
    "profile_seed_family",
    "profile_seed_key",
    "profile_seed_version",
    "current_stage",
    "required_llm_stages",
    "source_breakdown",
    "fallback_used",
    "fallback_stages",
    "fallback_reason",
    "fallback_reasons",
    "provider",
    "model",
    "attempt_count",
    "retry_count",
    "repair_count",
    "partial_output",
    "partial_recovered",
    "output_complete",
    "seed_involved",
    "seed_family",
    "seed_key",
    "seed_version",
    "source_notice",
    "metrics_status",
    "synthetic_trace",
    "origin_task_id",
    "origin_source",
    "origin_content_sha256",
    "error_code",
    "recoverable",
    "resource_contract_version",
    "quality_gate_version",
}


def test_terminal_failure_receipt_is_code_only_and_synchronizes_legacy_fields():
    service = _source_service()
    task = SimpleNamespace(
        status="failed",
        error_message="phase4_rag_quality_rejected",
        current_stage="failed",
        result_course_id=None,
    )
    logs = [
        SimpleNamespace(
            status="failed",
            error_message="phase4_rag_quality_rejected",
            agent_key="failed",
            output_data={
                "_agent_meta": {
                    "stage_code": "failed",
                    "validation_observability": {
                        "rollback_completed": True,
                        "quality_gate_observability": {
                            "error_codes": [
                                "missing_assessment_dimension",
                                "not_a_public_quality_reason",
                            ],
                            "raw_response": "must never become public",
                        },
                    },
                }
            },
        )
    ]

    receipt = service.generation_failure_for_task(
        task,
        logs=logs,
        fallback_used=True,
    )
    source = service._synchronize_source_failure(
        service.build_generation_source_summary(stage_records=[]),
        receipt,
    )

    assert receipt == {
        "contract_version": "generation.failure.v1",
        "category": "quality",
        "stage_code": "quality_gate",
        "reason_code": "phase4_rag_quality_rejected",
        "retryable": False,
        "recommended_action": "contact_admin",
        "fallback_used": True,
        "quality_reason_codes": ["missing_assessment_dimension"],
        "rollback_completed": True,
        "artifacts_persisted": False,
    }
    assert source["error_code"] == receipt["reason_code"]
    assert source["recoverable"] is receipt["retryable"]
    assert "raw_response" not in str(receipt)


def test_unknown_terminal_error_is_internal_generation_failed_without_retry():
    service = _source_service()
    task = SimpleNamespace(
        status="failed",
        error_message="Provider answer: private output value",
        current_stage="practice_test",
        result_course_id=None,
    )

    receipt = service.generation_failure_for_task(task, logs=[])

    assert receipt is not None
    assert receipt["category"] == "internal"
    assert receipt["reason_code"] == "generation_failed"
    assert receipt["stage_code"] == "assessment"
    assert receipt["retryable"] is False
    assert receipt["recommended_action"] == "contact_admin"


def test_phase4_resource_and_quality_versions_round_trip():
    service = _source_service()
    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="seed_fixture",
        output_complete=True,
        resource_contract_version="phase4.rag.v1",
        quality_gate_version="phase4.rag.quality.v1",
    )

    assert summary["resource_contract_version"] == "phase4.rag.v1"
    assert summary["quality_gate_version"] == "phase4.rag.quality.v1"
    assert service.normalize_generation_source_summary(summary) == summary


@pytest.mark.parametrize(
    ("field", "invalid_version"),
    [
        ("resource_contract_version", "phase4.rag.v2"),
        ("quality_gate_version", "phase4.rag.quality.v2"),
    ],
)
def test_phase4_versions_are_pydantic_validated_before_source_write(
    field: str,
    invalid_version: str,
):
    service = _source_service()
    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="test_double",
        output_complete=True,
        resource_contract_version="phase4.rag.v1",
        quality_gate_version="phase4.rag.quality.v1",
    )
    summary[field] = invalid_version

    with pytest.raises(ValidationError):
        service.validate_generation_source_summary_for_write(summary)


def _source_service():
    return import_module("app.services.generation_source_service")


def _real_llm_records() -> list[dict[str, object]]:
    service = _source_service()
    records: list[dict[str, object]] = [
        {
            "stage_code": "target_recognition",
            "source": "deterministic",
            "contributes_to_result": False,
            "output_complete": True,
        },
        {
            "stage_code": "retrieval",
            "source": "deterministic",
            "contributes_to_result": False,
            "output_complete": True,
        },
    ]
    for stage_code in service.REQUIRED_LLM_STAGES:
        records.append(
            {
                "stage_code": stage_code,
                "source": "llm",
                "contributes_to_result": True,
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "output_complete": True,
            }
        )
    return records


def test_canonical_stage_registry_maps_internal_names_once():
    service = _source_service()

    assert service.CANONICAL_STAGE_CODES == (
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
    assert service.REQUIRED_LLM_STAGES == (
        "profile_diagnosis",
        "planning",
        "content_generation",
        "assessment",
        "review",
        "decision",
    )
    assert service.canonical_stage_code("diagnosis") == "profile_diagnosis"
    assert service.canonical_stage_code("course_generation") == "content_generation"
    assert service.canonical_stage_code("practice_test") == "assessment"
    assert service.canonical_stage_code("quality_correction") == "correction"


def test_real_llm_aggregation_ignores_deterministic_stage_sources():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        profile_source="seed",
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert CONTRACT_KEYS <= summary.keys()
    assert summary["content_source"] == "real_llm"
    assert summary["profile_source"] == "seed"
    assert summary["fallback_used"] is False
    assert summary["fallback_stages"] == []
    assert summary["attempt_count"] == len(service.REQUIRED_LLM_STAGES)
    assert summary["required_llm_stages"] == list(service.REQUIRED_LLM_STAGES)
    assert set(summary["source_breakdown"]) >= {
        "target_recognition",
        "retrieval",
        *service.REQUIRED_LLM_STAGES,
    }


def test_required_llm_stage_must_contribute_to_aggregate_as_real_llm():
    service = _source_service()
    records = _real_llm_records()
    for record in records:
        if record["stage_code"] in service.REQUIRED_LLM_STAGES:
            record["contributes_to_result"] = False

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"
    assert summary["output_complete"] is False


@pytest.mark.parametrize(
    "stage_patch",
    [
        {"attempt_count": 0, "provider": None, "model": None},
        {"attempt_count": True},
        {"execution_mode": "test_double"},
        {"execution_mode": "test-double"},
        {"output_complete": "false", "contributes_to_result": "false"},
    ],
)
def test_required_llm_stage_needs_live_provider_request_evidence(stage_patch):
    service = _source_service()
    records = _real_llm_records()
    for record in records:
        if record["stage_code"] in service.REQUIRED_LLM_STAGES:
            record.update(stage_patch)

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"


def test_required_llm_stage_with_fallback_cannot_aggregate_as_real_llm():
    service = _source_service()
    records = _real_llm_records()
    planning = next(item for item in records if item["stage_code"] == "planning")
    planning.update(
        fallback_used=True,
        fallback_reason="llm_timeout",
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] != "real_llm"
    assert summary["fallback_used"] is True
    assert summary["fallback_stages"] == ["planning"]


def test_noncontributing_incomplete_attempts_keep_telemetry_without_blocking_final_output():
    service = _source_service()
    records = _real_llm_records()
    records.append(
        {
            "stage_code": "correction",
            "source": "deterministic",
            "contributes_to_result": False,
            "attempt_count": 1,
            "partial_output": True,
            "partial_recovered": False,
            "output_complete": False,
        }
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        profile_source="questionnaire",
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "real_llm"
    assert summary["attempt_count"] == len(service.REQUIRED_LLM_STAGES) + 1
    assert summary["partial_output"] is True
    assert summary["partial_recovered"] is False
    assert summary["output_complete"] is True


def test_replaced_stage_keeps_historical_cost_and_partial_telemetry():
    service = _source_service()
    records = _real_llm_records()
    final_planning_index = next(
        index for index, item in enumerate(records) if item["stage_code"] == "planning"
    )
    records.insert(
        final_planning_index,
        {
            "stage_code": "planning",
            "source": "llm",
            "execution_mode": "live",
            "provider": "openai_compatible",
            "model": "approved-model",
            "attempt_count": 2,
            "retry_count": 1,
            "repair_count": 1,
            "partial_output": True,
            "partial_recovered": True,
            "output_complete": False,
            "contributes_to_result": False,
        },
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "real_llm"
    assert summary["attempt_count"] == len(service.REQUIRED_LLM_STAGES) + 2
    assert summary["retry_count"] == 1
    assert summary["repair_count"] == 1
    assert summary["partial_output"] is True
    assert summary["partial_recovered"] is True
    assert summary["source_breakdown"]["planning"]["attempt_count"] == 3
    assert summary["source_breakdown"]["planning"]["final_attempt_count"] == 1

    normalized = service.normalize_generation_source_summary(summary)
    assert normalized["attempt_count"] == summary["attempt_count"]
    assert normalized["retry_count"] == summary["retry_count"]
    assert normalized["repair_count"] == summary["repair_count"]
    assert normalized["partial_output"] is True
    assert normalized["partial_recovered"] is True


def test_historical_provider_attempt_cannot_substitute_for_final_stage_evidence():
    service = _source_service()
    records = _real_llm_records()
    final_planning_index = next(
        index for index, item in enumerate(records) if item["stage_code"] == "planning"
    )
    records.insert(
        final_planning_index,
        {
            "stage_code": "planning",
            "source": "llm",
            "execution_mode": "live",
            "provider": "openai_compatible",
            "model": "approved-model",
            "attempt_count": 1,
            "output_complete": False,
            "contributes_to_result": False,
        },
    )
    records[final_planning_index + 1]["attempt_count"] = 0

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["source_breakdown"]["planning"]["attempt_count"] == 1
    assert summary["source_breakdown"]["planning"]["final_attempt_count"] == 0
    assert summary["content_source"] == "unknown"


def test_contributing_optional_llm_stage_needs_live_provider_request_evidence():
    service = _source_service()
    records = _real_llm_records()
    records.append(
        {
            "stage_code": "correction",
            "source": "llm",
            "execution_mode": "live",
            "provider": "configured-but-not-called",
            "model": "configured-model",
            "attempt_count": 0,
            "contributes_to_result": True,
            "output_complete": True,
        }
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"


def test_contributing_deterministic_stage_cannot_hide_unrecovered_partial_output():
    service = _source_service()
    records = _real_llm_records()
    records.append(
        {
            "stage_code": "correction",
            "source": "deterministic",
            "execution_mode": "live",
            "attempt_count": 1,
            "partial_output": True,
            "partial_recovered": False,
            "contributes_to_result": True,
            "output_complete": True,
        }
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"
    assert summary["partial_output"] is True
    assert summary["partial_recovered"] is False
    assert summary["output_complete"] is False


def test_mixed_with_seed_keeps_seed_notice_metadata():
    service = _source_service()
    records = _real_llm_records()
    content_record = next(
        item for item in records if item["stage_code"] == "content_generation"
    )
    content_record.update(
        source="seed",
        seed_family="eduagent-rag-profiles",
        seed_version="phase2-rag-v2",
        attempt_count=0,
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        profile_source="questionnaire",
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "mixed"
    assert summary["seed_family"] == "eduagent-rag-profiles"
    assert summary["seed_version"] == "phase2-rag-v2"
    assert summary["seed_involved"] is True
    assert summary["source_notice"]
    assert summary["source_breakdown"]["content_generation"]["source"] == "seed"


def test_reused_is_execution_mode_and_inherits_trusted_origin():
    service = _source_service()
    content_hash = "a" * 64

    summary = service.build_generation_source_summary(
        stage_records=[],
        profile_source="questionnaire",
        current_stage="completed",
        execution_mode="reused",
        origin_task_id=41,
        origin_source="real_llm",
        origin_content_sha256=content_hash,
        output_complete=True,
    )

    assert summary["execution_mode"] == "reused"
    assert summary["content_source"] == "real_llm"
    assert summary["origin_task_id"] == 41
    assert summary["origin_source"] == "real_llm"
    assert summary["origin_content_sha256"] == content_hash


def test_reused_requires_a_valid_sha256_before_inheriting_source():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="reused",
        origin_task_id=41,
        origin_source="real_llm",
        origin_content_sha256="abc123",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"
    assert summary["origin_content_sha256"] is None


def test_incomplete_reused_output_cannot_inherit_real_llm_source():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="failed",
        execution_mode="reused",
        origin_task_id=41,
        origin_source="real_llm",
        origin_content_sha256="a" * 64,
        output_complete=False,
    )

    assert summary["content_source"] == "unknown"
    assert summary["output_complete"] is False


def test_reused_stage_breakdown_preserves_safe_origin_provenance():
    service = _source_service()
    content_hash = "b" * 64

    summary = service.build_generation_source_summary(
        stage_records=[
            {
                "stage_code": "planning",
                "source": "llm",
                "execution_mode": "reused",
                "origin_task_id": 41,
                "origin_source": "real_llm",
                "origin_content_sha256": content_hash,
                "attempt_count": 0,
                "retry_count": 0,
                "repair_count": 0,
                "output_complete": True,
                "contributes_to_result": True,
            }
        ],
        current_stage="completed",
        execution_mode="deterministic",
        output_complete=True,
    )

    planning = summary["source_breakdown"]["planning"]
    assert planning["execution_mode"] == "reused"
    assert planning["origin_task_id"] == 41
    assert planning["origin_source"] == "real_llm"
    assert planning["origin_content_sha256"] == content_hash
    assert summary["content_source"] == "unknown"


def test_origin_provenance_rejects_boolean_task_id_and_non_content_source():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=[
            {
                "stage_code": "planning",
                "source": "llm",
                "execution_mode": "reused",
                "origin_task_id": True,
                "origin_source": "llm",
                "origin_content_sha256": "c" * 64,
                "output_complete": True,
                "contributes_to_result": True,
            }
        ],
        current_stage="completed",
        execution_mode="reused",
        origin_task_id=True,
        origin_source="llm",
        origin_content_sha256="d" * 64,
        output_complete=True,
    )

    planning = summary["source_breakdown"]["planning"]
    assert planning["origin_task_id"] is None
    assert planning["origin_source"] is None
    assert summary["origin_task_id"] is None
    assert summary["origin_source"] is None
    assert summary["content_source"] == "unknown"


def test_origin_content_source_is_trimmed_and_normalized_from_allowlist():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="reused",
        origin_task_id=41,
        origin_source=" REAL_LLM ",
        origin_content_sha256="e" * 64,
        output_complete=True,
    )

    assert summary["origin_source"] == "real_llm"
    assert summary["content_source"] == "real_llm"


def test_seed_fixture_without_stage_rows_still_exposes_seed_notice():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="seed_fixture",
        output_complete=True,
    )

    assert summary["content_source"] == "seed"
    assert summary["seed_involved"] is True
    assert summary["source_notice"]


def test_test_double_can_never_aggregate_to_real_llm():
    service = _source_service()

    summary = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        profile_source="test_fixture",
        current_stage="completed",
        execution_mode="test_double",
        output_complete=True,
    )

    assert summary["execution_mode"] == "test_double"
    assert summary["content_source"] == "mock"


def test_contributing_unknown_stage_blocks_real_llm_aggregation():
    service = _source_service()
    records = _real_llm_records()
    records.append(
        {
            "stage_code": "correction",
            "source": "unknown",
            "contributes_to_result": True,
            "output_complete": True,
        }
    )

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"


def test_public_metadata_sanitizer_removes_secrets_paths_and_raw_errors():
    service = _source_service()
    unsafe = {
        "provider": "approved-provider",
        "model": "approved-model",
        "api_key": "secret-value",
        "Authorization": "Bearer hidden-token",
        "headers": {"X-Internal": "hidden"},
        "prompt": "complete private prompt",
        "raw_response": {"private": "provider payload"},
        "llm_raw_response_excerpt": "provider excerpt payload",
        "internal_path": r"D:\\private\\provider.json",
        "inline_windows_path": r"failed at D:\\private\\provider.json",
        "quoted_windows_path": r"File \"D:\\private\\provider.py\", line 2",
        "inline_unix_path": "failed at /home/private/provider.json",
        "parenthesized_unix_path": "failed(/root/private/provider.py)",
        "assigned_workspace_path": "path=/workspace/private/provider.py",
        "inline_unc_path": r"failed at \\\\server\\private\\provider.json",
        "inline_mnt_path": "failed at /mnt/private/provider.json",
        "inline_usr_path": "failed at /usr/local/private/provider.json",
        "inline_data_path": "failed at /data/private/provider.json",
        "inline_repo_path": "failed at /repo/private/provider.json",
        "relative_parent_path": "failed at ../private/provider.json",
        "drive_relative_path": r"failed at D:private\\provider.json",
        "inline_authorization": "Authorization: Bearer hidden-inline-token",
        "inline_api_key": "api_key=sk-sensitive-inline-value",
        "serialized_password": '{"password":"private123"}',
        "serialized_authorization": '{"Authorization":"Basic YWJjOmRlZg=="}',
        "serialized_camel_key": '{"apiKey":"opaquevalue"}',
        "validation_input": "input_value={'private': 'provider payload'}",
        "profile_summary": {
            "x_api_key": "opaque-api-key-value",
            "openaiApiKey": "opaque-camel-key-value",
            "openaiKey": "opaque-provider-key-value",
            "authorization_header": "opaque-authorization-value",
            "http_headers": "opaque-header-value",
            "requestPayload.messages": "opaque-request-payload",
            "llmResponse": "opaque-llm-response",
            "exceptionDetail": "opaque-exception-detail",
            "providerOutput": "opaque-provider-output",
            "rawOutput": "opaque-raw-output",
            "errorDetail": "opaque-error-detail",
            "client-secret": "opaque-client-value",
            "provider_payload": "opaque-provider-value",
            "response_excerpt": "opaque-response-value",
            "prompt_text": "opaque-prompt-value",
        },
        "learning_topics": [
            "API key rotation",
            "OAuth Authorization header",
            "Stack trace analysis",
            "Authorization: Bearer token",
        ],
        "error_message": "safe category",
        "raw_exception": "stack and private URL",
        "source_breakdown": {"review": {"content_source": "real_llm"}},
    }

    sanitized = service.sanitize_public_metadata(unsafe)

    assert sanitized["provider"] == "approved-provider"
    assert sanitized["model"] == "approved-model"
    assert sanitized["error_message"] == "safe category"
    assert sanitized["source_breakdown"] == {
        "review": {"content_source": "real_llm"}
    }
    rendered = repr(sanitized)
    for forbidden in (
        "secret-value",
        "hidden-token",
        "complete private prompt",
        "provider payload",
        "provider excerpt payload",
        "D:\\private",
        "/home/private",
        "/mnt/private",
        "/usr/local/private",
        "/data/private",
        "/repo/private",
        "../private",
        r"D:private",
        "server\\private",
        "hidden-inline-token",
        "sk-sensitive-inline-value",
        "opaque-api-key-value",
        "opaque-camel-key-value",
        "opaque-provider-key-value",
        "opaque-authorization-value",
        "opaque-header-value",
        "opaque-request-payload",
        "opaque-llm-response",
        "opaque-exception-detail",
        "opaque-provider-output",
        "opaque-raw-output",
        "opaque-error-detail",
        "opaque-client-value",
        "opaque-provider-value",
        "opaque-response-value",
        "opaque-prompt-value",
        "private123",
        "YWJjOmRlZg==",
        "opaquevalue",
        "input_value",
        "stack and private URL",
    ):
        assert forbidden not in rendered

    assert sanitized["learning_topics"] == [
        "API key rotation",
        "OAuth Authorization header",
        "Stack trace analysis",
        "Authorization: Bearer token",
    ]


def test_normalized_source_summary_derives_fallback_flags_from_stage_breakdown():
    service = _source_service()
    value = service.build_generation_source_summary(
        stage_records=[
            {
                "stage_code": "planning",
                "source": "rule_fallback",
                "fallback_used": True,
                "fallback_reason": "schema_validation_failed",
                "output_complete": True,
                "contributes_to_result": True,
            }
        ],
        current_stage="completed",
        output_complete=True,
    )
    value.update(
        fallback_used=False,
        fallback_stages=[],
        fallback_reason=None,
        fallback_reasons=[],
    )

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["fallback_used"] is True
    assert normalized["fallback_stages"] == ["planning"]
    assert normalized["fallback_reason"] == "schema_validation_failed"
    assert normalized["fallback_reasons"] == ["schema_validation_failed"]


def test_normalized_source_summary_recomputes_content_seed_and_counts_from_breakdown():
    service = _source_service()
    value = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        current_stage="completed",
        output_complete=True,
    )
    value["source_breakdown"]["content_generation"].update(
        source="seed",
        attempt_count=0,
        seed_family="eduagent-rag-profiles",
        seed_key="rag-beginner",
        seed_version="phase2-rag-v2",
    )
    value.update(
        content_source="real_llm",
        attempt_count=0,
        seed_involved=False,
        seed_family=None,
        seed_key=None,
        seed_version=None,
        source_notice=None,
    )

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["content_source"] == "mixed"
    assert normalized["attempt_count"] == len(service.REQUIRED_LLM_STAGES) - 1
    assert normalized["seed_involved"] is True
    assert normalized["seed_family"] == "eduagent-rag-profiles"
    assert normalized["seed_key"] == "rag-beginner"
    assert normalized["seed_version"] == "phase2-rag-v2"
    assert normalized["source_notice"]


@pytest.mark.parametrize(
    ("updates", "expected_source"),
    [
        (
            {"content_source": "real_llm", "execution_mode": "test_double"},
            "mock",
        ),
        (
            {
                "content_source": "real_llm",
                "execution_mode": "reused",
                "origin_task_id": None,
                "origin_source": None,
                "origin_content_sha256": None,
            },
            "unknown",
        ),
    ],
)
def test_normalized_empty_breakdown_does_not_trust_top_level_source(updates, expected_source):
    service = _source_service()
    value = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        output_complete=True,
    )
    value.update(updates)

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["content_source"] == expected_source


def test_normalized_top_level_string_false_cannot_mark_output_complete():
    service = _source_service()
    value = service.build_generation_source_summary(
        stage_records=[],
        current_stage="completed",
        execution_mode="live",
        output_complete=False,
    )
    value["output_complete"] = "false"
    value["content_source"] = "real_llm"

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["output_complete"] is False
    assert normalized["content_source"] == "unknown"


@pytest.mark.parametrize("contract_version", [None, "0.9", True])
def test_normalized_unversioned_summary_cannot_authenticate_source(contract_version):
    service = _source_service()
    value = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )
    if contract_version is None:
        value.pop("contract_version")
    else:
        value["contract_version"] = contract_version

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["contract_version"] == service.CONTRACT_VERSION
    assert normalized["content_source"] == "unknown"
    assert normalized["output_complete"] is False
    assert normalized["source_breakdown"] == {}
    assert normalized["attempt_count"] == 0
    assert normalized["provider"] is None
    assert normalized["model"] is None


def test_normalized_source_summary_exposes_only_safe_error_codes():
    service = _source_service()
    unsafe_error = "ValidationError at CoursePlan.modules: expected list, got private payload"
    unsafe_provider_error = "Provider rejected request id internal-123"
    value = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        current_stage="failed",
        output_complete=False,
    )
    value.update(
        fallback_used=True,
        fallback_reason=unsafe_error,
        fallback_reasons=[unsafe_error],
        error_code=unsafe_provider_error,
    )
    value["source_breakdown"]["review"].update(
        fallback_used=True,
        fallback_reason=unsafe_error,
        error_code=unsafe_provider_error,
        provider="plain-provider-payload",
        model="plaincredential",
        agent_name="plain-provider-payload",
        display_name="plain-provider-payload",
    )

    normalized = service.normalize_generation_source_summary(value)

    assert normalized["fallback_reason"] == "unknown_error"
    assert normalized["fallback_reasons"] == ["unknown_error"]
    assert normalized["error_code"] == "generation_failed"
    assert normalized["source_breakdown"]["review"]["fallback_reason"] == "unknown_error"
    assert normalized["source_breakdown"]["review"]["error_code"] == "generation_failed"
    rendered = repr(normalized)
    assert unsafe_error not in rendered
    assert unsafe_provider_error not in rendered
    assert "plain-provider-payload" not in rendered
    assert "plaincredential" not in rendered


def test_json_metadata_updates_replace_the_container_and_set_contract_version():
    service = _source_service()

    class Task:
        generation_options = {"need_courseware": True}

    class Log:
        output_data = {"result": "ok"}

    task = Task()
    log = Log()
    original_options = task.generation_options
    original_output = log.output_data

    service.update_task_meta(task, {"current_stage": "planning"})
    service.update_agent_meta(log, {"stage_code": "planning"})

    assert task.generation_options is not original_options
    assert log.output_data is not original_output
    assert task.generation_options["_task_meta"]["contract_version"] == "1.0"
    assert log.output_data["_agent_meta"]["contract_version"] == "1.0"


def test_safe_error_code_preserves_only_actionable_whitelisted_failures():
    service = _source_service()

    assert (
        service._safe_error_code("partial_output_incomplete", "failed")
        == "partial_output_incomplete"
    )
    assert service._safe_error_code("llm_timeout", "failed") == "llm_timeout"
    assert service._safe_error_code("private provider detail", "failed") == "generation_failed"


def test_course_variant_metadata_rejects_boolean_identifiers():
    course_variant = import_module("app.services.course_variant")
    generation_models = import_module("app.models.generation")
    task = generation_models.GenerationTask(
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "source_preview_course_id": True,
            "formal_course_id": False,
            "formal_generation_task_id": True,
        }
    )

    metadata = course_variant.metadata_from_task(task)

    assert metadata["source_preview_course_id"] is None
    assert metadata["formal_course_id"] is None
    assert metadata["formal_generation_task_id"] is None


@pytest.mark.parametrize("contract_version", [None, "0.9", True])
def test_unversioned_agent_logs_cannot_prove_real_llm(contract_version):
    service = _source_service()
    generation_models = import_module("app.models.generation")
    records = []
    for stage_code in service.REQUIRED_LLM_STAGES:
        meta = {
            "stage_code": stage_code,
            "source": "llm",
            "execution_mode": "live",
            "model_provider": "untrusted-provider",
            "model_name": "untrusted-model",
            "attempt_count": 3,
            "output_complete": True,
            "contributes_to_result": True,
        }
        if contract_version is not None:
            meta["contract_version"] = contract_version
        log = generation_models.AgentLog(
            task_id=1,
            agent_key=stage_code,
            agent_name="UntrustedAgent",
            status="success",
            output_data={"_agent_meta": meta},
        )
        records.append(service._stage_record_from_log(log))

    summary = service.build_generation_source_summary(
        stage_records=records,
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )

    assert summary["content_source"] == "unknown"
    assert summary["output_complete"] is False
    assert summary["attempt_count"] == 0
    assert summary["provider"] is None
    assert summary["model"] is None


@pytest.mark.parametrize("contract_version", [None, "0.9", True])
def test_unversioned_stored_task_meta_is_not_a_trusted_shortcut(contract_version):
    service = _source_service()
    generation_models = import_module("app.models.generation")
    stored = service.build_generation_source_summary(
        stage_records=_real_llm_records(),
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )
    if contract_version is None:
        stored.pop("contract_version")
    else:
        stored["contract_version"] = contract_version
    task = generation_models.GenerationTask(
        id=7,
        user_id=1,
        learning_goal_id=1,
        status="completed",
        current_stage="completed",
        result_course_id=9,
        generation_options={"_task_meta": stored},
    )

    class EmptyScalars:
        @staticmethod
        def all():
            return []

    class FakeDb:
        @staticmethod
        def scalars(statement):
            return EmptyScalars()

    summary = service.generation_source_for_task(FakeDb(), task)

    assert summary["contract_version"] == service.CONTRACT_VERSION
    assert summary["content_source"] == "unknown"
    assert summary["output_complete"] is False
    assert summary["source_breakdown"] == {}
    assert summary["attempt_count"] == 0
