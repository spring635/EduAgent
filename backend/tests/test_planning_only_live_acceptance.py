from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

from scripts import planning_only_live_acceptance as runner


SESSION_ID = "planning-live-test-001"
TASK_ID = 17

_RUNNER_MUTATED_ENV_KEYS = frozenset(
    set(runner.CONFLICTING_ENV_KEYS)
    | set(runner.PROVIDER_ENV_KEYS)
    | {
        "ENABLE_RAG_DEMO_SEED",
        "LLM_MAX_ATTEMPTS",
        "LLM_RETRY_BASE_SECONDS",
        "LLM_RETRY_MAX_SECONDS",
        "LLM_RETRY_AFTER_MAX_SECONDS",
        "LLM_RETRY_JITTER_SECONDS",
        "LLM_TASK_MAX_PROVIDER_REQUESTS",
        "LLM_TASK_MAX_SECONDS",
        "LLM_TASK_MAX_MODEL_REPAIRS",
        "LLM_STRUCTURED_MAX_MODEL_REPAIRS",
        "LLM_STRUCTURED_MAX_LOCAL_REPAIRS",
        "LLM_TIMEOUT",
        "LLM_MAX_TOKENS",
        "LLM_TEMPERATURE",
        "LLM_STREAM",
        "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED",
    }
)


@pytest.fixture(autouse=True)
def _restore_runner_mutated_environment():
    snapshot = {
        key: (key in os.environ, os.environ.get(key, ""))
        for key in _RUNNER_MUTATED_ENV_KEYS
    }
    yield
    for key, (was_present, value) in snapshot.items():
        if was_present:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    try:
        from app.core.config import get_settings

        get_settings.cache_clear()
    except ImportError:
        pass


def _sha(character: str) -> str:
    return character * 64


def _request_parameters(unit: str, kind: str) -> dict[str, object]:
    parameters: dict[str, object] = {
        "temperature": 0 if kind == "repair" else 0.1,
        "max_tokens": (
            runner.DIAGNOSIS_MAX_TOKENS
            if unit == "profile_diagnosis"
            else runner.PLANNING_MAX_TOKENS
        ),
        "stream": False,
        "response_format": "json_object",
    }
    if unit != "profile_diagnosis":
        parameters["thinking"] = "disabled"
    return parameters


def _safe_call(
    *,
    unit: str,
    kind: str,
    sequence: int,
    request_character: str,
    raw_character: str,
    schema_status: str = "valid",
    json_status: str = "valid_json",
    structure_character: str | None = "a",
    structure_changed: bool | None = None,
) -> dict[str, object]:
    planning = unit != "profile_diagnosis"
    valid = schema_status == "valid" and json_status == "valid_json"
    validation_errors: list[dict[str, object]] = []
    if schema_status == "invalid":
        validation_errors = [
            {"field_path": ["modules", 0, "chapters"], "error_type": "missing"}
        ]
    return {
        "invocation_sequence": sequence,
        "generation_unit_id": unit,
        "invocation_kind": kind,
        "provider": runner.EXPECTED_PROVIDER,
        "model": runner.EXPECTED_MODEL,
        "message_roles": ["system", "user"],
        "message_content_lengths": [120, 240],
        "request_parameters": _request_parameters(unit, kind),
        "request_sha256": _sha(request_character),
        "response_length_bytes": 512,
        "raw_response_sha256": _sha(raw_character),
        "finish_reason": "stop",
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
        "extracted_sha256": _sha("d") if planning and json_status == "valid_json" else None,
        "normalized_sha256": _sha("e") if planning and json_status == "valid_json" else None,
        "structure_sha256": _sha(structure_character) if planning and structure_character else None,
        "fence_detected": False,
        "prose_detected": False,
        "suspected_truncation": False,
        "json_status": json_status if planning else "not_observed",
        "schema_status": schema_status if planning else "not_observed",
        "validation_error_count": len(validation_errors),
        "validation_errors": validation_errors,
        "structure_changed_from_previous": structure_changed,
    }


def _calls(*, repaired: bool = False, syntax_failure: bool = False) -> list[dict[str, object]]:
    diagnosis = _safe_call(
        unit="profile_diagnosis",
        kind="initial",
        sequence=1,
        request_character="1",
        raw_character="2",
        structure_character=None,
    )
    if not repaired:
        return [
            diagnosis,
            _safe_call(
                unit="phase4.planning.structure.v1",
                kind="initial",
                sequence=2,
                request_character="3",
                raw_character="4",
                structure_character="5",
            ),
        ]
    initial = _safe_call(
        unit="phase4.planning.structure.v1",
        kind="initial",
        sequence=2,
        request_character="3",
        raw_character="4",
        schema_status="not_observed" if syntax_failure else "invalid",
        json_status="syntax_error" if syntax_failure else "valid_json",
        structure_character=None if syntax_failure else "5",
    )
    repair = _safe_call(
        unit="phase4.planning.structure.v1",
        kind="repair",
        sequence=3,
        request_character="6",
        raw_character="7",
        structure_character="8",
        structure_changed=None if syntax_failure else True,
    )
    return [diagnosis, initial, repair]


def _fixture(calls: list[dict[str, object]]) -> dict[str, object]:
    count = len(calls)
    return {
        "schema_version": "planning.diagnostic.v1",
        "fixture_sha256": _sha("f"),
        "diagnostic_session_id": SESSION_ID,
        "task_id": TASK_ID,
        "status": "not_reproduced",
        "physical_dispatch_limit": 4,
        "diagnosis_dispatch_limit": 1,
        "transport_retry_limit": 0,
        "sdk_retry_disabled": True,
        "task_timeout_seconds": 300,
        "fixture_size_limit_bytes": 262144,
        "physical_dispatch_count": count,
        "budget_provider_request_count": count,
        "agent_log_attempt_count": count,
        "transport_dispatch_count": count,
        "course_artifact_count": 0,
        "sidecar_artifact_count": 0,
        "reconciliation_status": "balanced",
        "calls": calls,
    }


def _diagnostic_fixture_bytes(calls: list[dict[str, object]]) -> bytes:
    from app.services.canonical_hash_service import canonical_sha256

    payload = _fixture(calls)
    unhashed = dict(payload)
    unhashed.pop("fixture_sha256")
    payload["fixture_sha256"] = canonical_sha256(unhashed)
    return runner.canonical_json_bytes(payload)


def _valid_diagnostic_fixture_bytes() -> bytes:
    return _diagnostic_fixture_bytes(_calls())


def _fixture_summary(final: Path, fixture_bytes: bytes) -> dict[str, object]:
    fixture = json.loads(fixture_bytes.decode("utf-8"))
    file_sha = runner.sha256_bytes(fixture_bytes)
    return {
        "status": "validated",
        "file_name": "fixture.json",
        "file_sha256": file_sha,
        "internal_fixture_sha256": fixture["fixture_sha256"],
        "size_bytes": len(fixture_bytes),
        "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        "schema_valid": True,
        "retained_file": str(final / "fixture.json"),
        "retained_sha256": file_sha,
    }


def _live_summary_required(result: str) -> dict[str, object]:
    return {
        "report_version": "planning.only.live.acceptance.v1",
        "result": result,
        "gate_state": {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        },
        "scope": {
            "planning_json_contract_only": True,
            "full_course_acceptance": False,
            "grounding_receipt_live_acceptance": False,
        },
    }


def _live_summary_with_fixture(
    final: Path,
    fixture_bytes: bytes,
    *,
    result: str = "PASS_CLEAN",
    issues: list[str] | None = None,
) -> dict[str, object]:
    fixture = json.loads(fixture_bytes.decode("utf-8"))
    usage, usage_error_code = runner._summary_usage_from_fixture(fixture)
    evidence_result = (
        "PASS_REPAIRED"
        if len(fixture["calls"]) == 3
        and fixture["calls"][-1]["invocation_kind"] == "repair"
        else "PASS_CLEAN"
    )
    evidence = runner._expected_pass_summary_evidence(fixture, evidence_result)
    resolved_issues = list(issues or [])
    if usage_error_code is not None and usage_error_code not in resolved_issues:
        resolved_issues.append(usage_error_code)
    return {
        **_live_summary_required(result),
        "diagnostic_session_id": SESSION_ID,
        "task_id": fixture["task_id"],
        "baseline_commit": "a" * 40,
        "runner_sha256": "b" * 64,
        "supervisor_sha256": "c" * 64,
        "python_executable_sha256": "d" * 64,
        "provider_identity_sha256": "e" * 64,
        "provider": runner.EXPECTED_PROVIDER,
        "model": runner.EXPECTED_MODEL,
        "planning_contract": runner._planning_contract_identity(),
        "issues": sorted(resolved_issues),
        "execution": {
            "state": "completed",
            "exit_code": 0,
            "automatic_retry": False,
        },
        "fixture": _fixture_summary(final, fixture_bytes),
        "dispatch": runner._summary_dispatch_from_fixture(fixture),
        "calls": runner._summary_calls_from_fixture(fixture),
        "usage": usage,
        "cost_approval": runner.approved_cost_bound(
            input_price_cny_per_million=runner.FROZEN_INPUT_PRICE_CNY_PER_MILLION,
            output_price_cny_per_million=runner.FROZEN_OUTPUT_PRICE_CNY_PER_MILLION,
            context_token_limit=runner.FROZEN_CONTEXT_TOKEN_LIMIT,
            approved_cost_limit_cny=runner.FROZEN_APPROVED_COST_LIMIT_CNY,
        ),
        "task": evidence["task"],
        "task_persistence": evidence["task_persistence"],
        "agent_stages": evidence["agent_stages"],
        "planning_meta": evidence["planning_meta"],
        "artifacts": evidence["artifacts"],
        "artifact_boundary": evidence["artifact_boundary"],
        "privacy_scan": evidence["privacy_scan"],
    }


def _database_audit(*, repaired: bool = False) -> dict[str, object]:
    error_code = (
        "planning_diagnostic_structure_repair_accepted"
        if repaired
        else "planning_diagnostic_failure_not_reproduced"
    )
    planning_attempts = 2 if repaired else 1
    repairs = 1 if repaired else 0
    planning = {
        "status": "failed",
        "error_code": error_code,
        "source": "",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": runner.EXPECTED_PROVIDER,
        "model_name": runner.EXPECTED_MODEL,
        "attempt_count": planning_attempts,
        "retry_count": 0,
        "repair_count": repairs,
        "output_complete": False,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    return {
        "artifact_counts": {**{name: 0 for name in runner.ARTIFACT_TABLES}, "evidence_sidecar": 0},
        "planning_meta": {
            key: planning[key]
            for key in (
                "source",
                "fallback_used",
                "fallback_reason",
                "attempt_count",
                "retry_count",
                "repair_count",
                "output_complete",
                "contributes_to_result",
            )
        },
        "agent_totals": {
            "attempt_count": 1 + planning_attempts,
            "retry_count": 0,
            "repair_count": repairs,
        },
        "stage_records": {
            "diagnosis": {
                "status": "success",
                "error_code": "",
                "source": "llm",
                "fallback_used": False,
                "fallback_reason": "",
                "model_provider": runner.EXPECTED_PROVIDER,
                "model_name": runner.EXPECTED_MODEL,
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "output_complete": True,
                "contributes_to_result": True,
                "synthetic_trace": False,
                "execution_mode": "live",
            },
            "planning": planning,
        },
        "task_persistence": {
            "status": "failed",
            "error_code": error_code,
            "result_course_id": None,
            "evidence_pointer_present": False,
        },
    }


def _task(*, repaired: bool = False) -> dict[str, object]:
    return {
        "task_id": TASK_ID,
        "status": "failed",
        "error_code": (
            "planning_diagnostic_structure_repair_accepted"
            if repaired
            else "planning_diagnostic_failure_not_reproduced"
        ),
        "result_course_id": None,
    }


def _accept(*, repaired: bool = False, syntax_failure: bool = False):
    return runner.acceptance_result(
        task=_task(repaired=repaired),
        fixture=_fixture(_calls(repaired=repaired, syntax_failure=syntax_failure)),
        database_audit=_database_audit(repaired=repaired),
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )


def _empty_truncated_calls(*, repaired: bool) -> list[dict[str, object]]:
    diagnosis = _calls()[0]
    initial = _safe_call(
        unit="phase4.planning.structure.v1",
        kind="initial",
        sequence=2,
        request_character="3",
        raw_character="e",
        schema_status="not_observed",
        json_status="not_observed",
        structure_character=None,
    )
    initial.update(
        {
            "response_length_bytes": 0,
            "raw_response_sha256": hashlib.sha256(b"").hexdigest(),
            "finish_reason": "length",
            "suspected_truncation": True,
        }
    )
    if not repaired:
        return [diagnosis, initial]
    repair = _safe_call(
        unit="phase4.planning.structure.v1",
        kind="repair",
        sequence=3,
        request_character="6",
        raw_character="7",
        structure_character="8",
        structure_changed=None,
    )
    return [diagnosis, initial, repair]


def _empty_truncated_structure_fallback_case():
    calls = _empty_truncated_calls(repaired=False)
    fixture = _fixture(calls)
    fixture["status"] = "failed"
    error_code = "planning_diagnostic_structure_fallback_observed"
    task = {
        "task_id": TASK_ID,
        "status": "failed",
        "error_code": error_code,
        "result_course_id": None,
    }
    database_audit = _database_audit(repaired=False)
    database_audit["stage_records"]["planning"].update(
        {
            "error_code": error_code,
            "source": "rule_fallback",
            "fallback_used": True,
            "fallback_reason": "formal_rag_stage_fallback",
        }
    )
    database_audit["planning_meta"].update(
        {
            "source": "rule_fallback",
            "fallback_used": True,
            "fallback_reason": "formal_rag_stage_fallback",
        }
    )
    database_audit["task_persistence"]["error_code"] = error_code
    return task, fixture, database_audit


def test_repaired_empty_transport_truncation_is_accepted():
    fixture = _fixture(_empty_truncated_calls(repaired=True))

    result, issues = runner.acceptance_result(
        task=_task(repaired=True),
        fixture=fixture,
        database_audit=_database_audit(repaired=True),
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )

    assert result == "PASS_REPAIRED"
    assert issues == []


def test_failed_empty_transport_truncation_before_repair_is_truthfully_reconciled():
    task, fixture, database_audit = _empty_truncated_structure_fallback_case()

    result, issues = runner.acceptance_result(
        task=task,
        fixture=fixture,
        database_audit=database_audit,
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )

    assert result == "FAIL"
    assert issues == ["planning_structure_not_accepted"]


def _truncated_structure_fallback_case():
    calls = _calls(repaired=True, syntax_failure=True)
    for call in calls[1:]:
        call["finish_reason"] = "length"
        call["suspected_truncation"] = True
    fixture = _fixture(calls)
    fixture["status"] = "failed"
    error_code = "planning_diagnostic_structure_fallback_observed"
    task = {
        "task_id": TASK_ID,
        "status": "failed",
        "error_code": error_code,
        "result_course_id": None,
    }
    database_audit = _database_audit(repaired=True)
    planning = database_audit["stage_records"]["planning"]
    planning.update(
        {
            "error_code": error_code,
            "source": "rule_fallback",
            "fallback_used": True,
            "fallback_reason": "formal_rag_stage_fallback",
        }
    )
    database_audit["planning_meta"].update(
        {
            "source": "rule_fallback",
            "fallback_used": True,
            "fallback_reason": "formal_rag_stage_fallback",
        }
    )
    database_audit["task_persistence"]["error_code"] = error_code
    return task, fixture, database_audit


def test_failed_truncated_repair_is_truthfully_reconciled_without_false_mismatch():
    task, fixture, database_audit = _truncated_structure_fallback_case()

    result, issues = runner.acceptance_result(
        task=task,
        fixture=fixture,
        database_audit=database_audit,
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )

    assert result == "FAIL"
    assert issues == ["planning_structure_not_accepted"]


def test_failed_truncated_repair_still_rejects_untruthful_fallback_log():
    task, fixture, database_audit = _truncated_structure_fallback_case()
    database_audit["stage_records"]["planning"]["source"] = "llm"

    result, issues = runner.acceptance_result(
        task=task,
        fixture=fixture,
        database_audit=database_audit,
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )

    assert result == "FAIL"
    assert "agent_log_contract_mismatch" in issues


def test_provider_env_is_allowlisted_and_root_endpoint_is_frozen(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text(
        "\n".join(
            (
                "DATABASE_URL=SHOULD_NOT_LOAD",
                "LLM_PROVIDER=openai_compatible",
                "OPENAI_COMPATIBLE_BASE_URL=https://api.deepseek.com",
                "OPENAI_COMPATIBLE_MODEL=deepseek-v4-flash",
                "OPENAI_COMPATIBLE_API_KEY=PRIVATE_KEY_MARKER",
                "ENABLE_RAG_DEMO_SEED=true",
            )
        ),
        encoding="utf-8",
    )
    values = runner.parse_provider_env(path)
    runner.validate_provider_config(values)
    assert set(values) == runner.PROVIDER_ENV_KEYS
    assert "DATABASE_URL" not in values

    values["OPENAI_COMPATIBLE_BASE_URL"] += "/v1"
    with pytest.raises(runner.SafeRunnerError, match="provider_endpoint_mismatch"):
        runner.validate_provider_config(values)


def test_setup_and_live_environment_have_explicit_none_live_none_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    database = tmp_path / "runtime.sqlite3"
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    provider = {
        "LLM_PROVIDER": runner.EXPECTED_PROVIDER,
        "OPENAI_COMPATIBLE_BASE_URL": runner.EXPECTED_PROVIDER_BASE_URL,
        "OPENAI_COMPATIBLE_MODEL": runner.EXPECTED_MODEL,
        "OPENAI_COMPATIBLE_API_KEY": "PRIVATE_KEY_MARKER",
    }
    monkeypatch.setenv("LLM_PROVIDER", "unexpected")
    runner.configure_setup_environment(database_path=database, knowledge_base_path=knowledge)
    assert os.environ["LLM_PROVIDER"] == "none"
    assert os.environ["OPENAI_COMPATIBLE_API_KEY"] == ""
    assert os.environ["PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED"] == "false"

    runner.configure_live_diagnostic_environment(
        provider_values=provider,
        database_path=database,
        knowledge_base_path=knowledge,
    )
    assert os.environ["LLM_PROVIDER"] == runner.EXPECTED_PROVIDER
    assert os.environ["OPENAI_COMPATIBLE_API_KEY"] == "PRIVATE_KEY_MARKER"
    assert os.environ["LLM_MAX_ATTEMPTS"] == "1"
    assert os.environ["LLM_TASK_MAX_PROVIDER_REQUESTS"] == "3"
    assert os.environ["PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED"] == "true"

    runner.configure_setup_environment(database_path=database, knowledge_base_path=knowledge)
    assert os.environ["LLM_PROVIDER"] == "none"
    assert os.environ["OPENAI_COMPATIBLE_API_KEY"] == ""


@pytest.mark.parametrize(
    ("input_price", "output_price", "context_limit", "cost_limit"),
    [
        ("0", "2", 1_048_576, "4.10"),
        ("1.01", "2", 1_048_576, "4.10"),
        ("1", "1.99", 1_048_576, "4.10"),
        ("1", "2", 1_000_000, "4.10"),
        ("1", "2", 1_048_576, "4.11"),
        ("NaN", "2", 1_048_576, "4.10"),
    ],
)
def test_cost_contract_rejects_any_frozen_value_drift(
    input_price: str,
    output_price: str,
    context_limit: int,
    cost_limit: str,
):
    with pytest.raises(runner.SafeRunnerError):
        runner.approved_cost_bound(
            input_price_cny_per_million=input_price,
            output_price_cny_per_million=output_price,
            context_token_limit=context_limit,
            approved_cost_limit_cny=cost_limit,
        )


def test_exact_cost_contract_has_frozen_conservative_bound():
    result = runner.approved_cost_bound(
        input_price_cny_per_million="1",
        output_price_cny_per_million="2",
        context_token_limit=1_048_576,
        approved_cost_limit_cny="4.10",
    )
    assert result["worst_case_cost_cny"] == "3.156928"


@pytest.mark.parametrize(
    ("repaired", "syntax_failure", "expected"),
    [
        (False, False, "PASS_CLEAN"),
        (True, False, "PASS_REPAIRED"),
        (True, True, "PASS_REPAIRED"),
    ],
)
def test_acceptance_requires_exact_clean_or_repaired_contract(
    repaired: bool,
    syntax_failure: bool,
    expected: str,
):
    result, issues = _accept(repaired=repaired, syntax_failure=syntax_failure)
    assert result == expected
    assert issues == []


@pytest.mark.parametrize(
    ("mutation", "expected_issue"),
    [
        (lambda fixture: fixture.__setitem__("status", "failed"), "fixture_contract_mismatch"),
        (
            lambda fixture: fixture["calls"][1].__setitem__("provider", "other"),
            "call_contract_mismatch",
        ),
        (
            lambda fixture: fixture["calls"][1].__setitem__("message_roles", ["user"]),
            "call_contract_mismatch",
        ),
        (
            lambda fixture: fixture["calls"][1]["request_parameters"].pop("thinking"),
            "call_contract_mismatch",
        ),
        (
            lambda fixture: fixture["calls"][1]["request_parameters"].__setitem__(
                "thinking", "enabled"
            ),
            "call_contract_mismatch",
        ),
        (
            lambda fixture: fixture["calls"][1]["request_parameters"].__setitem__(
                "reasoning_content", "unexpected"
            ),
            "call_contract_mismatch",
        ),
        (
            lambda fixture: fixture["calls"][1].__setitem__("request_sha256", _sha("1")),
            "request_hash_not_unique",
        ),
        (
            lambda fixture: fixture["calls"][1].__setitem__("schema_status", "invalid"),
            "final_planning_contract_invalid",
        ),
    ],
)
def test_acceptance_rejects_fixture_and_call_drift(mutation, expected_issue: str):
    fixture = _fixture(_calls())
    mutation(fixture)
    result, issues = runner.acceptance_result(
        task=_task(),
        fixture=fixture,
        database_audit=_database_audit(),
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )
    assert result == "FAIL"
    assert expected_issue in issues


def test_acceptance_rejects_node_dispatch_and_invalid_repair_sequence():
    fixture = _fixture(_calls())
    fixture["calls"].append(
        _safe_call(
            unit="phase4.planning.node.01.v1",
            kind="initial",
            sequence=3,
            request_character="9",
            raw_character="a",
        )
    )
    for key in (
        "physical_dispatch_count",
        "budget_provider_request_count",
        "agent_log_attempt_count",
        "transport_dispatch_count",
    ):
        fixture[key] = 3
    result, issues = runner.acceptance_result(
        task=_task(),
        fixture=fixture,
        database_audit=_database_audit(),
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )
    assert result == "FAIL"
    assert "generation_unit_sequence_mismatch" in issues

    repaired_fixture = _fixture(_calls(repaired=True))
    repaired_fixture["calls"][1]["schema_status"] = "valid"
    repaired_fixture["calls"][1]["validation_error_count"] = 0
    repaired_fixture["calls"][1]["validation_errors"] = []
    result, issues = runner.acceptance_result(
        task=_task(repaired=True),
        fixture=repaired_fixture,
        database_audit=_database_audit(repaired=True),
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )
    assert result == "FAIL"
    assert "repair_initial_failure_unproven" in issues


def test_acceptance_rejects_agent_log_drift():
    audit = _database_audit()
    audit["stage_records"]["diagnosis"]["source"] = "mock"
    result, issues = runner.acceptance_result(
        task=_task(),
        fixture=_fixture(_calls()),
        database_audit=audit,
        expected_task_id=TASK_ID,
        expected_session_id=SESSION_ID,
    )
    assert result == "FAIL"
    assert "agent_log_contract_mismatch" in issues


def test_usage_is_conservative_and_rejects_missing_or_excess_counts():
    fixture = _fixture(_calls())
    usage = runner.actual_usage_and_cost(
        fixture,
        input_price_cny_per_million="1",
        output_price_cny_per_million="2",
        approved_cost_limit_cny="4.10",
    )
    assert usage == {
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "total_tokens": 30,
        "conservative_cost_cny": "0.000040",
    }

    invalid = copy.deepcopy(fixture)
    invalid["calls"][0]["usage"].pop("total_tokens")
    with pytest.raises(runner.SafeRunnerError, match="usage_invalid"):
        runner.actual_usage_and_cost(
            invalid,
            input_price_cny_per_million="1",
            output_price_cny_per_million="2",
            approved_cost_limit_cny="4.10",
        )
    invalid = copy.deepcopy(fixture)
    invalid["calls"][0]["usage"] = {
        "prompt_tokens": 1,
        "completion_tokens": runner.DIAGNOSIS_MAX_TOKENS + 1,
        "total_tokens": runner.DIAGNOSIS_MAX_TOKENS + 2,
    }
    with pytest.raises(runner.SafeRunnerError, match="usage_invalid"):
        runner.actual_usage_and_cost(
            invalid,
            input_price_cny_per_million="1",
            output_price_cny_per_million="2",
            approved_cost_limit_cny="4.10",
        )


def test_seal_retains_validated_fixture_when_usage_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final_parent = tmp_path / ".codex" / "audits"
    final_parent.mkdir(parents=True)
    final = final_parent / SESSION_ID
    temporary_audit = tmp_path / "temporary-audit"
    temporary_audit.mkdir()
    fixture_path = temporary_audit / f"{SESSION_ID}.json"
    calls = _calls()
    calls[1]["usage"] = {}
    fixture_bytes = _diagnostic_fixture_bytes(calls)
    fixture_path.write_bytes(fixture_bytes)
    database = tmp_path / "runtime.sqlite3"
    database.write_bytes(b"SQLite-safe")
    provider_env = tmp_path / ".env"
    provider_env.write_text("safe", encoding="utf-8")
    provider_values = {
        "LLM_PROVIDER": runner.EXPECTED_PROVIDER,
        "OPENAI_COMPATIBLE_BASE_URL": runner.EXPECTED_PROVIDER_BASE_URL,
        "OPENAI_COMPATIBLE_MODEL": runner.EXPECTED_MODEL,
        "OPENAI_COMPATIBLE_API_KEY": "API_KEY_PRIVATE_MARKER",
    }
    audit = _database_audit()
    audit["persisted_log_text"] = ""
    preflight = {
        "provider_identity_sha256": "e" * 64,
        "runtime_identity": {
            "supervisor_sha256": "c" * 64,
            "python_executable_sha256": "d" * 64,
            "python_version": "test",
        },
        "cost": {"approved_cost_limit_cny": "4.10"},
        "knowledge_base": {"manifest_sha256": "f" * 64},
    }
    monkeypatch.setattr(runner, "_preflight_postrun", lambda args: preflight)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(runner, "parse_provider_env", lambda path: provider_values)
    monkeypatch.setattr(runner, "prepare_approved_python_path", lambda worktree: worktree)
    monkeypatch.setattr(runner, "validate_application_origins", lambda *args: None)
    monkeypatch.setattr(
        runner,
        "grounding_privacy_canary",
        lambda path: "GROUNDING_PRIVATE",
    )
    monkeypatch.setattr(runner, "_unique_task_id", lambda path: TASK_ID)
    monkeypatch.setattr(runner, "audit_database", lambda *args, **kwargs: audit)
    monkeypatch.setattr(
        runner,
        "acceptance_result",
        lambda **kwargs: ("PASS_CLEAN", []),
    )
    args = SimpleNamespace(
        worktree=str(tmp_path),
        provider_env=str(provider_env),
        database=str(database),
        temporary_audit=str(temporary_audit),
        final_audit=str(final),
        session_id=SESSION_ID,
        expected_head="a" * 40,
        expected_runner_sha256="b" * 64,
        expected_supervisor_sha256="c" * 64,
        expected_python_sha256="d" * 64,
        input_price_cny_per_million="1",
        output_price_cny_per_million="2",
        approved_cost_limit_cny="4.10",
        execution_state="completed",
        execute_exit_code=0,
    )

    summary, exit_code = runner._seal(args)

    assert exit_code == runner.SAFE_EXIT_CODES["provider_contract_failed"]
    assert summary["result"] == "FAIL"
    assert summary["usage"] == {
        "status": "unavailable",
        "error_code": "usage_invalid",
    }
    pending = runner._pending_audit_path(final)
    retained_summary, retained_name, retained_bytes = (
        runner._read_verified_live_audit_directory(pending)
    )
    assert retained_summary == summary
    assert retained_name == fixture_path.name
    assert retained_bytes == fixture_bytes


def test_fixture_validation_returns_the_exact_validated_bytes(tmp_path: Path):
    from app.services.canonical_hash_service import canonical_sha256

    payload = _fixture(_calls())
    unhashed = dict(payload)
    unhashed.pop("fixture_sha256")
    payload["fixture_sha256"] = canonical_sha256(unhashed)
    data = runner.canonical_json_bytes(payload)
    fixture_path = tmp_path / "fixture.json"
    fixture_path.write_bytes(data)

    fixture, validated_bytes, file_sha, size = runner.validate_fixture(fixture_path)
    fixture_path.write_bytes(b'{"replacement":true}')

    assert fixture["fixture_sha256"] == payload["fixture_sha256"]
    assert validated_bytes == data
    assert file_sha == runner.sha256_bytes(data)
    assert size == len(data)


@pytest.mark.parametrize("mutation", ["duplicate_key", "pretty_printed"])
def test_fixture_validation_rejects_noncanonical_raw_bytes(
    mutation: str,
):
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    if mutation == "duplicate_key":
        fixture_bytes = fixture_bytes.replace(
            b'"provider":"openai_compatible"',
            (
                b'"provider":"PROVIDER_PRIVATE_METADATA_MARKER",'
                b'"provider":"openai_compatible"'
            ),
            1,
        )
        assert b"PROVIDER_PRIVATE_METADATA_MARKER" in fixture_bytes
    else:
        fixture_bytes = json.dumps(
            json.loads(fixture_bytes.decode("utf-8")),
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")

    with pytest.raises(runner.SafeRunnerError, match="fixture_not_canonical"):
        runner._validate_fixture_bytes(fixture_bytes)


@pytest.mark.parametrize("drift", ["dispatch", "calls", "usage"])
def test_live_audit_reader_rejects_summary_projection_drift(
    tmp_path: Path,
    drift: str,
):
    final = tmp_path / SESSION_ID
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = _live_summary_with_fixture(final, fixture_bytes)
    if drift == "dispatch":
        summary["dispatch"]["physical_dispatches"] = 0
    elif drift == "calls":
        summary["calls"] = []
    else:
        summary["usage"]["total_tokens"] = 0
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="audit_summary_fixture_reconciliation_failed",
    ):
        runner._read_verified_live_audit_directory(final)


def test_planning_contract_identity_freezes_v3_and_existing_token_limit():
    identity = runner._planning_contract_identity()

    assert identity["version"] == "phase4.rag.planning.contract.v3"
    assert identity["response_kind"] == "structure"
    assert len(identity["contract_sha256"]) == 64
    assert len(identity["contract_block_sha256"]) == 64
    assert 0 < identity["contract_block_utf8_bytes"] <= identity[
        "contract_block_max_utf8_bytes"
    ]
    assert identity["contract_block_max_utf8_bytes"] == 8625
    assert identity["initial_system_max_utf8_bytes"] == 9448
    assert identity["repair_system_max_utf8_bytes"] == 9448
    assert identity["single_complete_json_candidate"] is True
    assert len(identity["minimal_example_sha256"]) == 64
    assert identity["minimal_example_utf8_bytes"] <= identity[
        "maximum_canonical_utf8_bytes"
    ]
    assert identity["maximum_completion_tokens"] == 2200
    assert identity["planning_thinking_mode"] == "disabled"


def test_planning_contract_identity_rejects_second_complete_json_candidate(
    monkeypatch: pytest.MonkeyPatch,
):
    from app.agents import course_planning_contract

    original = course_planning_contract.render_planning_contract_block
    monkeypatch.setattr(
        course_planning_contract,
        "render_planning_contract_block",
        lambda bundle: original(bundle) + '\nSECOND_JSON={"unexpected":true}',
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="planning_contract_identity_invalid",
    ):
        runner._planning_contract_identity()


@pytest.mark.parametrize(
    "drift",
    [
        "version",
        "contract_sha256",
        "contract_block_sha256",
        "single_complete_json_candidate",
        "planning_thinking_mode",
    ],
)
def test_live_audit_reader_rejects_planning_contract_identity_drift(
    tmp_path: Path,
    drift: str,
):
    final = tmp_path / SESSION_ID
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = _live_summary_with_fixture(final, fixture_bytes)
    if drift == "version":
        summary["planning_contract"]["version"] = "phase4.rag.planning.contract.v1"
    elif drift == "contract_sha256":
        summary["planning_contract"]["contract_sha256"] = "0" * 64
    elif drift == "contract_block_sha256":
        summary["planning_contract"]["contract_block_sha256"] = "0" * 64
    elif drift == "planning_thinking_mode":
        summary["planning_contract"]["planning_thinking_mode"] = "enabled"
    else:
        summary["planning_contract"]["single_complete_json_candidate"] = False
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="audit_planning_contract_invalid",
    ):
        runner._read_verified_live_audit_directory(final)


@pytest.mark.parametrize("drift", ["result", "error_code", "issue"])
def test_live_audit_reader_rejects_unavailable_usage_claim_drift(
    tmp_path: Path,
    drift: str,
):
    calls = _calls()
    calls[1]["usage"] = {}
    fixture_bytes = _diagnostic_fixture_bytes(calls)
    final = tmp_path / SESSION_ID
    summary = _live_summary_with_fixture(final, fixture_bytes, result="FAIL")
    if drift == "result":
        summary["result"] = "PASS_CLEAN"
    elif drift == "error_code":
        summary["usage"]["error_code"] = "usage_missing"
    else:
        summary["issues"] = []
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="audit_summary_fixture_reconciliation_failed",
    ):
        runner._read_verified_live_audit_directory(final)


@pytest.mark.parametrize(
    "drift",
    [
        "issues",
        "execution_state",
        "execution_exit",
        "result_sequence",
        "task",
        "task_persistence",
        "agent_stages",
        "planning_meta",
        "artifacts",
        "artifact_boundary",
        "privacy_scan",
        "cost_approval",
        "provider_identity",
    ],
)
def test_live_audit_reader_rejects_incomplete_or_conflicting_pass_evidence(
    tmp_path: Path,
    drift: str,
):
    final = tmp_path / SESSION_ID
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = _live_summary_with_fixture(final, fixture_bytes)
    if drift == "issues":
        summary["issues"] = ["execute_process_failed"]
    elif drift == "execution_state":
        summary["execution"]["state"] = "timed_out"
    elif drift == "execution_exit":
        summary["execution"]["exit_code"] = -1
    elif drift == "result_sequence":
        summary["result"] = "PASS_REPAIRED"
    elif drift == "task":
        summary["task"]["status"] = "success"
    elif drift == "task_persistence":
        summary["task_persistence"]["evidence_pointer_present"] = True
    elif drift == "agent_stages":
        summary["agent_stages"]["planning"]["attempt_count"] = 2
    elif drift == "planning_meta":
        summary["planning_meta"]["fallback_used"] = True
    elif drift == "artifacts":
        summary["artifacts"]["course"] = 1
    elif drift == "artifact_boundary":
        summary["artifact_boundary"]["status"] = "NOT_VERIFIED"
    elif drift == "privacy_scan":
        summary["privacy_scan"]["fixture"] = "NOT_VERIFIED"
    elif drift == "cost_approval":
        summary["cost_approval"]["approved_cost_limit_cny"] = "5.00"
    else:
        summary["provider_identity_sha256"] = "invalid"
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
        audit_parent=final.parent,
        audit_parent_identity=runner._directory_identity(final.parent),
    )

    with pytest.raises(runner.SafeRunnerError):
        runner._read_verified_live_audit_directory(final)


def test_live_audit_reader_accepts_complete_repaired_pass_evidence(tmp_path: Path):
    final = tmp_path / SESSION_ID
    fixture_bytes = _diagnostic_fixture_bytes(_calls(repaired=True))
    summary = _live_summary_with_fixture(
        final,
        fixture_bytes,
        result="PASS_REPAIRED",
    )
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
        audit_parent=final.parent,
        audit_parent_identity=runner._directory_identity(final.parent),
    )

    retained, _, _ = runner._read_verified_live_audit_directory(final)

    assert retained["result"] == "PASS_REPAIRED"
    assert retained["issues"] == []


def test_live_audit_reader_rejects_fail_without_any_issue(tmp_path: Path):
    calls = _calls()
    calls[1]["usage"] = {}
    fixture_bytes = _diagnostic_fixture_bytes(calls)
    final = tmp_path / SESSION_ID
    summary = _live_summary_with_fixture(final, fixture_bytes, result="FAIL")
    summary["issues"] = []
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
        audit_parent=final.parent,
        audit_parent_identity=runner._directory_identity(final.parent),
    )

    with pytest.raises(runner.SafeRunnerError):
        runner._read_verified_live_audit_directory(final)


@pytest.mark.parametrize(
    ("fixture_bytes", "logs", "secrets", "additional"),
    [
        (b'{"safe":true}', "API_KEY_PRIVATE_MARKER", ("API_KEY_PRIVATE_MARKER",), ()),
        (b'{"messages":[]}', "", (), ()),
        (b'{"safe":true}', "", (), (b'{"raw_response":"private"}',)),
    ],
)
def test_privacy_scan_rejects_secret_structures_in_every_persisted_channel(
    fixture_bytes: bytes,
    logs: str,
    secrets: tuple[str, ...],
    additional: tuple[bytes, ...],
):
    with pytest.raises(runner.SafeRunnerError, match="privacy_scan_failed"):
        runner.privacy_scan(
            fixture_bytes=fixture_bytes,
            persisted_log_text=logs,
            secret_values=secrets,
            additional_bytes=additional,
        )


def test_binary_database_secret_scan_rejects_provider_or_prompt_bytes():
    with pytest.raises(runner.SafeRunnerError, match="privacy_scan_failed"):
        runner.binary_secret_scan(
            blobs=(b"SQLite payload API_KEY_PRIVATE_MARKER",),
            secret_values=("API_KEY_PRIVATE_MARKER",),
        )


@pytest.mark.parametrize("ensure_ascii", [False, True])
@pytest.mark.parametrize("embedded", [False, True])
def test_privacy_scans_reject_json_escaped_complete_prompt(
    ensure_ascii: bool,
    embedded: bool,
):
    prompt = 'SYSTEM_PRIVATE_MARKER\n{"课程": "RAG\\backend"}'
    persisted_value = f"PREFIX::{prompt}::SUFFIX" if embedded else prompt
    escaped_log = json.dumps(
        {"prompt_text": persisted_value},
        ensure_ascii=ensure_ascii,
    )

    with pytest.raises(runner.SafeRunnerError, match="privacy_scan_failed"):
        runner.privacy_scan(
            fixture_bytes=b'{"safe":true}',
            persisted_log_text=escaped_log,
            secret_values=(prompt,),
        )
    with pytest.raises(runner.SafeRunnerError, match="privacy_scan_failed"):
        runner.binary_secret_scan(
            blobs=(b"SQLite header" + escaped_log.encode("utf-8"),),
            secret_values=(prompt,),
        )


def test_atomic_retention_has_exact_manifest_and_no_partial_directory(tmp_path: Path):
    fixture = tmp_path / "planning-session.json"
    fixture.write_bytes(b'{"safe":true}')
    final_audit = tmp_path / "retained"
    summary = {"status": "PASS_CLEAN"}
    retained, retained_hash = runner.retain_safe_audit(
        fixture_path=fixture,
        final_audit=final_audit,
        summary=summary,
    )
    assert retained.read_bytes() == fixture.read_bytes()
    assert retained_hash == runner.sha256_bytes(fixture.read_bytes())
    assert {path.name for path in final_audit.iterdir()} == {
        fixture.name,
        "safe-summary.json",
        "SHA256SUMS.txt",
    }
    verified, fixture_name, fixture_bytes = runner._read_verified_audit_directory(final_audit)
    assert verified == summary
    assert fixture_name == fixture.name
    assert fixture_bytes == fixture.read_bytes()


def test_atomic_retention_failure_removes_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "retained"
    payloads = runner._audit_file_payloads(
        summary={"safe": True},
        fixture_name="fixture.json",
        fixture_bytes=b"{}",
    )
    calls = 0
    if os.name == "nt":
        original = runner._win_atomic_write_relative

        def fail_second(
            directory_handle: int,
            *,
            destination_leaf: str,
            data: bytes,
            retain_handle: bool = False,
        ):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("PRIVATE_RAW_FAILURE")
            return original(
                directory_handle,
                destination_leaf=destination_leaf,
                data=data,
                retain_handle=retain_handle,
            )

        monkeypatch.setattr(runner, "_win_atomic_write_relative", fail_second)
    else:
        original = runner._atomic_write_new

        def fail_second(path: Path, data: bytes):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("PRIVATE_RAW_FAILURE")
            return original(path, data)

        monkeypatch.setattr(runner, "_atomic_write_new", fail_second)
    with pytest.raises(OSError):
        runner._write_audit_directory_atomic(target=target, payloads=payloads)
    assert not target.exists()
    assert not target.with_name(f".{target.name}.tmp").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_atomic_audit_writer_pins_children_until_manifest_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "retained"
    staging = target.with_name(f".{target.name}.tmp")
    payloads = runner._audit_file_payloads(
        summary={"safe": "original"},
        fixture_name="fixture.json",
        fixture_bytes=b"{}",
    )
    displaced = tmp_path / "displaced-safe-summary.json"
    original_write = runner._win_atomic_write_relative
    swap_attempted = False
    swap_blocked = False

    def attempt_swap_after_write(
        directory_handle: int,
        *,
        destination_leaf: str,
        data: bytes,
        retain_handle: bool = False,
    ):
        nonlocal swap_attempted, swap_blocked
        result = original_write(
            directory_handle,
            destination_leaf=destination_leaf,
            data=data,
            retain_handle=retain_handle,
        )
        if destination_leaf == "safe-summary.json":
            swap_attempted = True
            try:
                os.rename(staging / destination_leaf, displaced)
            except OSError:
                swap_blocked = True
        return result

    monkeypatch.setattr(
        runner,
        "_win_atomic_write_relative",
        attempt_swap_after_write,
    )

    runner._write_audit_directory_atomic(target=target, payloads=payloads)

    summary, fixture_name, fixture_bytes = runner._read_verified_audit_directory(
        target
    )
    assert swap_attempted is True and swap_blocked is True
    assert summary == {"safe": "original"}
    assert fixture_name == "fixture.json" and fixture_bytes == b"{}"
    assert not displaced.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows publication race is platform-specific")
@pytest.mark.parametrize("mutation", ["overwrite", "replace"])
def test_atomic_audit_writer_rejects_child_mutation_at_directory_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
):
    target = tmp_path / "retained"
    staging = target.with_name(f".{target.name}.tmp")
    displaced = tmp_path / "displaced-safe-summary.json"
    payloads = runner._audit_file_payloads(
        summary={"safe": "original"},
        fixture_name="fixture.json",
        fixture_bytes=b"{}",
    )
    original_rename = runner._win_rename_handle
    mutated = False

    def mutate_before_directory_publish(*, handle, directory_handle, destination_leaf):
        nonlocal mutated
        if destination_leaf == target.name and not mutated:
            mutated = True
            child = staging / "safe-summary.json"
            if mutation == "replace":
                os.rename(child, displaced)
            child.write_bytes(b'{"safe":"altered"}')
        return original_rename(
            handle=handle,
            directory_handle=directory_handle,
            destination_leaf=destination_leaf,
        )

    monkeypatch.setattr(runner, "_win_rename_handle", mutate_before_directory_publish)

    with pytest.raises(runner.SafeRunnerError, match="retained_audit_publication_mismatch"):
        runner._write_audit_directory_atomic(target=target, payloads=payloads)

    assert mutated is True
    assert not target.exists()
    assert not staging.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows crash publication is platform-specific")
@pytest.mark.parametrize("stop_after_child", [1, 2, 3])
def test_atomic_audit_writer_process_kill_leaves_only_recoverable_staging(
    tmp_path: Path,
    stop_after_child: int,
):
    target = tmp_path / "retained"
    backend = Path(runner.__file__).resolve().parents[1]
    script = f"""
import os
import sys
sys.path.insert(0, {str(backend)!r})
from scripts import planning_only_live_acceptance as runner
target = runner.Path({str(target)!r})
payloads = runner._audit_file_payloads(
    summary={{"safe": "original"}},
    fixture_name="fixture.json",
    fixture_bytes=b"{{}}",
)
original = runner._win_atomic_write_relative
calls = 0
def terminate_after_write(directory_handle, *, destination_leaf, data, retain_handle=False):
    global calls
    result = original(
        directory_handle,
        destination_leaf=destination_leaf,
        data=data,
        retain_handle=retain_handle,
    )
    calls += 1
    if calls == {stop_after_child}:
        os._exit(79)
    return result
runner._win_atomic_write_relative = terminate_after_write
runner._write_audit_directory_atomic(target=target, payloads=payloads)
"""

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 79
    assert not target.exists()
    staging = target.with_name(f".{target.name}.tmp")
    assert staging.is_dir()
    if stop_after_child < 3:
        with pytest.raises(runner.SafeRunnerError):
            runner._read_verified_audit_directory(staging)
    else:
        summary, fixture_name, fixture_bytes = runner._read_verified_audit_directory(
            staging
        )
        assert summary == {"safe": "original"}
        assert fixture_name == "fixture.json"
        assert fixture_bytes == b"{}"


def _create_audit_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    for table in runner.ARTIFACT_TABLES:
        connection.execute(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)')
    connection.execute(
        "CREATE TABLE generation_task "
        "(id INTEGER PRIMARY KEY,status TEXT,error_message TEXT,"
        "result_course_id INTEGER,generation_options TEXT)"
    )
    connection.execute(
        "CREATE TABLE agent_log "
        "(id INTEGER PRIMARY KEY,task_id INTEGER,agent_key TEXT,status TEXT,"
        "input_data TEXT,output_data TEXT,summary TEXT,error_message TEXT)"
    )
    connection.execute(
        "INSERT INTO generation_task VALUES (1,'failed','safe_failure',NULL,?)",
        (json.dumps({"_task_meta": {"execution_mode": "live"}}),),
    )
    connection.commit()
    connection.close()


def _insert_expected_agent_logs(
    connection: sqlite3.Connection,
    *,
    task_id: int = 1,
    repaired: bool = False,
) -> None:
    expected = _database_audit(repaired=repaired)
    local_record = {
        "status": "success",
        "error_code": "",
        "source": "deterministic",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": "",
        "model_name": "",
        "attempt_count": 0,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": True,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    for agent_key in ("target_recognition", "diagnosis", "retrieval", "planning"):
        record = (
            local_record
            if agent_key in {"target_recognition", "retrieval"}
            else expected["stage_records"][agent_key]
        )
        meta = {
            key: value
            for key, value in record.items()
            if key not in {"status", "error_code"}
        }
        connection.execute(
            "INSERT INTO agent_log "
            "(task_id,agent_key,status,input_data,output_data,summary,error_message) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                task_id,
                agent_key,
                record["status"],
                "{}",
                json.dumps({"_agent_meta": meta}),
                "safe",
                record["error_code"],
            ),
        )


def _insert_early_diagnosis_failure_logs(
    connection: sqlite3.Connection,
    *,
    task_id: int = 1,
) -> None:
    local_meta = {
        "source": "deterministic",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": "",
        "model_name": "",
        "attempt_count": 0,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": True,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    diagnosis_meta = {
        "source": "",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": runner.EXPECTED_PROVIDER,
        "model_name": runner.EXPECTED_MODEL,
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": False,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    for agent_key, status, error_code, meta in (
        ("target_recognition", "success", "", local_meta),
        (
            "diagnosis",
            "failed",
            "schema_validation_failed",
            diagnosis_meta,
        ),
    ):
        connection.execute(
            "INSERT INTO agent_log "
            "(task_id,agent_key,status,input_data,output_data,summary,error_message) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                task_id,
                agent_key,
                status,
                "{}",
                json.dumps({"_agent_meta": meta}),
                "safe",
                error_code,
            ),
        )


def test_agent_log_audit_accepts_strict_early_diagnosis_failure_prefix(
    tmp_path: Path,
):
    database = tmp_path / "runtime.sqlite3"
    _create_audit_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE generation_task SET error_message='schema_validation_failed' "
        "WHERE id=1"
    )
    _insert_early_diagnosis_failure_logs(connection)
    connection.commit()
    connection.close()

    audited = runner.audit_database(database, task_id=1)

    assert set(audited["local_stage_records"]) == {"target_recognition"}
    assert set(audited["stage_records"]) == {"diagnosis"}
    assert audited["stage_records"]["diagnosis"] == {
        "status": "failed",
        "error_code": "schema_validation_failed",
        "source": "",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": runner.EXPECTED_PROVIDER,
        "model_name": runner.EXPECTED_MODEL,
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": False,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    assert audited["agent_totals"] == {
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
    }
    assert audited["planning_meta"] == {}


def test_seal_retains_validated_fixture_for_early_diagnosis_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final_parent = tmp_path / ".codex" / "audits"
    final_parent.mkdir(parents=True)
    final = final_parent / SESSION_ID
    temporary_audit = tmp_path / "temporary-audit"
    temporary_audit.mkdir()
    fixture_path = temporary_audit / f"{SESSION_ID}.json"
    fixture_bytes = _diagnostic_fixture_bytes(_calls()[:1])
    fixture_path.write_bytes(fixture_bytes)
    database = tmp_path / "runtime.sqlite3"
    _create_audit_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE generation_task SET id=?, error_message='schema_validation_failed' "
        "WHERE id=1",
        (TASK_ID,),
    )
    _insert_early_diagnosis_failure_logs(connection, task_id=TASK_ID)
    connection.commit()
    connection.close()
    provider_env = tmp_path / ".env"
    provider_env.write_text("safe", encoding="utf-8")
    provider_values = {
        "LLM_PROVIDER": runner.EXPECTED_PROVIDER,
        "OPENAI_COMPATIBLE_BASE_URL": runner.EXPECTED_PROVIDER_BASE_URL,
        "OPENAI_COMPATIBLE_MODEL": runner.EXPECTED_MODEL,
        "OPENAI_COMPATIBLE_API_KEY": "API_KEY_PRIVATE_MARKER",
    }
    preflight = {
        "provider_identity_sha256": "e" * 64,
        "runtime_identity": {
            "supervisor_sha256": "c" * 64,
            "python_executable_sha256": "d" * 64,
            "python_version": "test",
        },
        "cost": {"approved_cost_limit_cny": "4.10"},
        "knowledge_base": {"manifest_sha256": "f" * 64},
    }
    monkeypatch.setattr(runner, "_preflight_postrun", lambda args: preflight)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(runner, "parse_provider_env", lambda path: provider_values)
    monkeypatch.setattr(runner, "prepare_approved_python_path", lambda worktree: worktree)
    monkeypatch.setattr(runner, "validate_application_origins", lambda *args: None)
    monkeypatch.setattr(runner, "grounding_privacy_canary", lambda path: "GROUNDING_PRIVATE")
    monkeypatch.setattr(runner, "_unique_task_id", lambda path: TASK_ID)
    args = SimpleNamespace(
        worktree=str(tmp_path),
        provider_env=str(provider_env),
        database=str(database),
        temporary_audit=str(temporary_audit),
        final_audit=str(final),
        session_id=SESSION_ID,
        expected_head="a" * 40,
        expected_runner_sha256="b" * 64,
        expected_supervisor_sha256="c" * 64,
        expected_python_sha256="d" * 64,
        input_price_cny_per_million="1",
        output_price_cny_per_million="2",
        approved_cost_limit_cny="4.10",
        execution_state="completed",
        execute_exit_code=0,
    )

    summary, exit_code = runner._seal(args)

    assert exit_code == runner.SAFE_EXIT_CODES["provider_contract_failed"]
    assert summary["result"] == "FAIL"
    assert "planning_structure_not_accepted" in summary["issues"]
    assert summary["fixture"]["status"] == "validated"
    assert all(value == 0 for value in summary["artifacts"].values())
    pending = runner._pending_audit_path(final)
    retained_summary, retained_name, retained_bytes = (
        runner._read_verified_live_audit_directory(pending)
    )
    assert retained_summary == summary
    assert retained_name == fixture_path.name
    assert retained_bytes == fixture_bytes


@pytest.mark.parametrize("invalid_terminal", ["task_nonterminal", "stage_nonterminal"])
def test_agent_log_audit_rejects_nonterminal_short_prefix(
    tmp_path: Path,
    invalid_terminal: str,
):
    database = tmp_path / "runtime.sqlite3"
    _create_audit_database(database)
    connection = sqlite3.connect(database)
    _insert_early_diagnosis_failure_logs(connection)
    if invalid_terminal == "task_nonterminal":
        connection.execute(
            "UPDATE generation_task SET status='running' WHERE id=1"
        )
    else:
        connection.execute(
            "UPDATE agent_log SET status='success' "
            "WHERE task_id=1 AND agent_key='diagnosis'"
        )
    connection.commit()
    connection.close()

    with pytest.raises(runner.SafeRunnerError, match="agent_log_contract_invalid"):
        runner.audit_database(database, task_id=1)


@pytest.mark.parametrize(
    "invalid_log",
    [
        "extra",
        "empty_output",
        "invalid_json",
        "missing_meta",
        "local_attempt",
        "local_source",
        "local_order",
    ],
)
def test_agent_log_audit_rejects_any_non_planning_contract_row(
    tmp_path: Path,
    invalid_log: str,
):
    database = tmp_path / "runtime.sqlite3"
    _create_audit_database(database)
    connection = sqlite3.connect(database)
    _insert_expected_agent_logs(connection)
    if invalid_log == "extra":
        connection.execute(
            "INSERT INTO agent_log "
            "(task_id,agent_key,status,input_data,output_data,summary,error_message) "
            "VALUES (1,'course_content','success','{}',?,'safe','')",
            (json.dumps({"note": "UNEXPECTED_STAGE_EXECUTED"}),),
        )
    elif invalid_log == "empty_output":
        connection.execute(
            "UPDATE agent_log SET output_data='' "
            "WHERE task_id=1 AND agent_key='planning'"
        )
    elif invalid_log == "invalid_json":
        connection.execute(
            "UPDATE agent_log SET output_data='{' "
            "WHERE task_id=1 AND agent_key='planning'"
        )
    elif invalid_log == "missing_meta":
        connection.execute(
            "UPDATE agent_log SET output_data=? "
            "WHERE task_id=1 AND agent_key='planning'",
            (json.dumps({"safe": True}),),
        )
    elif invalid_log in {"local_attempt", "local_source"}:
        local_meta = {
            "source": "deterministic",
            "fallback_used": False,
            "fallback_reason": "",
            "model_provider": "",
            "model_name": "",
            "attempt_count": 0,
            "retry_count": 0,
            "repair_count": 0,
            "output_complete": True,
            "contributes_to_result": False,
            "synthetic_trace": False,
            "execution_mode": "live",
        }
        if invalid_log == "local_attempt":
            local_meta["attempt_count"] = 1
        else:
            local_meta["source"] = "llm"
        connection.execute(
            "UPDATE agent_log SET output_data=? "
            "WHERE task_id=1 AND agent_key='target_recognition'",
            (json.dumps({"_agent_meta": local_meta}),),
        )
    else:
        connection.execute(
            "UPDATE agent_log SET id=99 WHERE task_id=1 AND agent_key='target_recognition'"
        )
    connection.commit()
    connection.close()

    with pytest.raises(runner.SafeRunnerError, match="agent_log_contract_invalid"):
        runner.audit_database(database, task_id=1)


def test_artifact_audit_is_read_only_and_rejects_rows_or_evidence_pointer(tmp_path: Path):
    database = tmp_path / "runtime.sqlite3"
    _create_audit_database(database)
    connection = sqlite3.connect(database)
    _insert_expected_agent_logs(connection)
    connection.commit()
    connection.close()
    result = runner.audit_database(database, task_id=1)
    assert not any(result["artifact_counts"].values())
    assert set(result["local_stage_records"]) == {
        "target_recognition",
        "retrieval",
    }
    assert all(
        record["attempt_count"] == 0 and record["source"] == "deterministic"
        for record in result["local_stage_records"].values()
    )

    connection = sqlite3.connect(database)
    connection.execute("INSERT INTO course VALUES (1)")
    connection.commit()
    connection.close()
    with pytest.raises(runner.SafeRunnerError, match="artifact_boundary_failed"):
        runner.audit_database(database, task_id=1)


def test_prepare_python_path_rejects_preloaded_app_before_import(monkeypatch: pytest.MonkeyPatch):
    worktree = Path(runner.__file__).resolve().parents[2]
    monkeypatch.setitem(sys.modules, "app", ModuleType("app"))
    with pytest.raises(runner.SafeRunnerError, match="application_module_preloaded"):
        runner.prepare_approved_python_path(worktree)


def test_finalize_publishes_only_after_cleanup_and_is_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    codex = tmp_path / ".codex"
    audit_parent = codex / "audits"
    tmp_parent = codex / "tmp"
    audit_parent.mkdir(parents=True)
    tmp_parent.mkdir()
    final = audit_parent / SESSION_ID
    pending = runner._pending_audit_path(final)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = _live_summary_with_fixture(final, fixture_bytes)
    runner._write_audit_directory_atomic(
        target=pending,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(runner, "validate_git_baseline", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "validate_runtime_identity", lambda **kwargs: {})
    monkeypatch.setattr(runner, "_finalize_privacy_values", lambda worktree: ())
    args = SimpleNamespace(
        worktree=str(tmp_path),
        expected_head="a" * 40,
        expected_runner_sha256="b" * 64,
        expected_supervisor_sha256="c" * 64,
        expected_python_sha256="d" * 64,
        final_audit=str(final),
        session_id=SESSION_ID,
        cleanup_attempt_code="completed",
    )
    result, exit_code = runner._finalize(args)
    assert exit_code == 0
    assert result["cleanup"]["status"] == "completed"
    assert final.is_dir()
    assert not pending.exists()
    assert {path.name for path in final.iterdir()} == {
        "fixture.json",
        "safe-summary.json",
        "SHA256SUMS.txt",
    }
    second, second_code = runner._finalize(args)
    assert second == result
    assert second_code == 0


def test_finalize_cleanup_failure_forces_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    codex = tmp_path / ".codex"
    audit_parent = codex / "audits"
    session_root = codex / "tmp" / SESSION_ID
    audit_parent.mkdir(parents=True)
    session_root.mkdir(parents=True)
    final = audit_parent / SESSION_ID
    pending = runner._pending_audit_path(final)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = _live_summary_with_fixture(final, fixture_bytes)
    runner._write_audit_directory_atomic(
        target=pending,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(runner, "validate_git_baseline", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "validate_runtime_identity", lambda **kwargs: {})
    monkeypatch.setattr(runner, "_finalize_privacy_values", lambda worktree: ())
    args = SimpleNamespace(
        worktree=str(tmp_path),
        expected_head="a" * 40,
        expected_runner_sha256="b" * 64,
        expected_supervisor_sha256="c" * 64,
        expected_python_sha256="d" * 64,
        final_audit=str(final),
        session_id=SESSION_ID,
        cleanup_attempt_code="failed",
    )
    result, exit_code = runner._finalize(args)
    assert exit_code == runner.SAFE_EXIT_CODES["provider_contract_failed"]
    assert result["result"] == "FAIL"
    assert "cleanup_not_verified" in result["issues"]
    assert not final.exists()
    finalizing = final.with_name(f".{SESSION_ID}.finalizing")
    assert finalizing.is_dir()

    session_root.rmdir()
    args.cleanup_attempt_code = "completed"
    recovered, recovered_code = runner._finalize(args)
    assert recovered_code == 0
    assert recovered["result"] == "PASS_CLEAN"
    assert recovered["cleanup"]["status"] == "completed"
    assert "cleanup_not_verified" not in recovered["issues"]
    assert final.is_dir()
    assert not finalizing.exists()


def _finalize_test_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, SimpleNamespace, dict[str, object]]:
    codex = tmp_path / ".codex"
    (codex / "audits").mkdir(parents=True)
    (codex / "tmp").mkdir()
    final = codex / "audits" / SESSION_ID
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary: dict[str, object] = _live_summary_with_fixture(final, fixture_bytes)
    summary["cleanup"] = {
        "status": "completed",
        "attempt_code": "completed",
        "session_root_deleted": True,
        "database_deleted": True,
        "temporary_audit_deleted": True,
    }
    summary["finalization"] = {
        "status": "published",
        "automatic_provider_rerun": False,
        "planning_result_before_cleanup": summary["result"],
    }
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(runner, "validate_git_baseline", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "validate_runtime_identity", lambda **kwargs: {})
    monkeypatch.setattr(runner, "_finalize_privacy_values", lambda worktree: ())
    args = SimpleNamespace(
        worktree=str(tmp_path),
        expected_head="a" * 40,
        expected_runner_sha256="b" * 64,
        expected_supervisor_sha256="c" * 64,
        expected_python_sha256="d" * 64,
        final_audit=str(final),
        session_id=SESSION_ID,
        cleanup_attempt_code="completed",
    )
    return final, args, summary


def test_finalize_removes_stale_writer_staging_before_publishing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    pending = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(
        target=pending,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    stale = pending.with_name(f".{pending.name}.tmp")
    stale.mkdir()
    (stale / "partial").write_bytes(b"safe")

    result, exit_code = runner._finalize(args)

    assert exit_code == 0
    assert result["result"] == "PASS_CLEAN"
    assert final.is_dir()
    assert not stale.exists()
    assert not pending.exists()


def test_finalize_promotes_complete_pending_writer_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    pending = runner._pending_audit_path(final)
    staging = pending.with_name(f".{pending.name}.tmp")
    runner._write_audit_directory_atomic(
        target=staging,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )

    result, exit_code = runner._finalize(args)

    assert exit_code == 0
    assert result["result"] == "PASS_CLEAN"
    assert final.is_dir()
    assert not staging.exists()
    assert not pending.exists()


def test_recover_audit_promotes_complete_staging_without_touching_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    session_root = tmp_path / ".codex" / "tmp" / SESSION_ID
    session_root.mkdir()
    marker = session_root / "do-not-delete"
    marker.write_text("safe", encoding="utf-8")
    pending = runner._pending_audit_path(final)
    staging = pending.with_name(f".{pending.name}.tmp")
    runner._write_audit_directory_atomic(
        target=staging,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )

    result = runner._recover_audit(args)

    assert result["status"] == "AUDIT_READY_FOR_CLEANUP"
    assert result["verified_audit_states"] == ["pending"]
    assert pending.is_dir()
    assert not staging.exists()
    assert marker.read_text(encoding="utf-8") == "safe"


def _published_final_summary(summary: dict[str, object]) -> dict[str, object]:
    published = dict(summary)
    published["finalization"] = {
        "status": "published",
        "automatic_provider_rerun": False,
        "planning_result_before_cleanup": published["result"],
    }
    return published


def test_recover_audit_promotes_complete_final_publication_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    staging = final.with_name(f".{SESSION_ID}.tmp")
    published = _published_final_summary(summary)
    runner._write_audit_directory_atomic(
        target=staging,
        payloads=runner._audit_file_payloads(
            summary=published,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )

    result = runner._recover_audit(args)

    assert result["status"] == "FINAL_ALREADY_VERIFIED"
    assert final.is_dir()
    assert not staging.exists()
    retained, _, retained_fixture = runner._read_verified_live_audit_directory(final)
    assert retained == published
    assert retained_fixture == fixture_bytes


@pytest.mark.skipif(os.name != "nt", reason="Windows promotion race is platform-specific")
@pytest.mark.parametrize("publication_kind", ["pending", "finalizing", "final"])
@pytest.mark.parametrize("mutation", ["overwrite", "replace"])
def test_writer_staging_promotion_rejects_alternate_valid_child_structure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publication_kind: str,
    mutation: str,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    if publication_kind == "pending":
        target = runner._pending_audit_path(final)
        source = target.with_name(f".{target.name}.tmp")
        require_final = False
        original_summary = summary
    elif publication_kind == "finalizing":
        target = final.with_name(f".{SESSION_ID}.finalizing")
        source = target.with_name(f".{target.name}.tmp")
        require_final = False
        original_summary = summary
    else:
        target = final
        source = final.with_name(f".{SESSION_ID}.tmp")
        require_final = True
        original_summary = _published_final_summary(summary)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    runner._write_audit_directory_atomic(
        target=source,
        payloads=runner._audit_file_payloads(
            summary=original_summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )
    alternate_summary = copy.deepcopy(original_summary)
    alternate_summary["provider_identity_sha256"] = "f" * 64
    alternate_payloads = runner._audit_file_payloads(
        summary=alternate_summary,
        fixture_name="fixture.json",
        fixture_bytes=fixture_bytes,
    )
    displaced = tmp_path / f"displaced-{publication_kind}-{mutation}"
    original_rename = runner._win_rename_handle
    mutated = False

    def mutate_before_promotion(*, handle, directory_handle, destination_leaf):
        nonlocal mutated
        if destination_leaf == target.name and not mutated:
            mutated = True
            if mutation == "replace":
                displaced.mkdir()
            for name, data in alternate_payloads.items():
                child = source / name
                if mutation == "replace":
                    os.rename(child, displaced / name)
                child.write_bytes(data)
        return original_rename(
            handle=handle,
            directory_handle=directory_handle,
            destination_leaf=destination_leaf,
        )

    monkeypatch.setattr(runner, "_win_rename_handle", mutate_before_promotion)
    audit_parent = final.parent
    audit_parent_identity = runner._directory_identity(audit_parent)

    with pytest.raises(runner.SafeRunnerError, match="finalization_staging_promotion_failed"):
        runner._reconcile_writer_staging(
            staging=source,
            target=target,
            args=args,
            privacy_values=(),
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            require_final_publication=require_final,
        )

    assert mutated is True
    assert not target.exists()
    assert not source.exists()
    if publication_kind == "final":
        with pytest.raises(runner.SafeRunnerError):
            runner._recover_audit(args)
        assert not final.exists()


def test_recover_audit_rejects_nonpublished_final_staging_without_deleting_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    summary.pop("finalization")
    staging = final.with_name(f".{SESSION_ID}.tmp")
    runner._write_audit_directory_atomic(
        target=staging,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )

    with pytest.raises(runner.SafeRunnerError, match="final_publication_summary_invalid"):
        runner._recover_audit(args)

    assert staging.is_dir()
    assert not final.exists()


def test_recover_audit_rejects_existing_final_without_publication_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    summary.pop("finalization")
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )

    with pytest.raises(runner.SafeRunnerError, match="final_publication_summary_invalid"):
        runner._recover_audit(args)

    assert final.is_dir()


def test_final_publication_promotion_fails_closed_if_audit_parent_is_replaced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    audit_parent = final.parent
    audit_parent_identity = runner._directory_identity(audit_parent)
    staging = final.with_name(f".{SESSION_ID}.tmp")
    runner._write_audit_directory_atomic(
        target=staging,
        payloads=runner._audit_file_payloads(
            summary=_published_final_summary(summary),
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    displaced_parent = audit_parent.with_name("audits-displaced")
    original_reader = runner._read_verified_live_audit_directory
    replaced = False

    def replace_parent_after_read(path: Path, **kwargs):
        nonlocal replaced
        result = original_reader(path, **kwargs)
        if path == staging and not replaced:
            replaced = True
            os.rename(audit_parent, displaced_parent)
            audit_parent.mkdir()
        return result

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        replace_parent_after_read,
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        runner._reconcile_writer_staging(
            staging=staging,
            target=final,
            args=args,
            privacy_values=(),
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            require_final_publication=True,
        )

    assert not final.exists()
    assert (displaced_parent / staging.name).is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_atomic_audit_create_rejects_parent_swap_before_handle_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    audit_parent = tmp_path / "audits"
    audit_parent.mkdir()
    audit_parent_identity = runner._directory_identity(audit_parent)
    target = audit_parent / SESSION_ID
    displaced_parent = tmp_path / "audits-displaced"
    original_open = runner._win_open_verified_directory_handle
    swapped = False

    def swap_before_pin(path: Path, **kwargs):
        nonlocal swapped
        if path == audit_parent and not swapped:
            os.rename(audit_parent, displaced_parent)
            audit_parent.mkdir()
            swapped = True
        return original_open(path, **kwargs)

    monkeypatch.setattr(runner, "_win_open_verified_directory_handle", swap_before_pin)

    with pytest.raises((OSError, runner.SafeRunnerError)):
        runner._write_audit_directory_atomic(
            target=target,
            payloads=runner._audit_file_payloads(
                summary={"safe": True},
                fixture_name=None,
                fixture_bytes=None,
            ),
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
        )

    assert swapped is True
    assert list(audit_parent.iterdir()) == []
    assert list(displaced_parent.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_audit_cleanup_refuses_child_swapped_after_identity_capture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    audit_parent = tmp_path / "audits"
    audit_parent.mkdir()
    target = audit_parent / SESSION_ID
    runner._write_audit_directory_atomic(
        target=target,
        payloads=runner._audit_file_payloads(
            summary={"safe": True},
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    parent_identity = runner._directory_identity(audit_parent)
    target_identity = runner._directory_identity(target)
    original_relative_open = runner._win_open_relative_handle
    swapped_leaf: str | None = None
    displaced_child: Path | None = None

    def swap_child_before_delete(directory_handle: int, leaf: str, **kwargs):
        nonlocal displaced_child, swapped_leaf
        if (
            kwargs.get("directory") is False
            and kwargs.get("delete_access") is True
            and swapped_leaf is None
        ):
            swapped_leaf = leaf
            displaced_child = audit_parent / f"displaced-{leaf}"
            os.rename(target / leaf, displaced_child)
            (target / leaf).write_text("EXTERNAL_FILE_MUST_SURVIVE", encoding="utf-8")
        return original_relative_open(directory_handle, leaf, **kwargs)

    monkeypatch.setattr(runner, "_win_open_relative_handle", swap_child_before_delete)

    assert (
        runner._remove_audit_directory_nonrecursive(
            target,
            audit_parent=audit_parent,
            audit_parent_identity=parent_identity,
            expected_directory_identity=target_identity,
        )
        is False
    )
    assert swapped_leaf is not None and displaced_child is not None
    assert (target / swapped_leaf).read_text(encoding="utf-8") == (
        "EXTERNAL_FILE_MUST_SURVIVE"
    )
    assert displaced_child.is_file()

    (target / swapped_leaf).unlink()
    os.rename(displaced_child, target / swapped_leaf)
    assert runner._remove_audit_directory_nonrecursive(
        target,
        audit_parent=audit_parent,
        audit_parent_identity=parent_identity,
        expected_directory_identity=target_identity,
    )
    assert not target.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_verified_audit_reader_blocks_directory_aba_while_handle_is_pinned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "audit"
    displaced = tmp_path / "audit-displaced"
    runner._write_audit_directory_atomic(
        target=target,
        payloads=runner._audit_file_payloads(
            summary={"source": "original"},
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    original_open = runner._win_open_relative_read_stream
    swap_attempted = False
    swap_blocked = False

    def attempt_directory_swap(directory_handle: int, leaf: str):
        nonlocal swap_attempted, swap_blocked
        if not swap_attempted:
            swap_attempted = True
            try:
                os.rename(target, displaced)
            except OSError:
                swap_blocked = True
        return original_open(directory_handle, leaf)

    monkeypatch.setattr(
        runner,
        "_win_open_relative_read_stream",
        attempt_directory_swap,
    )

    summary, fixture_name, fixture_bytes = runner._read_verified_audit_directory(
        target
    )

    assert swap_attempted is True
    assert swap_blocked is True
    assert summary == {"source": "original"}
    assert fixture_name is None and fixture_bytes is None
    assert target.is_dir()
    assert not displaced.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_residual_cleanup_rejects_replacement_after_identity_capture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    payloads = runner._audit_file_payloads(
        summary=summary,
        fixture_name="fixture.json",
        fixture_bytes=fixture_bytes,
    )
    residual = runner._pending_audit_path(final)
    replacement = final.parent / "replacement-audit"
    displaced = final.parent / "displaced-original-audit"
    runner._write_audit_directory_atomic(target=residual, payloads=payloads)
    runner._write_audit_directory_atomic(target=replacement, payloads=payloads)
    audit_parent_identity = runner._directory_identity(final.parent)
    original_identity = runner._directory_identity
    swapped = False

    def swap_after_identity_capture(path: Path):
        nonlocal swapped
        identity = original_identity(path)
        if path == residual and not swapped:
            os.rename(residual, displaced)
            os.rename(replacement, residual)
            swapped = True
        return identity

    monkeypatch.setattr(runner, "_directory_identity", swap_after_identity_capture)

    with pytest.raises(
        runner.SafeRunnerError,
        match="finalization_residual_identity_mismatch",
    ):
        runner._remove_reconciled_residual(
            residual=residual,
            args=args,
            privacy_values=(),
            final_fixture_name="fixture.json",
            final_fixture_bytes=fixture_bytes,
            audit_parent=final.parent,
            audit_parent_identity=audit_parent_identity,
        )

    assert swapped is True
    assert residual.is_dir()
    assert displaced.is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_residual_cleanup_rejects_child_aba_after_verified_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    residual = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(
        target=residual,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )
    victim = final.parent / "external-victim.txt"
    victim.write_text("EXTERNAL_VICTIM_MUST_SURVIVE", encoding="utf-8")
    displaced = final.parent / "validated-safe-summary.json"
    original_reader = runner._read_verified_live_audit_directory
    swapped = False

    def swap_child_after_verified_read(path: Path, **kwargs):
        nonlocal swapped
        result = original_reader(path, **kwargs)
        if path == residual and not swapped:
            os.rename(residual / "safe-summary.json", displaced)
            os.rename(victim, residual / "safe-summary.json")
            swapped = True
        return result

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_child_after_verified_read,
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="finalization_residual_cleanup_failed",
    ):
        runner._remove_reconciled_residual(
            residual=residual,
            args=args,
            privacy_values=(),
            final_fixture_name="fixture.json",
            final_fixture_bytes=fixture_bytes,
            audit_parent=final.parent,
            audit_parent_identity=runner._directory_identity(final.parent),
        )

    assert swapped is True
    assert residual.is_dir()
    assert (residual / "safe-summary.json").read_text(encoding="utf-8") == (
        "EXTERNAL_VICTIM_MUST_SURVIVE"
    )
    assert displaced.is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_no_fixture_fail_residual_keeps_child_identities_for_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, _ = _finalize_test_context(tmp_path, monkeypatch)
    summary = {
        **_live_summary_required("FAIL"),
        "diagnostic_session_id": SESSION_ID,
        "baseline_commit": args.expected_head,
        "runner_sha256": args.expected_runner_sha256,
        "supervisor_sha256": args.expected_supervisor_sha256,
        "python_executable_sha256": args.expected_python_sha256,
        "issues": ["fixture_unavailable"],
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
    }
    residual = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(
        target=residual,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    victim = final.parent / "no-fixture-external-victim.txt"
    victim.write_text("NO_FIXTURE_VICTIM_MUST_SURVIVE", encoding="utf-8")
    displaced = final.parent / "no-fixture-validated-summary.json"
    original_reader = runner._read_verified_live_audit_directory
    exported_identities: dict[str, tuple[int, int]] = {}

    def swap_child_after_verified_read(path: Path, **kwargs):
        result = original_reader(path, **kwargs)
        exported_identities.update(kwargs["verified_child_identities_out"])
        os.rename(residual / "safe-summary.json", displaced)
        os.rename(victim, residual / "safe-summary.json")
        return result

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_child_after_verified_read,
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="finalization_residual_cleanup_failed",
    ):
        runner._remove_reconciled_residual(
            residual=residual,
            args=args,
            privacy_values=(),
            final_fixture_name=None,
            final_fixture_bytes=None,
            audit_parent=final.parent,
            audit_parent_identity=runner._directory_identity(final.parent),
        )

    assert set(exported_identities) == {"safe-summary.json", "SHA256SUMS.txt"}
    assert (residual / "safe-summary.json").read_text(encoding="utf-8") == (
        "NO_FIXTURE_VICTIM_MUST_SURVIVE"
    )
    assert displaced.is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
@pytest.mark.parametrize("cleanup_kind", ["staging", "residual"])
def test_invalid_audit_cleanup_rejects_child_swap_after_failed_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup_kind: str,
):
    final, args, _ = _finalize_test_context(tmp_path, monkeypatch)
    candidate = (
        final.with_name(f".{final.name}.tmp")
        if cleanup_kind == "staging"
        else runner._pending_audit_path(final)
    )
    runner._write_audit_directory_atomic(
        target=candidate,
        payloads=runner._audit_file_payloads(
            summary={"invalid_live_contract": True},
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    victim = final.parent / f"{cleanup_kind}-invalid-external-victim.txt"
    victim.write_text("INVALID_AUDIT_VICTIM_MUST_SURVIVE", encoding="utf-8")
    displaced = final.parent / f"{cleanup_kind}-invalid-safe-summary.json"
    original_reader = runner._read_verified_live_audit_directory
    failed_read_swapped = False

    def swap_child_after_failed_read(path: Path, **kwargs):
        nonlocal failed_read_swapped
        try:
            return original_reader(path, **kwargs)
        except runner.SafeRunnerError:
            if path == candidate and not failed_read_swapped:
                os.rename(candidate / "safe-summary.json", displaced)
                os.rename(victim, candidate / "safe-summary.json")
                failed_read_swapped = True
            raise

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_child_after_failed_read,
    )

    expected_error = (
        "finalization_staging_cleanup_failed"
        if cleanup_kind == "staging"
        else "finalization_residual_cleanup_failed"
    )
    with pytest.raises(runner.SafeRunnerError, match=expected_error):
        if cleanup_kind == "staging":
            runner._reconcile_writer_staging(
                staging=candidate,
                target=final,
                args=args,
                privacy_values=(),
                audit_parent=final.parent,
                audit_parent_identity=runner._directory_identity(final.parent),
            )
        else:
            runner._remove_reconciled_residual(
                residual=candidate,
                args=args,
                privacy_values=(),
                final_fixture_name=None,
                final_fixture_bytes=None,
                audit_parent=final.parent,
                audit_parent_identity=runner._directory_identity(final.parent),
            )

    assert failed_read_swapped is True
    assert (candidate / "safe-summary.json").read_text(encoding="utf-8") == (
        "INVALID_AUDIT_VICTIM_MUST_SURVIVE"
    )
    assert displaced.is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_finalize_pending_read_failure_rejects_child_swap_before_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, _ = _finalize_test_context(tmp_path, monkeypatch)
    pending = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(
        target=pending,
        payloads=runner._audit_file_payloads(
            summary={"invalid_live_contract": True},
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    victim = final.parent / "pending-invalid-external-victim.txt"
    victim.write_text("PENDING_INVALID_VICTIM_MUST_SURVIVE", encoding="utf-8")
    displaced = final.parent / "pending-invalid-safe-summary.json"
    original_reader = runner._read_verified_live_audit_directory
    failed_read_swapped = False

    def swap_child_after_failed_read(path: Path, **kwargs):
        nonlocal failed_read_swapped
        try:
            return original_reader(path, **kwargs)
        except runner.SafeRunnerError:
            if path == pending and not failed_read_swapped:
                os.rename(pending / "safe-summary.json", displaced)
                os.rename(victim, pending / "safe-summary.json")
                failed_read_swapped = True
            raise

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_child_after_failed_read,
    )

    with pytest.raises(runner.SafeRunnerError, match="pending_audit_cleanup_failed"):
        runner._finalize(args)

    assert failed_read_swapped is True
    assert (pending / "safe-summary.json").read_text(encoding="utf-8") == (
        "PENDING_INVALID_VICTIM_MUST_SURVIVE"
    )
    assert displaced.is_file()


def test_reconcile_missing_staging_still_revalidates_frozen_parent_identity(
    tmp_path: Path,
):
    audit_parent = tmp_path / "audits"
    audit_parent.mkdir()
    staging = audit_parent / ".missing.tmp"
    target = audit_parent / "target"

    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        runner._reconcile_writer_staging(
            staging=staging,
            target=target,
            args=SimpleNamespace(),
            privacy_values=(),
            audit_parent=audit_parent,
            audit_parent_identity=(0, 0),
        )

    assert not staging.exists()
    assert not target.exists()


@pytest.mark.parametrize("entrypoint", ["recover", "finalize"])
def test_existing_final_fast_path_rejects_parent_swap_after_no_staging_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entrypoint: str,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    payloads = runner._audit_file_payloads(
        summary=summary,
        fixture_name="fixture.json",
        fixture_bytes=fixture_bytes,
    )
    runner._write_audit_directory_atomic(target=final, payloads=payloads)
    audit_parent = final.parent
    displaced_parent = audit_parent.with_name("audits-displaced")
    original_reconcile = runner._reconcile_writer_staging
    reconcile_calls = 0

    def swap_parent_after_no_staging_check(**kwargs):
        nonlocal reconcile_calls
        reconcile_calls += 1
        original_reconcile(**kwargs)
        if reconcile_calls == 1:
            os.rename(audit_parent, displaced_parent)
            audit_parent.mkdir()
            runner._write_audit_directory_atomic(target=final, payloads=payloads)

    monkeypatch.setattr(
        runner,
        "_reconcile_writer_staging",
        swap_parent_after_no_staging_check,
    )

    operation = runner._recover_audit if entrypoint == "recover" else runner._finalize
    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        operation(args)

    assert reconcile_calls == 1
    assert (displaced_parent / SESSION_ID).is_dir()
    assert final.is_dir()


@pytest.mark.parametrize("entrypoint", ["recover", "finalize"])
def test_existing_final_fast_path_rejects_parent_swap_inside_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entrypoint: str,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    audit_parent = final.parent
    displaced_parent = audit_parent.with_name("audits-reader-displaced")
    original_reader = runner._read_verified_live_audit_directory
    swapped = False

    def swap_parent_after_final_read(path: Path, **kwargs):
        nonlocal swapped
        result = original_reader(path, **kwargs)
        if path == final and not swapped:
            swapped = True
            os.rename(audit_parent, displaced_parent)
            audit_parent.mkdir()
        return result

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_parent_after_final_read,
    )

    operation = runner._recover_audit if entrypoint == "recover" else runner._finalize
    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        operation(args)

    assert swapped is True
    assert (displaced_parent / SESSION_ID).is_dir()
    assert not final.exists()


@pytest.mark.parametrize("candidate_name", ["pending", "finalizing"])
def test_recover_candidate_reader_rejects_parent_swap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    candidate_name: str,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    candidate = (
        runner._pending_audit_path(final)
        if candidate_name == "pending"
        else final.with_name(f".{SESSION_ID}.finalizing")
    )
    runner._write_audit_directory_atomic(
        target=candidate,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    audit_parent = final.parent
    displaced_parent = audit_parent.with_name(f"audits-{candidate_name}-displaced")
    original_reader = runner._read_verified_live_audit_directory
    swapped = False

    def swap_parent_after_candidate_read(path: Path, **kwargs):
        nonlocal swapped
        result = original_reader(path, **kwargs)
        if path == candidate and not swapped:
            swapped = True
            os.rename(audit_parent, displaced_parent)
            audit_parent.mkdir()
        return result

    monkeypatch.setattr(
        runner,
        "_read_verified_live_audit_directory",
        swap_parent_after_candidate_read,
    )

    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        runner._recover_audit(args)

    assert swapped is True
    assert (displaced_parent / candidate.name).is_dir()


def test_guarded_audit_removal_rejects_parent_identity_drift_before_unlink(
    tmp_path: Path,
):
    audit_parent = tmp_path / "audits"
    audit_parent.mkdir()
    residual = audit_parent / "residual"
    residual.mkdir()
    marker = residual / "safe-summary.json"
    marker.write_text("safe", encoding="utf-8")
    wrong_identity = (0, 0)

    with pytest.raises(
        runner.SafeRunnerError,
        match="approved_audit_parent_identity_changed",
    ):
        runner._remove_audit_directory_nonrecursive(
            residual,
            audit_parent=audit_parent,
            audit_parent_identity=wrong_identity,
        )

    assert marker.read_text(encoding="utf-8") == "safe"


def test_recover_audit_rejects_partial_staging_without_touching_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, _ = _finalize_test_context(tmp_path, monkeypatch)
    session_root = tmp_path / ".codex" / "tmp" / SESSION_ID
    session_root.mkdir()
    marker = session_root / "do-not-delete"
    marker.write_text("safe", encoding="utf-8")
    pending = runner._pending_audit_path(final)
    staging = pending.with_name(f".{pending.name}.tmp")
    staging.mkdir()
    (staging / "partial").write_text("safe", encoding="utf-8")

    with pytest.raises(runner.SafeRunnerError, match="recoverable_audit_missing"):
        runner._recover_audit(args)

    assert not staging.exists()
    assert marker.read_text(encoding="utf-8") == "safe"


def test_finalize_never_mutates_supervisor_owned_attempt_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    pending = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(
        target=pending,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    attempt_lock = final.with_name(f".{SESSION_ID}.attempted")
    attempt_lock.write_text("supervisor-exclusive-owner", encoding="utf-8")

    result, exit_code = runner._finalize(args)

    assert exit_code == 0
    assert result["result"] == "PASS_CLEAN"
    assert final.is_dir()
    assert attempt_lock.read_text(encoding="utf-8") == "supervisor-exclusive-owner"


def test_finalize_recovers_verified_finalizing_directory_after_interruption(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    finalizing = final.with_name(f".{SESSION_ID}.finalizing")
    runner._write_audit_directory_atomic(
        target=finalizing,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    attempt_lock = final.with_name(f".{SESSION_ID}.attempted")
    attempt_lock.write_text(
        f"session={SESSION_ID};head={'a' * 40}",
        encoding="utf-8",
    )

    result, exit_code = runner._finalize(args)

    assert exit_code == 0
    assert result["result"] == summary["result"]
    assert result["cleanup"]["status"] == "completed"
    assert result["finalization"]["planning_result_before_cleanup"] == "PASS_CLEAN"
    assert final.is_dir()
    assert not finalizing.exists()
    assert attempt_lock.exists()


def test_verified_audit_reader_uses_one_immutable_read_per_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "audit"
    runner._write_audit_directory_atomic(
        target=target,
        payloads=runner._audit_file_payloads(
            summary={"safe": True},
            fixture_name="fixture.json",
            fixture_bytes=_valid_diagnostic_fixture_bytes(),
        ),
    )
    read_counts: dict[str, int] = {}
    if os.name == "nt":
        original_open = runner._win_open_relative_read_stream

        def counted_open(directory_handle: int, leaf: str):
            read_counts[leaf] = read_counts.get(leaf, 0) + 1
            return original_open(directory_handle, leaf)

        monkeypatch.setattr(runner, "_win_open_relative_read_stream", counted_open)
    else:
        original_read = Path.read_bytes

        def counted_read(path: Path) -> bytes:
            if path.parent == target:
                read_counts[path.name] = read_counts.get(path.name, 0) + 1
            return original_read(path)

        monkeypatch.setattr(Path, "read_bytes", counted_read)
    runner._read_verified_audit_directory(target)

    assert read_counts == {
        "fixture.json": 1,
        "safe-summary.json": 1,
        "SHA256SUMS.txt": 1,
    }


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("file_name", "other.json"),
        ("file_sha256", "0" * 64),
        ("retained_sha256", "0" * 64),
        ("internal_fixture_sha256", "0" * 64),
        ("size_bytes", 1),
        ("retained_file", "C:\\outside\\fixture.json"),
    ],
)
def test_live_audit_reader_rejects_summary_fixture_claim_drift(
    tmp_path: Path,
    field: str,
    invalid_value: object,
):
    final = tmp_path / SESSION_ID
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    summary = {
        **_live_summary_required("PASS_CLEAN"),
        "diagnostic_session_id": SESSION_ID,
        "fixture": _fixture_summary(final, fixture_bytes),
    }
    summary["fixture"][field] = invalid_value
    runner._write_audit_directory_atomic(
        target=final,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )

    with pytest.raises(runner.SafeRunnerError, match="audit_fixture_summary_mismatch"):
        runner._read_verified_live_audit_directory(final)


def test_live_audit_reader_rejects_pass_without_fixture_and_extra_fixture(
    tmp_path: Path,
):
    missing = tmp_path / "missing"
    missing_summary = {
        **_live_summary_required("PASS_CLEAN"),
        "diagnostic_session_id": SESSION_ID,
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
    }
    runner._write_audit_directory_atomic(
        target=missing,
        payloads=runner._audit_file_payloads(
            summary=missing_summary,
            fixture_name=None,
            fixture_bytes=None,
        ),
    )
    with pytest.raises(runner.SafeRunnerError, match="audit_fixture_summary_invalid"):
        runner._read_verified_live_audit_directory(missing)

    extra = tmp_path / "extra"
    fixture_bytes = _valid_diagnostic_fixture_bytes()
    extra_summary = {
        **_live_summary_required("FAIL"),
        "diagnostic_session_id": SESSION_ID,
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
    }
    runner._write_audit_directory_atomic(
        target=extra,
        payloads=runner._audit_file_payloads(
            summary=extra_summary,
            fixture_name="fixture.json",
            fixture_bytes=fixture_bytes,
        ),
    )
    with pytest.raises(runner.SafeRunnerError, match="audit_fixture_summary_mismatch"):
        runner._read_verified_live_audit_directory(extra)


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("dispatch", {"physical_dispatches": 1}),
        ("calls", []),
        ("usage", {"total_tokens": 1}),
        ("task", {"task_id": 1}),
        ("artifacts", {"course": 0}),
    ],
)
def test_live_audit_reader_rejects_evidence_claims_without_fixture(
    tmp_path: Path,
    claim: str,
    value: object,
):
    target = tmp_path / claim
    summary = {
        **_live_summary_required("FAIL"),
        "diagnostic_session_id": SESSION_ID,
        "issues": ["fixture_unavailable"],
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
        claim: value,
    }
    runner._write_audit_directory_atomic(
        target=target,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name=None,
            fixture_bytes=None,
        ),
    )

    with pytest.raises(runner.SafeRunnerError, match="audit_fixture_summary_invalid"):
        runner._read_verified_live_audit_directory(target)


@pytest.mark.parametrize("issues", [None, [], ["UNSAFE"], [1]])
def test_live_audit_reader_requires_safe_issue_codes_without_fixture(
    tmp_path: Path,
    issues: object,
):
    target = tmp_path / "audit"
    summary = {
        **_live_summary_required("FAIL"),
        "diagnostic_session_id": SESSION_ID,
        "issues": issues,
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
    }
    runner._write_audit_directory_atomic(
        target=target,
        payloads=runner._audit_file_payloads(
            summary=summary,
            fixture_name=None,
            fixture_bytes=None,
        ),
    )

    with pytest.raises(runner.SafeRunnerError, match="audit_fixture_summary_invalid"):
        runner._read_verified_live_audit_directory(target)


def test_seal_rejects_unapproved_audit_parent_before_safe_failure_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / ".codex" / "audits").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    args = SimpleNamespace(
        final_audit=str(outside / SESSION_ID),
        session_id=SESSION_ID,
    )

    with pytest.raises(runner.SafeRunnerError, match="final_audit_path_invalid"):
        runner._seal(args)

    assert not tuple(outside.iterdir())


def test_audit_reader_rejects_noncanonical_duplicate_key_summary(tmp_path: Path):
    target = tmp_path / "audit"
    target.mkdir()
    summary = {
        **_live_summary_required("FAIL"),
        "diagnostic_session_id": SESSION_ID,
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": runner.FIXTURE_SIZE_LIMIT_BYTES,
        },
        "note": "safe",
    }
    canonical = runner.canonical_json_bytes(summary)
    raw_summary = canonical.replace(
        b'"note":"safe"',
        b'"note":"PROMPT_PRIVATE_MARKER","note":"safe"',
    )
    assert b"PROMPT_PRIVATE_MARKER" in raw_summary
    (target / "safe-summary.json").write_bytes(raw_summary)
    manifest = (
        f"{runner.sha256_bytes(raw_summary)}  safe-summary.json\n"
    ).encode("ascii")
    (target / "SHA256SUMS.txt").write_bytes(manifest)

    with pytest.raises(runner.SafeRunnerError, match="pending_audit_summary_not_canonical"):
        runner._read_verified_audit_directory(target)


def test_finalize_existing_result_cleans_verified_residuals_and_attempt_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    final, args, summary = _finalize_test_context(tmp_path, monkeypatch)
    payloads = runner._audit_file_payloads(
        summary=summary,
        fixture_name="fixture.json",
        fixture_bytes=_valid_diagnostic_fixture_bytes(),
    )
    runner._write_audit_directory_atomic(target=final, payloads=payloads)
    pending = runner._pending_audit_path(final)
    runner._write_audit_directory_atomic(target=pending, payloads=payloads)
    attempt_lock = final.with_name(f".{SESSION_ID}.attempted")
    attempt_lock.write_text(
        f"session={SESSION_ID};head={'a' * 40}",
        encoding="utf-8",
    )

    result, exit_code = runner._finalize(args)

    assert exit_code == 0
    assert result == summary
    assert final.is_dir()
    assert not pending.exists()
    assert attempt_lock.exists()


def test_supervisor_has_one_execute_path_and_nonrecursive_cleanup_contract():
    source = (
        Path(runner.__file__).with_name("Invoke-PlanningOnlyLiveAcceptance.ps1")
    ).read_text(encoding="utf-8")
    assert source.count("Get-LiveArguments -Command 'execute'") == 1
    assert "-Recurse" not in source
    assert "[System.IO.File]::Delete($filePath)" not in source
    assert "[System.IO.Directory]::Delete($directoryPath, $false)" not in source
    assert "[System.IO.Directory]::Delete($resolvedRoot, $false)" not in source
    assert "Remove-Item -LiteralPath $resolved -Force" not in source
    assert source.count(".RequestDelete()") >= 5
    assert "SetFileInformationByHandle" in source
    assert "-DeleteAccess $true" in source
    assert ".ReadUtf8Text(512)" in source
    lock_release = source[
        source.index("function Remove-OwnedAttemptLock") : source.index(
            "function Assert-NoLiveSessionPythonProcess"
        )
    ]
    assert lock_release.index("$lockPin.ReadUtf8Text(512)") < lock_release.index(
        "$lockPin.RequestDelete()"
    ) < lock_release.index("$lockPin.Dispose()")
    assert "$lockPin.Identity -cne $ExpectedIdentity" in lock_release
    assert "IdentityOf(SafeFileHandle existingHandle, bool directory)" in source
    assert source.count("-ExpectedIdentity $attemptLockIdentity") == 2
    assert "GetFileInformationByHandle" in source
    assert "FileFlagOpenReparsePoint" in source
    assert "ExactOrPartialCreating" in source
    assert "FinalizeOnly" in source
    assert "never retried" in source
    assert "BeginOutputReadLine" in source and "BeginErrorReadLine" in source
    assert "-TimeoutSeconds 300" in source
    assert source.index("'bootstrap'") < source.index("'-m', 'alembic'")
    assert "'-E'" not in source
    assert source.count("'-I'") >= 4
    assert "planning_live_runner_hash_mismatch" in source
    assert source.index("$actualRunnerSha =") < source.index(
        "$bootstrap = Invoke-BoundedProcess"
    )
    assert "[System.IO.FileShare]::None" in source
    assert "$mayManageSession = $lockOwnedThisRun -or $finalOnlyRecovery" in source
    first_run_process_audit = source.index(
        "if ($Mode -eq 'Run' -and $lockOwnedThisRun -and $terminationConfirmed)"
    )
    assert first_run_process_audit < source.index("$mayManageSession =")
    assert source.count(
        "Assert-NoLiveSessionPythonProcess -LiteralRunnerPath $runnerPath "
        "-ExpectedSessionId $SessionId"
    ) >= 4
    assert "$auditRecoveryVerified" in source
    assert "$finalPublicationVerified" in source
    assert "@(0, 3) -contains $finalize.ExitCode" in source
    assert "[System.IO.Path]::GetFullPath($Stream.Name) -cne $resolved" in source
    assert source.count("(Test-Path -LiteralPath $legacyFinalStaging)") >= 3
    managed_offset = source.index("$mayManageSession =")
    assert source.index(
        "(Test-Path -LiteralPath $legacyFinalStaging)", managed_offset
    ) < source.index("'recover-audit'", managed_offset)
    assert "ArgumentList" not in source
    assert "Kill($true)" not in source
    assert "IsPathFullyQualified" not in source
    assert "function Open-PlanningLiveSessionPins" in source
    assert "function Assert-PlanningLiveSessionPins" in source
    assert "function Invoke-BoundedPinnedSessionProcess" in source
    assert source.count("Invoke-BoundedPinnedSessionProcess") >= 5
    assert source.count("Open-PlanningLiveSessionPins") >= 3
    assert "-ExpectedRootIdentity $pinnedSessionRootIdentity" in source
    assert "-ExpectedDatabaseIdentity $pinnedDatabaseDirectoryIdentity" in source
    assert "-ExpectedAuditIdentity $pinnedTemporaryAuditIdentity" in source


def test_supervisor_process_boundary_smoke_on_windows_powershell_51(tmp_path: Path):
    supervisor = Path(runner.__file__).with_name("Invoke-PlanningOnlyLiveAcceptance.ps1")
    environment = dict(os.environ)
    environment["SUPERVISOR_UNDER_TEST"] = str(supervisor)
    environment["PYTHON_UNDER_TEST"] = sys.executable
    environment["SMOKE_TEMP"] = str(tmp_path)
    command = r'''
$tokens=$null
$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(
  $env:SUPERVISOR_UNDER_TEST,[ref]$tokens,[ref]$errors)
if($errors){exit 31}
$wanted=@(
  'Test-ReparsePoint','Assert-NoReparseAncestors','Assert-ExistingLocalPath','Assert-NoReparseTree',
  'Remove-OwnedAttemptLock','Read-LockedUtf8File',
  'Assert-HeldAttemptLock','Initialize-PlanningLivePathIdentityType','Open-PlanningLivePathHandle',
  'Get-PlanningLivePathIdentity','Get-PlanningLiveStreamIdentity',
  'Assert-PlanningLivePinnedDirectory','Assert-PlanningLiveSessionPins','Open-PlanningLiveSessionPins','Close-PlanningLiveSessionPins',
  'Test-PlanningLiveByteArrayEqual','Test-PlanningLiveStrictBytePrefix',
  'Assert-StrictSessionDirectoryLayout','Assert-StrictSessionMutationScope','Remove-StrictSessionDirectory',
  'Remove-OwnedSessionDirectory','Remove-PartialOwnedCreatingDirectory','Remove-LockedResidualSessionDirectory',
  'Assert-NoLiveSessionPythonProcess',
  'ConvertTo-WindowsCommandLineArgument','Stop-BoundedProcessTree','Invoke-BoundedProcess','Invoke-BoundedPinnedSessionProcess')
$nodes=$ast.FindAll({param($node)
  $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
  $wanted -contains $node.Name},$true)
foreach($name in $wanted){
  $node=$nodes|Where-Object Name -eq $name
  Invoke-Expression $node.Extent.Text
}
$working=(Get-Location).Path
$ok=Invoke-BoundedProcess -FilePath $env:PYTHON_UNDER_TEST -Arguments @(
  '-c','import sys; raise SystemExit(0 if sys.argv[1:]==["A B","C\"D","tail\\"] else 19)',
  'A B','C"D','tail\') -WorkingDirectory $working -TimeoutSeconds 10
$nonzero=Invoke-BoundedProcess -FilePath $env:PYTHON_UNDER_TEST -Arguments @(
  '-c','raise SystemExit(7)') -WorkingDirectory $working -TimeoutSeconds 10
$timeout=Invoke-BoundedProcess -FilePath $env:PYTHON_UNDER_TEST -Arguments @(
  '-c','import time; time.sleep(5)') -WorkingDirectory $working -TimeoutSeconds 1
if($ok.ExitCode -ne 0 -or -not $ok.TerminationConfirmed -or
   $nonzero.ExitCode -ne 7 -or -not $timeout.TimedOut -or
   -not $timeout.TerminationConfirmed){exit 32}
$tree=Join-Path $env:SMOKE_TEMP 'tree'
$outside=Join-Path $env:SMOKE_TEMP 'outside'
$junction=Join-Path $tree 'escape'
[void](New-Item -ItemType Directory -Path $tree)
[void](New-Item -ItemType Directory -Path $outside)
[System.IO.File]::WriteAllText((Join-Path $outside 'marker.txt'),'safe')
[void](New-Item -ItemType Junction -Path $junction -Target $outside)
$reparseRejected=$false
try { Assert-NoReparseTree -LiteralRoot $tree }
catch { $reparseRejected=$_.Exception.Message -eq 'planning_live_reparse_forbidden' }
if(-not $reparseRejected){exit 33}
[System.IO.Directory]::Delete($junction,$false)
if(-not (Test-Path -LiteralPath (Join-Path $outside 'marker.txt'))){exit 34}
[System.IO.Directory]::Delete($tree,$false)
[System.IO.File]::Delete((Join-Path $outside 'marker.txt'))
[System.IO.Directory]::Delete($outside,$false)
$lockPath=Join-Path $env:SMOKE_TEMP 'attempt.lock'
$owner='session=test;head=0123456789012345678901234567890123456789;nonce=0123456789abcdef0123456789abcdef'
$held=[System.IO.File]::Open($lockPath,[System.IO.FileMode]::CreateNew,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
$ownerBytes=[System.Text.Encoding]::UTF8.GetBytes($owner)
$held.Write($ownerBytes,0,$ownerBytes.Length)
$held.Flush($true)
$lockIdentity=Get-PlanningLiveStreamIdentity -Stream $held -Directory $false
$secondRejected=$false
try {
  $second=[System.IO.File]::Open($lockPath,[System.IO.FileMode]::Open,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
  $second.Dispose()
}
catch { $secondRejected=$true }
if(-not $secondRejected -or (Remove-OwnedAttemptLock -LiteralPath $lockPath -ExpectedOwnership $owner -ExpectedIdentity $lockIdentity)){exit 35}
$held.Dispose()
$displacedLock=Join-Path $env:SMOKE_TEMP 'attempt.displaced'
[System.IO.File]::Move($lockPath,$displacedLock)
[System.IO.File]::WriteAllText($lockPath,$owner,[System.Text.Encoding]::UTF8)
if((Remove-OwnedAttemptLock -LiteralPath $lockPath -ExpectedOwnership $owner -ExpectedIdentity $lockIdentity) -or -not (Test-Path -LiteralPath $lockPath) -or -not (Test-Path -LiteralPath $displacedLock)){exit 36}
$replacement=[System.IO.File]::Open($lockPath,[System.IO.FileMode]::Open,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
$replacementIdentity=Get-PlanningLiveStreamIdentity -Stream $replacement -Directory $false
$replacement.Dispose()
if(-not (Remove-OwnedAttemptLock -LiteralPath $lockPath -ExpectedOwnership $owner -ExpectedIdentity $replacementIdentity)){exit 51}
[System.IO.File]::Move($displacedLock,$lockPath)
if(-not (Remove-OwnedAttemptLock -LiteralPath $lockPath -ExpectedOwnership $owner -ExpectedIdentity $lockIdentity)){exit 52}
$ancestorTarget=Join-Path $env:SMOKE_TEMP 'ancestor-target'
$ancestorLink=Join-Path $env:SMOKE_TEMP 'ancestor-link'
[void](New-Item -ItemType Directory -Path (Join-Path $ancestorTarget 'session') -Force)
[void](New-Item -ItemType Junction -Path $ancestorLink -Target $ancestorTarget)
$ancestorRejected=$false
try { Assert-NoReparseAncestors -LiteralPath (Join-Path $ancestorLink 'session') }
catch { $ancestorRejected=$_.Exception.Message -eq 'planning_live_reparse_forbidden' }
if(-not $ancestorRejected){exit 37}
[System.IO.Directory]::Delete($ancestorLink,$false)
[System.IO.Directory]::Delete((Join-Path $ancestorTarget 'session'),$false)
[System.IO.Directory]::Delete($ancestorTarget,$false)
$orphanSession='ps51-orphan-audit-001'
$orphanArguments=@(
  '-c','import time; time.sleep(30)',('planning_live_session=' + $orphanSession))
$orphanStart=[System.Diagnostics.ProcessStartInfo]::new()
$orphanStart.FileName=$env:PYTHON_UNDER_TEST
$orphanStart.WorkingDirectory=$working
$orphanStart.UseShellExecute=$false
$orphanStart.CreateNoWindow=$true
$orphanStart.Arguments=(($orphanArguments | ForEach-Object {
  ConvertTo-WindowsCommandLineArgument -Value $_
}) -join ' ')
$orphan=[System.Diagnostics.Process]::new()
$orphan.StartInfo=$orphanStart
$orphanRejected=$false
try {
  if(-not $orphan.Start()){exit 38}
  Start-Sleep -Milliseconds 300
  try {
    Assert-NoLiveSessionPythonProcess -LiteralRunnerPath 'C:\not-the-runner.py' -ExpectedSessionId $orphanSession
  }
  catch {
    $orphanRejected=$_.Exception.Message -eq 'planning_live_active_child_detected'
  }
}
finally {
  if(-not (Stop-BoundedProcessTree -Process $orphan)){exit 39}
  $orphan.Dispose()
}
if(-not $orphanRejected){exit 40}
function Get-CimInstance { throw 'FORCED_CIM_FAILURE' }
$cimFailureClosed=$false
try {
  Assert-NoLiveSessionPythonProcess -LiteralRunnerPath 'C:\not-the-runner.py' -ExpectedSessionId $orphanSession
}
catch {
  $cimFailureClosed=$_.Exception.Message -eq 'planning_live_process_audit_failed'
}
Remove-Item -LiteralPath Function:\Get-CimInstance
if(-not $cimFailureClosed){exit 41}
$pinParent=Join-Path $env:SMOKE_TEMP 'pin-parent'
$pinRoot=Join-Path $pinParent 'pin-session'
$pinDatabase=Join-Path $pinRoot 'database'
$pinAudit=Join-Path $pinRoot 'audit'
[void](New-Item -ItemType Directory -Path $pinDatabase -Force)
[void](New-Item -ItemType Directory -Path $pinAudit -Force)
$pins=Open-PlanningLiveSessionPins -RootPath $pinRoot -RootParent $pinParent -RootLeaf 'pin-session' -DatabasePath $pinDatabase -AuditPath $pinAudit
$rootIdentity=$pins.RootIdentity
$databaseIdentity=$pins.DatabaseIdentity
$auditIdentity=$pins.AuditIdentity
$rootMoveBlocked=$false
$databaseMoveBlocked=$false
$auditMoveBlocked=$false
try { [System.IO.Directory]::Move($pinRoot,(Join-Path $pinParent 'pin-root-moved')) }
catch { $rootMoveBlocked=$true }
try { [System.IO.Directory]::Move($pinDatabase,(Join-Path $pinRoot 'database-moved')) }
catch { $databaseMoveBlocked=$true }
try { [System.IO.Directory]::Move($pinAudit,(Join-Path $pinRoot 'audit-moved')) }
catch { $auditMoveBlocked=$true }
Assert-PlanningLiveSessionPins -Pins $pins
if(-not $rootMoveBlocked -or -not $databaseMoveBlocked -or -not $auditMoveBlocked){exit 53}
Close-PlanningLiveSessionPins -Pins $pins
[System.IO.Directory]::Move($pinRoot,(Join-Path $pinParent 'pin-root-original'))
[void](New-Item -ItemType Directory -Path $pinDatabase -Force)
[void](New-Item -ItemType Directory -Path $pinAudit -Force)
$abaRejected=$false
try {
  $replacementPins=Open-PlanningLiveSessionPins -RootPath $pinRoot -RootParent $pinParent -RootLeaf 'pin-session' -DatabasePath $pinDatabase -AuditPath $pinAudit -ExpectedRootIdentity $rootIdentity -ExpectedDatabaseIdentity $databaseIdentity -ExpectedAuditIdentity $auditIdentity
  Close-PlanningLiveSessionPins -Pins $replacementPins
}
catch { $abaRejected=$_.Exception.Message -eq 'planning_live_session_path_pin_failed' }
if(-not $abaRejected){exit 54}
[System.IO.Directory]::Delete($pinDatabase,$false)
[System.IO.Directory]::Delete($pinAudit,$false)
[System.IO.Directory]::Delete($pinRoot,$false)
$pinOriginal=Join-Path $pinParent 'pin-root-original'
[System.IO.Directory]::Delete((Join-Path $pinOriginal 'database'),$false)
[System.IO.Directory]::Delete((Join-Path $pinOriginal 'audit'),$false)
[System.IO.Directory]::Delete($pinOriginal,$false)
[System.IO.Directory]::Delete($pinParent,$false)
$residualParent=Join-Path $env:SMOKE_TEMP 'residual-parent'
$residualLockParent=Join-Path $env:SMOKE_TEMP 'residual-locks'
[void](New-Item -ItemType Directory -Path $residualParent)
[void](New-Item -ItemType Directory -Path $residualLockParent)
$residualSession='ps51-residual-001'
$residualLeaf=$residualSession
$residualPath=Join-Path $residualParent $residualLeaf
$residualLockLeaf='.' + $residualSession + '.attempted'
$residualLockPath=Join-Path $residualLockParent $residualLockLeaf
$residualPrefix='session=' + $residualSession + ';head=0123456789012345678901234567890123456789'
$residualOwner=$residualPrefix + ';nonce=0123456789abcdef0123456789abcdef'
$residualHeld=[System.IO.File]::Open($residualLockPath,[System.IO.FileMode]::CreateNew,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
$residualOwnerBytes=[System.Text.Encoding]::UTF8.GetBytes($residualOwner)
$residualHeld.Write($residualOwnerBytes,0,$residualOwnerBytes.Length)
$residualHeld.Flush($true)
$residualLockIdentity=Get-PlanningLiveStreamIdentity -Stream $residualHeld -Directory $false
function New-AllowedResidual {
  [void](New-Item -ItemType Directory -Path (Join-Path $residualPath 'database') -Force)
  [void](New-Item -ItemType Directory -Path (Join-Path $residualPath 'audit') -Force)
  [System.IO.File]::WriteAllText((Join-Path $residualPath 'database\runtime.sqlite3'),'safe-db')
  [System.IO.File]::WriteAllText((Join-Path $residualPath ('audit\' + $residualSession + '.json')),'safe-fixture')
}
New-AllowedResidual
$removed=Remove-LockedResidualSessionDirectory -LiteralPath $residualPath -ExpectedParent $residualParent -ExpectedLeaf $residualLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if(-not $removed -or (Test-Path -LiteralPath $residualPath) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 42}
New-AllowedResidual
$wrongOwner=$residualPrefix + ';nonce=ffffffffffffffffffffffffffffffff'
$wrongNonceRemoved=Remove-LockedResidualSessionDirectory -LiteralPath $residualPath -ExpectedParent $residualParent -ExpectedLeaf $residualLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $wrongOwner
if($wrongNonceRemoved -or -not (Test-Path -LiteralPath (Join-Path $residualPath 'database\runtime.sqlite3')) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 43}
$wrongLeafRemoved=Remove-LockedResidualSessionDirectory -LiteralPath $residualPath -ExpectedParent $residualParent -ExpectedLeaf 'unexpected-leaf' -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if($wrongLeafRemoved -or -not (Test-Path -LiteralPath (Join-Path $residualPath 'database\runtime.sqlite3')) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 44}
$cleanupAfterRejected=$null
$cleanupAfterRejected=Remove-LockedResidualSessionDirectory -LiteralPath $residualPath -ExpectedParent $residualParent -ExpectedLeaf $residualLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if(-not $cleanupAfterRejected -or (Test-Path -LiteralPath $residualPath)){exit 48}
$outsideResidual=Join-Path $env:SMOKE_TEMP 'residual-outside'
[void](New-Item -ItemType Directory -Path $residualPath)
[void](New-Item -ItemType Directory -Path $outsideResidual)
[System.IO.File]::WriteAllText((Join-Path $outsideResidual 'marker.txt'),'preserve')
[void](New-Item -ItemType Junction -Path (Join-Path $residualPath 'database') -Target $outsideResidual)
$reparseRemoved=Remove-LockedResidualSessionDirectory -LiteralPath $residualPath -ExpectedParent $residualParent -ExpectedLeaf $residualLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if($reparseRemoved -or -not (Test-Path -LiteralPath (Join-Path $outsideResidual 'marker.txt')) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 45}
[System.IO.Directory]::Delete((Join-Path $residualPath 'database'),$false)
[System.IO.Directory]::Delete($residualPath,$false)
[System.IO.File]::Delete((Join-Path $outsideResidual 'marker.txt'))
[System.IO.Directory]::Delete($outsideResidual,$false)
$partialLeaf='.' + $residualSession + '.creating'
$partialPath=Join-Path $residualParent $partialLeaf
[void](New-Item -ItemType Directory -Path (Join-Path $partialPath 'database') -Force)
[void](New-Item -ItemType Directory -Path (Join-Path $partialPath 'audit') -Force)
$partialOwner=New-Object byte[] 7
[System.Array]::Copy($residualOwnerBytes,$partialOwner,7)
[System.IO.File]::WriteAllBytes((Join-Path $partialPath '.planning-live-owner'),$partialOwner)
$partialRemoved=Remove-PartialOwnedCreatingDirectory -LiteralPath $partialPath -ExpectedParent $residualParent -ExpectedLeaf $partialLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if(-not $partialRemoved -or (Test-Path -LiteralPath $partialPath) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 49}
[void](New-Item -ItemType Directory -Path (Join-Path $partialPath 'database') -Force)
[void](New-Item -ItemType Directory -Path (Join-Path $partialPath 'audit') -Force)
[System.IO.File]::WriteAllBytes((Join-Path $partialPath '.planning-live-owner'),[byte[]]@(255))
$wrongPartialRemoved=Remove-PartialOwnedCreatingDirectory -LiteralPath $partialPath -ExpectedParent $residualParent -ExpectedLeaf $partialLeaf -ExpectedFixtureLeaf ($residualSession + '.json') -ExpectedTemporaryFixtureLeaf ('.' + $residualSession + '.tmp') -AttemptLockStream $residualHeld -AttemptLockPath $residualLockPath -AttemptLockParent $residualLockParent -AttemptLockLeaf $residualLockLeaf -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
if($wrongPartialRemoved -or -not (Test-Path -LiteralPath (Join-Path $partialPath '.planning-live-owner')) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 50}
[System.IO.File]::Delete((Join-Path $partialPath '.planning-live-owner'))
[System.IO.Directory]::Delete((Join-Path $partialPath 'database'),$false)
[System.IO.Directory]::Delete((Join-Path $partialPath 'audit'),$false)
[System.IO.Directory]::Delete($partialPath,$false)
$primaryPath=Join-Path $residualLockParent 'primary.lock'
[System.IO.File]::WriteAllText($primaryPath,$residualOwner)
$wrongStreamRejected=$false
try {
  Assert-HeldAttemptLock -Stream $residualHeld -LiteralPath $primaryPath -ExpectedParent $residualLockParent -ExpectedLeaf 'primary.lock' -ExpectedOwnershipPrefix $residualPrefix -ExpectedOwnership $residualOwner
}
catch { $wrongStreamRejected=$_.Exception.Message -eq 'planning_live_attempt_lock_invalid' }
if(-not $wrongStreamRejected -or -not (Test-Path -LiteralPath $primaryPath) -or -not (Test-Path -LiteralPath $residualLockPath)){exit 46}
$residualHeld.Dispose()
if(-not (Remove-OwnedAttemptLock -LiteralPath $residualLockPath -ExpectedOwnership $residualOwner -ExpectedIdentity $residualLockIdentity)){exit 47}
[System.IO.File]::Delete($primaryPath)
[System.IO.Directory]::Delete($residualParent,$false)
[System.IO.Directory]::Delete($residualLockParent,$false)
'''
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert completed.returncode == 0, completed.stderr


def test_python_isolated_mode_blocks_adjacent_and_pythonpath_shadow_modules(
    tmp_path: Path,
):
    script = tmp_path / "probe.py"
    script.write_text(
        "import argparse, json; print(argparse.__file__); print(json.__file__)",
        encoding="utf-8",
    )
    (tmp_path / "argparse.py").write_text(
        "raise RuntimeError('ADJACENT_SHADOW_EXECUTED')",
        encoding="utf-8",
    )
    injected = tmp_path / "injected"
    injected.mkdir()
    (injected / "sitecustomize.py").write_text(
        "raise RuntimeError('SITECUSTOMIZE_EXECUTED')",
        encoding="utf-8",
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(injected)

    completed = subprocess.run(
        [sys.executable, "-I", str(script)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        # ``-I`` ignores PYTHONUTF8, so on Chinese Windows the isolated child
        # can write the active ANSI code page while this pytest process decodes
        # as UTF-8.  We only assert ASCII safety sentinels here; replacement
        # keeps a decode mismatch from turning stdout/stderr into None before
        # those isolation assertions run.
        errors="replace",
        timeout=20,
    )

    assert completed.returncode == 0, completed.stderr
    assert "ADJACENT_SHADOW_EXECUTED" not in completed.stderr
    assert "SITECUSTOMIZE_EXECUTED" not in completed.stderr
    assert str(tmp_path).casefold() not in completed.stdout.casefold()


def test_alembic_migration_runs_under_isolated_python(tmp_path: Path):
    backend = Path(runner.__file__).resolve().parents[1]
    database = tmp_path / "runtime.sqlite3"
    environment = dict(os.environ)
    environment["DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
    environment["LLM_PROVIDER"] = "none"

    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "alembic",
            "-c",
            str(backend / "alembic.ini"),
            "-x",
            f"planning_live_session={SESSION_ID}",
            "upgrade",
            "head",
        ],
        cwd=backend,
        env=environment,
        capture_output=True,
        text=True,
        # See the isolated-import test above: never lose a migration failure
        # merely because its Windows diagnostic used a different code page.
        errors="replace",
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    connection = sqlite3.connect(database)
    try:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    finally:
        connection.close()
    assert version is not None


def test_module_import_does_not_initialize_application_database():
    backend = Path(runner.__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(backend)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import scripts.planning_only_live_acceptance; "
                "print('app.db.session' in sys.modules)"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=backend,
        env=environment,
    )
    assert result.stdout.strip() == "False"


def test_main_emits_only_fixed_safe_error_without_exception_body(monkeypatch, capsys):
    def fail(_args):
        raise RuntimeError("RAW_RESPONSE_PRIVATE_MARKER")

    monkeypatch.setattr(runner, "_preflight", fail)
    exit_code = runner.main(
        [
            "preflight",
            "--worktree", "unused",
            "--expected-head", "0" * 40,
            "--expected-runner-sha256", "0" * 64,
            "--expected-supervisor-sha256", "0" * 64,
            "--expected-python-sha256", "0" * 64,
            "--provider-env", "unused",
            "--database", "unused",
            "--temporary-audit", "unused",
            "--final-audit", "unused",
            "--session-id", SESSION_ID,
            "--input-price-cny-per-million", "1",
            "--output-price-cny-per-million", "2",
            "--context-token-limit", "1048576",
            "--approved-cost-limit-cny", "4.10",
        ]
    )
    output = capsys.readouterr().out
    assert exit_code == runner.SAFE_EXIT_CODES["preflight_failed"]
    assert "RAW_RESPONSE_PRIVATE_MARKER" not in output
    assert json.loads(output)["error_code"] == "planning_live_runner_failed"
