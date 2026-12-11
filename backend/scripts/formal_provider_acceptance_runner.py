"""Fail-closed coordinator for the three-persona formal Provider acceptance.

This module deliberately has two distinct modes:

* the default CLI mode parses a strictly metadata-only plan and emits a
  zero-dispatch preflight summary; it does not import application services,
  open a database session, build a Provider client, read a holdout, or contact
  TTS;
* the standalone CLI cannot self-authorize ``--live``.  Only the controlled
  formal-delivery coordinator may invoke the Python entry point with a
  durable preflight-authorization receipt; a durable formal-session
  reservation, server-bound task receipts, a safe cost/dispatch result
  reader, and a promotion gateway must then all be available before a formal
  task can be claimed.

The actual Provider call remains inside ``formal_generation_service``.  This
runner never accepts prompts, model output, credentials, holdout data, or
client-declared provider truth.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any


FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT = "eduagent.formal-provider-acceptance-plan.v1"
FORMAL_PROVIDER_ACCEPTANCE_RESULT_CONTRACT = "eduagent.formal-provider-acceptance-result.v1"
FORMAL_PROVIDER_TASK_CONTRACT = "eduagent.formal-provider-task-binding.v1"
FORMAL_EXECUTION_CONFIG_CONTRACT = "eduagent.formal-execution-config.v1"
EXPECTED_FORMAL_BRANCH = "codex/formal-delivery-preprod"
REQUIRED_PERSONAS = ("beginner", "backend_developer", "knowledge_operator")
MAX_BUDGET_CNY_MICROS = 80_000_000
MAX_PHYSICAL_DISPATCHES = 160
MAX_TASK_PHYSICAL_DISPATCHES = 48
MAX_SAFE_STRING_LENGTH = 128

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SESSION_RE = re.compile(r"^formal-accept-[0-9a-f]{8}-[0-9]{3}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SAFE_REASON_RE = re.compile(r"^[a-z0-9_]{1,96}$")

_REQUIRED_VERIFICATION_FIELDS = (
    "schema_passed",
    "typed_blocks_verified",
    "scene_action_verified",
    "multi_agent_verified",
    "learning_projection_verified",
)
_PLAN_FIELDS = frozenset(
    {
        "contract_version",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "run_id",
        "runner_sha256",
        "contract_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "max_physical_dispatches",
        "persona_tasks",
    }
)
_PERSONA_TASK_FIELDS = frozenset(
    {
        "persona",
        "task_id",
        "task_contract_sha256",
    }
)
_OUTCOME_FIELDS = frozenset(
    {
        "task_id",
        "result_course_id",
        "source_summary",
        "actual_cost_cny_micros",
        "logical_dispatches",
        "physical_dispatches",
        "persona",
    }
)
FORMAL_EXECUTION_CONFIG_FIELDS = frozenset(
    {
        "contract_version",
        "app_env",
        "llm_enabled",
        "llm_provider",
        "llm_base_url_sha256",
        "llm_model",
        "llm_max_attempts",
        "llm_task_max_provider_requests",
        "llm_task_max_model_repairs",
        "embedding_provider",
        "knowledge_retrieval_mode",
    }
)


class FormalProviderPlanError(ValueError):
    """The metadata-only acceptance plan is malformed or not frozen."""


class FormalProviderAcceptanceBlocked(RuntimeError):
    """A safe prerequisite is absent; no further Provider work may start."""


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize safe metadata deterministically for evidence hashes."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256 = canonical_sha256(
    {
        "contract_version": FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT,
        "expected_branch": EXPECTED_FORMAL_BRANCH,
        "max_budget_cny_micros": MAX_BUDGET_CNY_MICROS,
        "max_physical_dispatches": MAX_PHYSICAL_DISPATCHES,
        "personas": list(REQUIRED_PERSONAS),
        "formal_execution_config": {
            "contract_version": FORMAL_EXECUTION_CONFIG_CONTRACT,
            "fields": sorted(FORMAL_EXECUTION_CONFIG_FIELDS),
        },
        "requires": {
            "after_seal_promotion": True,
            "coordinator_preflight_authorization": True,
            "durable_session_reservation": True,
            "no_fallback": True,
            "prepared_target_bundle": True,
            "safe_cost_dispatch_receipt": True,
            "server_bound_tasks": True,
        },
    }
)


def _require_mapping(value: object, *, code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FormalProviderPlanError(code)
    return value


def _require_sha256(value: object, *, code: str) -> str:
    normalized = str(value or "").strip().lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise FormalProviderPlanError(code)
    return normalized


def _require_candidate_sha(value: object, *, code: str) -> str:
    normalized = str(value or "").strip().lower()
    if not _GIT_SHA_RE.fullmatch(normalized):
        raise FormalProviderPlanError(code)
    return normalized


def _require_positive_int(value: object, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise FormalProviderPlanError(code)
    return value


def _require_nonnegative_int(value: object, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FormalProviderPlanError(code)
    return value


def _safe_reason(value: object, *, default: str = "formal_execution_failed") -> str:
    candidate = str(value or "").strip().lower()
    return candidate if _SAFE_REASON_RE.fullmatch(candidate) else default


def _safe_identifier(value: object, *, code: str) -> str:
    normalized = str(value or "").strip()
    if not _SAFE_ID_RE.fullmatch(normalized):
        raise FormalProviderPlanError(code)
    return normalized


def _session_id(value: object, *, candidate_sha: str) -> str:
    normalized = str(value or "").strip()
    if not _SESSION_RE.fullmatch(normalized):
        raise FormalProviderPlanError("session_id_invalid")
    if normalized.split("-")[2] != candidate_sha[:8]:
        raise FormalProviderPlanError("session_id_candidate_mismatch")
    return normalized


def parse_formal_provider_acceptance_plan(value: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a plan that contains only IDs, budgets, and immutable hashes."""

    raw = _require_mapping(value, code="plan_not_object")
    if set(raw) != _PLAN_FIELDS:
        raise FormalProviderPlanError("plan_fields_invalid")
    if raw.get("contract_version") != FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT:
        raise FormalProviderPlanError("plan_contract_version_invalid")
    if raw.get("contract_sha256") != FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256:
        raise FormalProviderPlanError("plan_contract_hash_invalid")

    candidate_sha = _require_candidate_sha(raw.get("candidate_sha"), code="candidate_sha_invalid")
    candidate_branch = str(raw.get("candidate_branch") or "").strip()
    if candidate_branch != EXPECTED_FORMAL_BRANCH:
        raise FormalProviderPlanError("candidate_branch_invalid")
    session_id = _session_id(raw.get("session_id"), candidate_sha=candidate_sha)
    run_id = _safe_identifier(raw.get("run_id"), code="run_id_invalid")
    budget_limit = _require_positive_int(
        raw.get("budget_limit_cny_micros"), code="budget_limit_invalid"
    )
    if budget_limit > MAX_BUDGET_CNY_MICROS:
        raise FormalProviderPlanError("budget_limit_exceeded")
    max_dispatches = _require_positive_int(
        raw.get("max_physical_dispatches"), code="physical_dispatch_limit_invalid"
    )
    if max_dispatches > MAX_PHYSICAL_DISPATCHES:
        raise FormalProviderPlanError("physical_dispatch_limit_exceeded")

    raw_tasks = raw.get("persona_tasks")
    if not isinstance(raw_tasks, list) or len(raw_tasks) != len(REQUIRED_PERSONAS):
        raise FormalProviderPlanError("persona_tasks_invalid")
    normalized_by_persona: dict[str, dict[str, Any]] = {}
    task_ids: set[int] = set()
    for raw_task in raw_tasks:
        item = _require_mapping(raw_task, code="persona_task_invalid")
        if set(item) != _PERSONA_TASK_FIELDS:
            raise FormalProviderPlanError("persona_task_fields_invalid")
        persona = str(item.get("persona") or "").strip()
        if persona not in REQUIRED_PERSONAS or persona in normalized_by_persona:
            raise FormalProviderPlanError("persona_tasks_invalid")
        task_id = _require_positive_int(item.get("task_id"), code="persona_task_id_invalid")
        if task_id in task_ids:
            raise FormalProviderPlanError("persona_task_ids_not_unique")
        task_ids.add(task_id)
        normalized_by_persona[persona] = {
            "persona": persona,
            "task_id": task_id,
            "task_contract_sha256": _require_sha256(
                item.get("task_contract_sha256"), code="persona_task_contract_hash_invalid"
            ),
        }
    if set(normalized_by_persona) != set(REQUIRED_PERSONAS):
        raise FormalProviderPlanError("persona_tasks_invalid")

    return {
        "contract_version": FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT,
        "candidate_sha": candidate_sha,
        "candidate_branch": candidate_branch,
        "session_id": session_id,
        "run_id": run_id,
        "runner_sha256": _require_sha256(raw.get("runner_sha256"), code="runner_sha256_invalid"),
        "contract_sha256": FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256,
        "config_sha256": _require_sha256(raw.get("config_sha256"), code="config_sha256_invalid"),
        "budget_limit_cny_micros": budget_limit,
        "max_physical_dispatches": max_dispatches,
        "persona_tasks": [normalized_by_persona[persona] for persona in REQUIRED_PERSONAS],
    }


def zero_dispatch_preflight(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Return the only default-mode result, without touching runtime services."""

    normalized = parse_formal_provider_acceptance_plan(plan)
    return {
        "contract_version": FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT,
        # Parsing a frozen metadata plan is deliberately *not* an execution
        # authorization.  Only the formal-delivery coordinator may later
        # attest the clean candidate, live DB authority, prepared target
        # bundle, and one-shot reservation boundary.
        "status": "METADATA_VALID_NOT_AUTHORIZED",
        "mode": "zero_dispatch",
        "candidate_sha": normalized["candidate_sha"],
        "candidate_branch": normalized["candidate_branch"],
        "session_id": normalized["session_id"],
        "run_id": normalized["run_id"],
        "persona_task_ids": {
            item["persona"]: item["task_id"] for item in normalized["persona_tasks"]
        },
        "provider_dispatches": 0,
        "http_dispatches": 0,
        "tts_dispatches": 0,
        "v2_reads": 0,
        "provider_authorized": False,
        "live_reservation_authorized": False,
        "authorization_required": "formal_delivery_coordinator_preflight",
    }


def _task_options(task: object) -> Mapping[str, Any]:
    options = getattr(task, "generation_options", None)
    if not isinstance(options, Mapping):
        raise FormalProviderAcceptanceBlocked("formal_task_options_invalid")
    return options


def _task_positive_int(value: object, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise FormalProviderAcceptanceBlocked(code)
    return value


def _task_nonnegative_int(value: object, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FormalProviderAcceptanceBlocked(code)
    return value


def formal_task_contract_sha256(
    task: object,
) -> str:
    """Hash the non-content, pre-reservation task contract.

    The selected fields are purposefully narrow.  In particular, raw learning
    goal text, prompts, request bodies, provider output, and course/profile/
    knowledge identities are neither read into the plan nor included in this
    fingerprint.  Those identities become authoritative only after the
    server-owned reservation bundle is persisted.
    """

    options = _task_options(task)
    task_id = _task_positive_int(getattr(task, "id", None), code="formal_task_id_invalid")
    request_fingerprint = str(getattr(task, "request_fingerprint", "") or "").lower()
    if not _SHA256_RE.fullmatch(request_fingerprint):
        raise FormalProviderAcceptanceBlocked("formal_task_request_fingerprint_invalid")
    if options.get("course_variant") != "formal" or options.get("generation_mode") != "full":
        raise FormalProviderAcceptanceBlocked("formal_task_contract_invalid")
    if options.get("is_preview") is not False:
        raise FormalProviderAcceptanceBlocked("formal_task_preview_forbidden")
    provider_limit = _task_positive_int(
        getattr(task, "provider_request_limit", None), code="formal_task_dispatch_limit_invalid"
    )
    if provider_limit > MAX_TASK_PHYSICAL_DISPATCHES:
        raise FormalProviderAcceptanceBlocked("formal_task_dispatch_limit_exceeded")
    model_repair_limit = _task_nonnegative_int(
        getattr(task, "model_repair_limit", None), code="formal_task_repair_limit_invalid"
    )
    if model_repair_limit != 0:
        raise FormalProviderAcceptanceBlocked("formal_task_retry_forbidden")
    return canonical_sha256(
        {
            "contract_version": FORMAL_PROVIDER_TASK_CONTRACT,
            "task_id": task_id,
            "request_fingerprint": request_fingerprint,
            "course_variant": "formal",
            "generation_mode": "full",
            "provider_request_limit": provider_limit,
            "model_repair_limit": model_repair_limit,
        }
    )


def _assert_task_ready(
    task: object,
    *,
    binding: Mapping[str, Any],
) -> None:
    if str(getattr(task, "status", "") or "") != "created":
        raise FormalProviderAcceptanceBlocked("formal_task_not_fresh")
    if _task_nonnegative_int(
        getattr(task, "provider_request_count", None), code="formal_task_dispatch_counter_invalid"
    ) != 0:
        raise FormalProviderAcceptanceBlocked("formal_task_already_dispatched")
    if _task_nonnegative_int(
        getattr(task, "model_repair_count", None), code="formal_task_repair_counter_invalid"
    ) != 0:
        raise FormalProviderAcceptanceBlocked("formal_task_already_repaired")
    actual = formal_task_contract_sha256(task)
    if actual != binding["task_contract_sha256"]:
        raise FormalProviderAcceptanceBlocked("formal_task_contract_hash_mismatch")


def _source_receipt(source_summary: Mapping[str, Any]) -> dict[str, Any]:
    """Project a source summary to fixed, non-content receipt fields only."""

    if not isinstance(source_summary, Mapping):
        raise FormalProviderAcceptanceBlocked("formal_generation_source_receipt_missing")
    required_bools = ("output_complete", "fallback_used", "seed_involved", "synthetic_trace")
    if any(not isinstance(source_summary.get(field), bool) for field in required_bools):
        raise FormalProviderAcceptanceBlocked("formal_generation_source_receipt_invalid")
    retry_count = _task_nonnegative_int(
        source_summary.get("retry_count"), code="formal_generation_retry_receipt_invalid"
    )
    receipt = {
        "content_source": str(source_summary.get("content_source") or ""),
        "execution_mode": str(source_summary.get("execution_mode") or ""),
        "output_complete": source_summary["output_complete"],
        "fallback_used": source_summary["fallback_used"],
        "seed_involved": source_summary["seed_involved"],
        "synthetic_trace": source_summary["synthetic_trace"],
        "retry_count": retry_count,
    }
    if receipt["content_source"] != "real_llm" or receipt["execution_mode"] != "live":
        raise FormalProviderAcceptanceBlocked("formal_generation_not_real_provider")
    if receipt["seed_involved"] or receipt["synthetic_trace"]:
        raise FormalProviderAcceptanceBlocked("formal_generation_not_real_provider")
    return receipt


def _assert_acceptable_source_receipt(receipt: Mapping[str, Any]) -> None:
    """Apply PASS-quality source constraints after retaining a safe receipt."""

    if not receipt["output_complete"]:
        raise FormalProviderAcceptanceBlocked("formal_generation_incomplete")
    if receipt["fallback_used"] or receipt["seed_involved"] or receipt["synthetic_trace"]:
        raise FormalProviderAcceptanceBlocked("formal_generation_fallback_observed")
    if receipt["retry_count"] != 0:
        raise FormalProviderAcceptanceBlocked("formal_generation_retry_observed")


def _normalize_task_outcome(
    outcome: Mapping[str, Any],
    *,
    task: object,
    persona: str,
    server_binding: object,
    task_contract_sha256: str,
    initial_provider_count: int,
) -> dict[str, Any]:
    raw = _require_mapping(outcome, code="formal_result_receipt_invalid")
    if set(raw) != _OUTCOME_FIELDS:
        raise FormalProviderAcceptanceBlocked("formal_result_receipt_fields_invalid")
    task_id = _task_positive_int(raw.get("task_id"), code="formal_result_task_id_invalid")
    if task_id != _binding_field(server_binding, "generation_task_id") or task_id != getattr(task, "id", None):
        raise FormalProviderAcceptanceBlocked("formal_result_task_binding_invalid")
    outcome_persona = str(raw.get("persona") or "")
    if outcome_persona != persona or outcome_persona != _binding_field(server_binding, "persona"):
        raise FormalProviderAcceptanceBlocked("formal_result_persona_binding_invalid")
    if str(getattr(task, "status", "") or "") != "completed":
        raise FormalProviderAcceptanceBlocked("formal_generation_not_completed")
    result_course_id = _task_positive_int(
        raw.get("result_course_id"), code="formal_result_course_binding_invalid"
    )
    if (
        result_course_id != getattr(task, "result_course_id", None)
        or result_course_id != _binding_field(server_binding, "course_id")
    ):
        raise FormalProviderAcceptanceBlocked("formal_result_course_binding_invalid")
    source_summary = _require_mapping(raw.get("source_summary"), code="formal_generation_source_receipt_invalid")
    source_receipt = _source_receipt(source_summary)
    actual_cost = _task_nonnegative_int(
        raw.get("actual_cost_cny_micros"), code="formal_result_cost_receipt_invalid"
    )
    logical_dispatches = _task_nonnegative_int(
        raw.get("logical_dispatches"), code="formal_result_logical_dispatch_receipt_invalid"
    )
    physical_dispatches = _task_nonnegative_int(
        raw.get("physical_dispatches"), code="formal_result_physical_dispatch_receipt_invalid"
    )
    if logical_dispatches != physical_dispatches:
        raise FormalProviderAcceptanceBlocked("formal_generation_retry_observed")
    persisted_provider_count = _task_nonnegative_int(
        getattr(task, "provider_request_count", None), code="formal_task_dispatch_counter_invalid"
    )
    if physical_dispatches != persisted_provider_count - initial_provider_count:
        raise FormalProviderAcceptanceBlocked("formal_result_dispatch_receipt_mismatch")
    return {
        "persona": outcome_persona,
        "task_id": task_id,
        "result_course_id": result_course_id,
        "task_contract_sha256": task_contract_sha256,
        "source_receipt_sha256": canonical_sha256(source_receipt),
        "actual_cost_cny_micros": actual_cost,
        "logical_dispatches": logical_dispatches,
        "physical_dispatches": physical_dispatches,
    }


def _validate_promotion_preparation(
    value: object,
    *,
    outcomes: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    prepared = _require_mapping(value, code="formal_promotion_preparation_invalid")
    if set(prepared) != {"promotion_plan_sha256", "persona_verifications"}:
        raise FormalProviderAcceptanceBlocked("formal_promotion_preparation_fields_invalid")
    plan_sha = _require_sha256(
        prepared.get("promotion_plan_sha256"), code="formal_promotion_plan_hash_invalid"
    )
    verifications = prepared.get("persona_verifications")
    if not isinstance(verifications, Mapping) or set(verifications) != set(REQUIRED_PERSONAS):
        raise FormalProviderAcceptanceBlocked("formal_promotion_personas_invalid")
    normalized: dict[str, dict[str, Any]] = {}
    outcome_personas = {str(item["persona"]) for item in outcomes}
    if outcome_personas != set(REQUIRED_PERSONAS):
        raise FormalProviderAcceptanceBlocked("formal_promotion_personas_invalid")
    for persona in REQUIRED_PERSONAS:
        item = _require_mapping(verifications.get(persona), code="formal_promotion_verification_invalid")
        required_fields = {*_REQUIRED_VERIFICATION_FIELDS, "formal_gate_artifact_count"}
        if set(item) != required_fields:
            raise FormalProviderAcceptanceBlocked("formal_promotion_verification_fields_invalid")
        if any(item.get(field) is not True for field in _REQUIRED_VERIFICATION_FIELDS):
            raise FormalProviderAcceptanceBlocked("formal_promotion_verification_failed")
        artifact_count = _task_positive_int(
            item.get("formal_gate_artifact_count"), code="formal_promotion_artifacts_missing"
        )
        normalized[persona] = {
            **{field: True for field in _REQUIRED_VERIFICATION_FIELDS},
            "formal_gate_artifact_count": artifact_count,
        }
    return {
        "promotion_plan_sha256": plan_sha,
        "persona_verifications": normalized,
    }


def _build_terminal_report(
    *,
    plan: Mapping[str, Any],
    status: str,
    outcomes: Sequence[Mapping[str, Any]],
    failure_reason: str | None,
    promotion_plan_sha256: str | None,
    unreceipted_physical_dispatches: int = 0,
) -> dict[str, Any]:
    actual_cost = sum(int(item["actual_cost_cny_micros"]) for item in outcomes)
    logical = sum(int(item["logical_dispatches"]) for item in outcomes)
    unreceipted = _task_nonnegative_int(
        unreceipted_physical_dispatches,
        code="formal_unreceipted_dispatches_invalid",
    )
    physical = sum(int(item["physical_dispatches"]) for item in outcomes) + unreceipted
    payload = {
        "contract_version": FORMAL_PROVIDER_ACCEPTANCE_RESULT_CONTRACT,
        "candidate_sha": plan["candidate_sha"],
        "candidate_branch": plan["candidate_branch"],
        "session_id": plan["session_id"],
        "run_id": plan["run_id"],
        "status": status,
        "budget_limit_cny_micros": plan["budget_limit_cny_micros"],
        "actual_cost_cny_micros": actual_cost,
        "logical_dispatches": logical,
        "physical_dispatches": physical,
        "unreceipted_physical_dispatches": unreceipted,
        "promotion_plan_sha256": promotion_plan_sha256,
        "failure_reason": failure_reason,
        "personas": [dict(item) for item in outcomes],
    }
    return {**payload, "report_sha256": canonical_sha256(payload)}


def _failed_terminal_summary(
    *,
    plan: Mapping[str, Any],
    outcomes: Sequence[Mapping[str, Any]],
    failure_reason: str,
    promotion_plan_sha256: str | None,
    terminal: Mapping[str, object],
    unreceipted_physical_dispatches: int = 0,
) -> dict[str, Any]:
    """Build a safe failure projection from a writer-confirmed terminal."""

    report = _build_terminal_report(
        plan=plan,
        status="SEALED_FAIL",
        outcomes=outcomes,
        failure_reason=failure_reason,
        promotion_plan_sha256=promotion_plan_sha256,
        unreceipted_physical_dispatches=unreceipted_physical_dispatches,
    )
    return {
        **report,
        "formal_acceptance_run_id": terminal.get("formal_acceptance_run_id"),
        "terminal_status": terminal.get("terminal_status"),
    }


def _assert_live_identity(
    plan: Mapping[str, Any],
    *,
    current_candidate_sha: str | None,
    current_runner_sha256: str | None,
    current_config_sha256: str | None,
) -> None:
    candidate = str(current_candidate_sha or os.getenv("EDUAGENT_BUILD_SHA", "")).strip().lower()
    if not _GIT_SHA_RE.fullmatch(candidate) or candidate != plan["candidate_sha"]:
        raise FormalProviderAcceptanceBlocked("formal_candidate_sha_mismatch")
    runner_hash = str(current_runner_sha256 or _self_sha256()).strip().lower()
    if not _SHA256_RE.fullmatch(runner_hash) or runner_hash != plan["runner_sha256"]:
        raise FormalProviderAcceptanceBlocked("formal_runner_sha_mismatch")
    config_hash = str(current_config_sha256 or "").strip().lower()
    if not config_hash:
        config_hash = _default_live_config_sha256()
    if not _SHA256_RE.fullmatch(config_hash) or config_hash != plan["config_sha256"]:
        raise FormalProviderAcceptanceBlocked("formal_config_sha_mismatch")


def _self_sha256() -> str:
    try:
        return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    except OSError as exc:  # pragma: no cover - filesystem failure boundary
        raise FormalProviderAcceptanceBlocked("formal_runner_hash_unavailable") from exc


def _formal_execution_config_string(
    value: object,
    *,
    field: str,
    lowercase: bool,
) -> str:
    if not isinstance(value, str):
        raise FormalProviderPlanError(f"formal_execution_config_{field}_invalid")
    normalized = value.strip()
    return normalized.lower() if lowercase else normalized


def _normalize_formal_execution_config(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    """Strictly normalize the secret-free formal execution config payload."""

    raw = _require_mapping(value, code="formal_execution_config_not_object")
    if set(raw) != FORMAL_EXECUTION_CONFIG_FIELDS:
        raise FormalProviderPlanError("formal_execution_config_fields_invalid")
    if raw.get("contract_version") != FORMAL_EXECUTION_CONFIG_CONTRACT:
        raise FormalProviderPlanError("formal_execution_config_contract_invalid")
    if not isinstance(raw.get("llm_enabled"), bool):
        raise FormalProviderPlanError("formal_execution_config_llm_enabled_invalid")
    try:
        base_url_hash = _require_sha256(
            raw.get("llm_base_url_sha256"),
            code="formal_execution_config_llm_base_url_sha256_invalid",
        )
        max_attempts = _require_positive_int(
            raw.get("llm_max_attempts"),
            code="formal_execution_config_llm_max_attempts_invalid",
        )
        provider_requests = _require_positive_int(
            raw.get("llm_task_max_provider_requests"),
            code="formal_execution_config_llm_task_max_provider_requests_invalid",
        )
        model_repairs = _require_nonnegative_int(
            raw.get("llm_task_max_model_repairs"),
            code="formal_execution_config_llm_task_max_model_repairs_invalid",
        )
    except FormalProviderPlanError:
        raise
    return {
        "contract_version": FORMAL_EXECUTION_CONFIG_CONTRACT,
        "app_env": _formal_execution_config_string(
            raw.get("app_env"), field="app_env", lowercase=True
        ),
        "llm_enabled": raw["llm_enabled"],
        "llm_provider": _formal_execution_config_string(
            raw.get("llm_provider"), field="llm_provider", lowercase=True
        ),
        # This is deliberately already a hash.  The manifest/evidence path
        # must never receive the raw deployment endpoint text.
        "llm_base_url_sha256": base_url_hash,
        "llm_model": _formal_execution_config_string(
            raw.get("llm_model"), field="llm_model", lowercase=False
        ),
        "llm_max_attempts": max_attempts,
        "llm_task_max_provider_requests": provider_requests,
        "llm_task_max_model_repairs": model_repairs,
        "embedding_provider": _formal_execution_config_string(
            raw.get("embedding_provider"), field="embedding_provider", lowercase=True
        ),
        "knowledge_retrieval_mode": _formal_execution_config_string(
            raw.get("knowledge_retrieval_mode"),
            field="knowledge_retrieval_mode",
            lowercase=True,
        ),
    }


def formal_execution_config_payload_from_settings(settings: object) -> dict[str, Any]:
    """Return the exact secret-free payload that formal execution attests.

    This pure projection reads no environment and performs no network or
    Provider setup.  In particular, it emits a SHA-256 of the configured base
    URL rather than the URL itself, and intentionally excludes all keys,
    tokens, headers, secret-file paths, or raw connection material.
    """

    raw_base_url = str(getattr(settings, "llm_base_url", "") or "")
    return _normalize_formal_execution_config(
        {
            "contract_version": FORMAL_EXECUTION_CONFIG_CONTRACT,
            "app_env": getattr(settings, "app_env", ""),
            "llm_enabled": getattr(settings, "llm_enabled", False),
            "llm_provider": getattr(settings, "llm_provider", ""),
            "llm_base_url_sha256": hashlib.sha256(
                raw_base_url.encode("utf-8")
            ).hexdigest(),
            "llm_model": getattr(settings, "llm_model", ""),
            "llm_max_attempts": getattr(settings, "llm_max_attempts", None),
            "llm_task_max_provider_requests": getattr(
                settings, "llm_task_max_provider_requests", None
            ),
            "llm_task_max_model_repairs": getattr(
                settings, "llm_task_max_model_repairs", None
            ),
            "embedding_provider": getattr(settings, "embedding_provider", ""),
            "knowledge_retrieval_mode": getattr(
                settings, "knowledge_retrieval_mode", ""
            ),
        }
    )


def formal_execution_config_sha256(config_mapping: Mapping[str, Any]) -> str:
    """Hash only the exact public execution configuration contract.

    The coordinator can call this on a secret-free JSON manifest and the live
    runner calls it on the corresponding Settings projection.  Any omitted,
    added, malformed, or drifted attested value fails closed or changes the
    hash; raw base URLs and credentials are never accepted as input fields.
    """

    return canonical_sha256(_normalize_formal_execution_config(config_mapping))


def _default_live_config_sha256() -> str:
    """Hash only non-secret runtime configuration needed by the strict path."""

    try:
        from app.core.config import get_settings

        settings = get_settings()
    except Exception as exc:  # pragma: no cover - live configuration boundary
        raise FormalProviderAcceptanceBlocked("formal_live_config_unavailable") from exc
    try:
        return formal_execution_config_sha256(
            formal_execution_config_payload_from_settings(settings)
        )
    except FormalProviderPlanError as exc:
        raise FormalProviderAcceptanceBlocked("formal_live_config_unavailable") from exc


def _load_formal_provider_session_ticket_secret() -> str:
    """Load only the domain-separated Provider-session HMAC secret.

    This is intentionally distinct from the v2 Ed25519 material.  The
    settings factory supplies it from ``FORMAL_PROVIDER_SESSION_TICKET_SECRET``
    (and its file-backed production form); this function never logs, hashes,
    serializes, or returns it to a caller outside the controlled adapters.
    """

    try:
        from app.core.config import get_settings

        value = getattr(get_settings(), "formal_provider_session_ticket_secret", "")
    except Exception as exc:  # pragma: no cover - live configuration boundary
        raise FormalProviderAcceptanceBlocked("formal_session_ticket_secret_unavailable") from exc
    if not isinstance(value, str) or len(value.encode("utf-8")) < 32:
        raise FormalProviderAcceptanceBlocked("formal_session_ticket_secret_unavailable")
    return value


def _generation_task_model() -> object:
    from app.models.generation import GenerationTask

    return GenerationTask


def _default_task_precondition_validator() -> Callable[..., None]:
    try:
        from app.core.config import get_settings
        from app.services.formal_generation_service import (
            assert_formal_generation_task_preconditions,
        )

        settings = get_settings()
    except Exception as exc:  # pragma: no cover - live import boundary
        raise FormalProviderAcceptanceBlocked("formal_generation_gateway_unavailable") from exc
    if getattr(settings, "llm_max_attempts", None) != 1:
        raise FormalProviderAcceptanceBlocked("formal_provider_retry_configuration_forbidden")

    def validate(
        task: object,
        *,
        db: object,
        reservation_id: str,
        persona: str,
        **_kwargs: object,
    ) -> None:
        assert_formal_generation_task_preconditions(
            task,
            settings=settings,
            db=db,
            reservation_id=reservation_id,
            persona=persona,
        )

    return validate


def _default_task_claimer() -> Callable[..., object | None]:
    try:
        from app.services.generation_runtime import claim_generation_task
    except Exception as exc:  # pragma: no cover - live import boundary
        raise FormalProviderAcceptanceBlocked("formal_generation_lease_gateway_unavailable") from exc

    return claim_generation_task


def _default_task_executor() -> Callable[..., object]:
    try:
        from app.services.formal_generation_service import run_formal_generation_task
    except Exception as exc:  # pragma: no cover - live import boundary
        raise FormalProviderAcceptanceBlocked("formal_generation_gateway_unavailable") from exc

    return run_formal_generation_task


def _default_target_preparer() -> Callable[..., object] | None:
    """Late-bind the server-only draft target preparation bundle.

    The preparer intentionally receives only persona/task IDs and derives the
    active sealed formal release, index, course shells, and bindings from the
    database.  Do not fall back to the historical single-target constructor:
    it accepts caller-selected KB/profile material and cannot establish the
    current atomic acceptance bundle safely.
    """

    try:
        from app.services import formal_generation_service
    except Exception:
        return None
    return getattr(formal_generation_service, "prepare_formal_generation_target_bundle", None)


def _default_task_bundle_binder() -> Callable[..., object] | None:
    """Late-bind the post-preparation atomic three-persona evidence binder."""

    try:
        from app.services import formal_generation_service
    except Exception:
        return None
    return getattr(
        formal_generation_service,
        "bind_prepared_formal_generation_target_bundle",
        None,
    )


def _default_persona_bundle_assertor() -> Callable[..., object] | None:
    try:
        from app.services import formal_evidence_service
    except Exception:
        return None
    return getattr(formal_evidence_service, "assert_formal_session_persona_bundle", None)


def _default_session_reserver() -> Callable[..., Mapping[str, Any]] | None:
    """Adapt the controlled field-level reservation service to the runner.

    The adapter obtains the one-time-ticket HMAC key solely from the protected
    server setting at the point of reservation.  It deliberately has no path
    for plan input, an environment-derived v2 signing key, or a client token.
    """

    try:
        from app.services import formal_evidence_service
    except Exception:
        return None
    reserve = getattr(formal_evidence_service, "reserve_formal_provider_session", None)
    if not callable(reserve):
        return None

    def adapter(
        db: object,
        *,
        plan: Mapping[str, Any],
        preflight_authorization_id: str,
    ) -> Mapping[str, Any]:
        ticket_secret = _load_formal_provider_session_ticket_secret()
        try:
            return reserve(
                db,
                run_kind="provider_acceptance",
                candidate_sha=plan["candidate_sha"],
                candidate_branch=plan["candidate_branch"],
                session_id=plan["session_id"],
                run_id=plan["run_id"],
                runner_sha256=plan["runner_sha256"],
                contract_sha256=plan["contract_sha256"],
                config_sha256=plan["config_sha256"],
                budget_limit_cny_micros=plan["budget_limit_cny_micros"],
                logical_dispatch_limit=plan["max_physical_dispatches"],
                physical_dispatch_limit=plan["max_physical_dispatches"],
                preflight_authorization_id=preflight_authorization_id,
                ticket_secret=ticket_secret,
            )
        except FormalProviderAcceptanceBlocked:
            raise
        except Exception as exc:
            # Evidence-service detail can include database state.  Preserve
            # only the opaque category in the runner's user-visible result.
            raise FormalProviderAcceptanceBlocked("formal_session_reservation_failed") from exc

    return adapter


def _terminal_usage(report: Mapping[str, Any]) -> tuple[int, int, int]:
    """Extract only safe counters from a runner-built terminal report."""

    actual_cost = _task_nonnegative_int(
        report.get("actual_cost_cny_micros"),
        code="formal_terminal_cost_invalid",
    )
    logical_dispatches = _task_nonnegative_int(
        report.get("logical_dispatches"),
        code="formal_terminal_logical_dispatches_invalid",
    )
    physical_dispatches = _task_nonnegative_int(
        report.get("physical_dispatches"),
        code="formal_terminal_physical_dispatches_invalid",
    )
    if physical_dispatches < logical_dispatches:
        raise FormalProviderAcceptanceBlocked("formal_terminal_dispatches_invalid")
    return actual_cost, logical_dispatches, physical_dispatches


def _default_session_completer() -> Callable[..., object] | None:
    try:
        from app.services import formal_evidence_service
    except Exception:
        return None
    complete = getattr(formal_evidence_service, "complete_formal_provider_session", None)
    if not callable(complete):
        return None

    def adapter(
        db: object,
        *,
        reservation: Mapping[str, Any],
        status: str,
        report: Mapping[str, Any],
        reason_code: str | None,
        after_seal_hook: Callable[[object, object], object] | None,
    ) -> object:
        # ``reason_code`` is intentionally represented only by the canonical,
        # safe report hash.  The durable writer owns its terminal reason
        # vocabulary, so a caller cannot smuggle arbitrary failure text.
        del reason_code
        ticket_secret = _load_formal_provider_session_ticket_secret()
        ticket = str(reservation.get("execution_ticket") or "").strip()
        if not ticket or len(ticket) > 4096:
            raise FormalProviderAcceptanceBlocked("formal_session_ticket_missing")
        try:
            report_hash = _require_sha256(
                report.get("report_sha256"), code="formal_terminal_report_hash_invalid"
            )
            actual_cost, logical_dispatches, physical_dispatches = _terminal_usage(report)
            return complete(
                db,
                execution_ticket=ticket,
                ticket_secret=ticket_secret,
                status=status,
                report_sha256=report_hash,
                actual_cost_cny_micros=actual_cost,
                logical_dispatches=logical_dispatches,
                physical_dispatches=physical_dispatches,
                after_seal_hook=after_seal_hook,
            )
        except FormalProviderAcceptanceBlocked:
            raise
        except Exception as exc:
            raise FormalProviderAcceptanceBlocked("formal_session_completion_failed") from exc

    return adapter


def _default_session_failer() -> Callable[..., Mapping[str, Any]] | None:
    """Adapt the controlled no-run terminal writer for pre-result failures."""

    try:
        from app.services import formal_evidence_service
    except Exception:
        return None
    fail = getattr(formal_evidence_service, "fail_formal_provider_session", None)
    if not callable(fail):
        return None

    def adapter(
        db: object,
        *,
        reservation: Mapping[str, Any],
        report: Mapping[str, Any],
        reason_code: str,
    ) -> Mapping[str, Any]:
        ticket_secret = _load_formal_provider_session_ticket_secret()
        ticket = str(reservation.get("execution_ticket") or "").strip()
        if not ticket or len(ticket) > 4096:
            raise FormalProviderAcceptanceBlocked("formal_session_ticket_missing")
        reason = _safe_reason(reason_code)
        try:
            actual_cost, logical_dispatches, physical_dispatches = _terminal_usage(report)
            return fail(
                db,
                execution_ticket=ticket,
                ticket_secret=ticket_secret,
                reason_code=reason,
                actual_cost_cny_micros=actual_cost,
                logical_dispatches=logical_dispatches,
                physical_dispatches=physical_dispatches,
            )
        except FormalProviderAcceptanceBlocked:
            raise
        except Exception as exc:
            raise FormalProviderAcceptanceBlocked("formal_session_failure_write_failed") from exc

    return adapter


def _default_session_terminal_resolver() -> Callable[..., Mapping[str, Any]] | None:
    """Late-bind a safe read-only resolver after a terminal-write exception."""

    try:
        from app.services import formal_evidence_service
    except Exception:
        return None
    return getattr(formal_evidence_service, "resolve_formal_provider_session_terminal", None)


def _default_task_result_reader() -> Callable[..., Mapping[str, Any]] | None:
    """Late-bind the server-only cost/dispatch receipt reader.

    Current legacy generation summaries do not have a cost ledger.  Treating
    an unavailable reader as zero cost would make a formal PASS forgeable, so
    the live runner remains blocked until the controlled reader is installed.
    """

    try:
        from app.services import formal_generation_service
    except Exception:
        return None
    return getattr(formal_generation_service, "read_formal_acceptance_task_receipt", None)


def _default_promotion_gateway() -> object | None:
    """Late-bind formal block/Scene/Action promotion without importing it offline."""

    try:
        from app.services import formal_generation_service
    except Exception:
        return None
    factory = getattr(formal_generation_service, "get_formal_acceptance_promotion_gateway", None)
    return factory() if callable(factory) else None


def _validate_reservation(value: object) -> Mapping[str, Any]:
    reservation = _require_mapping(value, code="formal_session_reservation_invalid")
    reservation_id = _safe_identifier(
        reservation.get("reservation_id"), code="formal_session_reservation_invalid"
    )
    ticket = str(reservation.get("execution_ticket") or "").strip()
    if not ticket or len(ticket) > 4096:
        raise FormalProviderAcceptanceBlocked("formal_session_ticket_missing")
    # Keep the opaque execution ticket in memory only.  The caller receives
    # neither it nor a hash derived from it.
    # Do not carry reservation metadata (including the preflight receipt ID)
    # farther than necessary.  Downstream adapters need only the durable
    # reservation identity and the in-memory server-to-server ticket.
    return {
        "reservation_id": reservation_id,
        "execution_ticket": ticket,
    }


def _binding_field(binding: object, field: str) -> object:
    if isinstance(binding, Mapping):
        return binding.get(field)
    return getattr(binding, field, None)


def _plan_targets(plan: Mapping[str, Any]) -> list[dict[str, object]]:
    """Project the frozen plan to the only target identities a service sees."""

    return [
        {
            "persona": item["persona"],
            "generation_task_id": item["task_id"],
        }
        for item in plan["persona_tasks"]
    ]


def _normalize_preflight_authorization_id(value: object) -> str:
    """Accept only the opaque server-created preflight receipt identity.

    ``record_formal_preflight_authorization`` returns a fuller evidence
    projection, so the coordinator adapter must deliberately project it to
    ``{"preflight_authorization_id": "..."}`` before returning here.  Neither
    form may carry plan-selected course, profile, knowledge-base, prompt, or
    Provider content data into the runner.
    """

    raw_id: object
    if isinstance(value, Mapping):
        if set(value) != {"preflight_authorization_id"}:
            raise FormalProviderAcceptanceBlocked("formal_preflight_authorization_invalid")
        raw_id = value.get("preflight_authorization_id")
    else:
        raw_id = getattr(value, "id", value)
    try:
        return _safe_identifier(
            raw_id,
            code="formal_preflight_authorization_invalid",
        )
    except FormalProviderPlanError as exc:
        raise FormalProviderAcceptanceBlocked("formal_preflight_authorization_invalid") from exc


def _call_preflight_authorizer(
    authorizer: Callable[..., object],
    db: object,
    *,
    plan: Mapping[str, Any],
) -> str:
    """Record/resolve an authorization only after three targets are durable.

    This crosses the final non-Provider boundary between server-owned target
    preparation and the one-shot reservation.  The adapter receives scalar
    candidate metadata and the exact persona/task selectors, never a client
    authority object or raw plan payload.  Its durable record must validate
    current clean-SHA/preflight, DB authority, and all three prepared targets.
    """

    try:
        value = authorizer(
            db,
            candidate_sha=plan["candidate_sha"],
            candidate_branch=plan["candidate_branch"],
            session_id=plan["session_id"],
            run_id=plan["run_id"],
            runner_sha256=plan["runner_sha256"],
            contract_sha256=plan["contract_sha256"],
            config_sha256=plan["config_sha256"],
            budget_limit_cny_micros=plan["budget_limit_cny_micros"],
            logical_dispatch_limit=plan["max_physical_dispatches"],
            physical_dispatch_limit=plan["max_physical_dispatches"],
            targets=_plan_targets(plan),
        )
    except FormalProviderAcceptanceBlocked:
        raise
    except Exception as exc:
        raise FormalProviderAcceptanceBlocked("formal_preflight_authorization_failed") from exc
    return _normalize_preflight_authorization_id(value)


def _call_target_preparer(
    preparer: Callable[..., object],
    db: object,
    *,
    plan: Mapping[str, Any],
) -> None:
    """Prepare and durably commit server-owned formal course shells.

    The preparation service intentionally uses a nested transaction only.  A
    coordinator-owned commit is mandatory before reservation: the reservation
    writer acquires an independent arbitration transaction and must never see
    an uncommitted target that its own clean-session rollback could erase.
    """

    try:
        preparer(db, targets=_plan_targets(plan))
        getattr(db, "commit")()
    except FormalProviderAcceptanceBlocked:
        try:
            getattr(db, "rollback")()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            getattr(db, "rollback")()
        except Exception:
            pass
        raise FormalProviderAcceptanceBlocked("formal_generation_target_preparation_failed") from exc


def _call_task_bundle_binder(
    binder: Callable[..., object],
    db: object,
    *,
    reservation: Mapping[str, Any],
    plan: Mapping[str, Any],
) -> object:
    """Atomically derive/persist all three targets before any task lease.

    Crucially, this passes only frozen persona/task identities.  The controlled
    evidence service, rather than task JSON or the acceptance plan, derives
    learner profile, draft course, active formal KB binding, candidate scope,
    and the shared bundle identity.
    """

    try:
        return binder(
            db,
            reservation_id=reservation["reservation_id"],
            targets=_plan_targets(plan),
        )
    except FormalProviderAcceptanceBlocked:
        raise
    except Exception as exc:
        # The evidence service has already performed its own re-derivation.
        # Do not copy its detailed database error into the retained report.
        raise FormalProviderAcceptanceBlocked("formal_session_task_binding_failed") from exc


def _assert_server_bound_persona_bundle(
    value: object,
    *,
    plan: Mapping[str, Any],
) -> dict[str, object]:
    if not isinstance(value, Mapping) or set(value) != set(REQUIRED_PERSONAS):
        raise FormalProviderAcceptanceBlocked("formal_session_persona_bundle_invalid")
    normalized: dict[str, object] = {}
    by_persona = {item["persona"]: item for item in plan["persona_tasks"]}
    bundle_id: str | None = None
    for persona in REQUIRED_PERSONAS:
        item = value.get(persona)
        expected = by_persona[persona]
        if item is None:
            raise FormalProviderAcceptanceBlocked("formal_session_persona_bundle_invalid")
        expected_values = {
            "persona": persona,
            "generation_task_id": expected["task_id"],
            "candidate_sha": plan["candidate_sha"],
            "data_scope": "formal",
        }
        if any(_binding_field(item, key) != expected_value for key, expected_value in expected_values.items()):
            raise FormalProviderAcceptanceBlocked("formal_session_persona_binding_mismatch")
        for field in ("learner_profile_id", "course_id", "course_knowledge_binding_id"):
            _task_positive_int(
                _binding_field(item, field),
                code="formal_session_persona_binding_invalid",
            )
        binding_hash = str(_binding_field(item, "binding_sha256") or "").strip().lower()
        if not _SHA256_RE.fullmatch(binding_hash):
            raise FormalProviderAcceptanceBlocked("formal_session_persona_binding_hash_invalid")
        item_bundle_id = str(_binding_field(item, "bundle_id") or "").strip()
        if not _SAFE_ID_RE.fullmatch(item_bundle_id):
            raise FormalProviderAcceptanceBlocked("formal_session_persona_bundle_invalid")
        if bundle_id is None:
            bundle_id = item_bundle_id
        elif item_bundle_id != bundle_id:
            raise FormalProviderAcceptanceBlocked("formal_session_persona_bundle_mismatch")
        normalized[persona] = item
    return normalized


def _assert_bundle_matches_prepared_tasks(
    bundle: Mapping[str, object],
    prepared_tasks: Sequence[tuple[Mapping[str, Any], object]],
) -> None:
    """Reject every stale/cross-task course edge before the first lease."""

    for plan_binding, task in prepared_tasks:
        server_binding = bundle[plan_binding["persona"]]
        if (
            _binding_field(server_binding, "generation_task_id") != getattr(task, "id", None)
            or _binding_field(server_binding, "course_id")
            != getattr(task, "result_course_id", None)
        ):
            raise FormalProviderAcceptanceBlocked("formal_session_task_course_binding_mismatch")


def _unreceipted_physical_dispatches(
    attempted_tasks: Sequence[tuple[object, int]],
    outcomes: Sequence[Mapping[str, Any]],
) -> int:
    """Account for a dispatch whose controlled result receipt never arrived.

    Such usage can never qualify for a formal run, but the no-run terminal
    still records the observed Stage 4 request-counter delta rather than
    pretending that a failed receipt meant zero Provider work.
    """

    observed = 0
    for task, initial_count in attempted_tasks:
        current_count = _task_nonnegative_int(
            getattr(task, "provider_request_count", None),
            code="formal_task_dispatch_counter_invalid",
        )
        if current_count < initial_count:
            raise FormalProviderAcceptanceBlocked("formal_task_dispatch_counter_regressed")
        observed += current_count - initial_count
    verified = sum(int(item["physical_dispatches"]) for item in outcomes)
    if verified > observed:
        raise FormalProviderAcceptanceBlocked("formal_result_dispatch_receipt_mismatch")
    return observed - verified


def _call_session_reserver(
    reserver: Callable[..., Mapping[str, Any]],
    db: object,
    *,
    plan: Mapping[str, Any],
    preflight_authorization_id: str,
) -> Mapping[str, Any]:
    try:
        value = reserver(
            db,
            plan=plan,
            preflight_authorization_id=preflight_authorization_id,
        )
    except FormalProviderAcceptanceBlocked:
        raise
    except Exception as exc:
        raise FormalProviderAcceptanceBlocked("formal_session_reservation_failed") from exc
    return _validate_reservation(value)


def _call_session_completer(
    completer: Callable[..., object],
    db: object,
    *,
    reservation: Mapping[str, Any],
    status: str,
    report: Mapping[str, Any],
    reason_code: str | None,
    after_seal_hook: Callable[[object, object], object] | None,
) -> object:
    return completer(
        db,
        reservation=reservation,
        status=status,
        report=report,
        reason_code=reason_code,
        after_seal_hook=after_seal_hook,
    )


def _normalize_failed_terminal(
    value: object,
    *,
    reservation_id: str,
) -> dict[str, object]:
    """Accept only a consumed, non-PASS terminal projection."""

    if not isinstance(value, Mapping):
        raise FormalProviderAcceptanceBlocked("formal_terminal_resolution_invalid")
    if str(value.get("reservation_id") or "").strip() != reservation_id:
        raise FormalProviderAcceptanceBlocked("formal_terminal_reservation_mismatch")
    status = str(value.get("terminal_status") or "").strip().upper()
    if status not in {"FAILED", "EXPIRED"}:
        raise FormalProviderAcceptanceBlocked("formal_terminal_resolution_ambiguous")
    reason = _safe_reason(value.get("reason_code"), default="formal_terminal_failure")
    run_id = value.get("formal_acceptance_run_id")
    if run_id is not None:
        _task_positive_int(run_id, code="formal_terminal_run_id_invalid")
    return {
        "terminal_status": status,
        "reason_code": reason,
        "formal_acceptance_run_id": run_id,
    }


def _call_session_failer(
    failer: Callable[..., Mapping[str, Any]],
    db: object,
    *,
    reservation: Mapping[str, Any],
    report: Mapping[str, Any],
    reason_code: str,
) -> dict[str, object]:
    try:
        value = failer(
            db,
            reservation=reservation,
            report=report,
            reason_code=reason_code,
        )
    except FormalProviderAcceptanceBlocked:
        raise
    except Exception as exc:
        raise FormalProviderAcceptanceBlocked("formal_session_failure_write_failed") from exc
    return _normalize_failed_terminal(value, reservation_id=str(reservation["reservation_id"]))


def _call_session_terminal_resolver(
    resolver: Callable[..., Mapping[str, Any]],
    db: object,
    *,
    reservation: Mapping[str, Any],
) -> dict[str, object]:
    try:
        value = resolver(db, reservation_id=reservation["reservation_id"])
    except FormalProviderAcceptanceBlocked:
        raise
    except Exception as exc:
        raise FormalProviderAcceptanceBlocked("formal_terminal_resolution_failed") from exc
    return _normalize_failed_terminal(value, reservation_id=str(reservation["reservation_id"]))


def _promotion_methods(gateway: object) -> tuple[Callable[..., object], Callable[..., object]]:
    prepare = getattr(gateway, "prepare", None)
    after_seal = getattr(gateway, "after_seal", None)
    if not callable(prepare) or not callable(after_seal):
        raise FormalProviderAcceptanceBlocked("formal_promotion_gateway_unavailable")
    return prepare, after_seal


def execute_live_formal_provider_acceptance(
    db: object,
    *,
    plan: Mapping[str, Any],
    current_candidate_sha: str | None = None,
    current_runner_sha256: str | None = None,
    current_config_sha256: str | None = None,
    preflight_authorizer: Callable[..., object] | None = None,
    target_preparer: Callable[..., object] | None = None,
    session_reserver: Callable[..., Mapping[str, Any]] | None = None,
    session_completer: Callable[..., object] | None = None,
    session_failer: Callable[..., Mapping[str, Any]] | None = None,
    session_terminal_resolver: Callable[..., Mapping[str, Any]] | None = None,
    task_claimer: Callable[..., object | None] | None = None,
    task_executor: Callable[..., object] | None = None,
    task_bundle_binder: Callable[..., object] | None = None,
    persona_bundle_assertor: Callable[..., object] | None = None,
    task_precondition_validator: Callable[..., None] | None = None,
    completion_validator: Callable[[Mapping[str, Any]], None] | None = None,
    task_result_reader: Callable[..., Mapping[str, Any]] | None = None,
    promotion_gateway: object | None = None,
) -> dict[str, Any]:
    """Run one explicitly authorized, server-side formal acceptance session.

    The method never retries a persona.  It first prepares only server-owned
    draft targets, obtains the formal coordinator's durable preflight
    authorization, then reserves exactly one session, atomically binds the
    three server-derived identities, and only then claims a Stage 4 lease.
    A failure before a verifiable Provider receipt consumes the ticket through
    the controlled no-run terminal writer; quality/gate failures with a safe
    receipt seal a ``SEALED_FAIL`` run instead.  A promotion hook runs only
    inside the evidence writer's PASS transaction.
    """

    normalized = parse_formal_provider_acceptance_plan(plan)
    _assert_live_identity(
        normalized,
        current_candidate_sha=current_candidate_sha,
        current_runner_sha256=current_runner_sha256,
        current_config_sha256=current_config_sha256,
    )

    authorizer = preflight_authorizer
    # Do this availability check before any target write.  A standalone
    # caller cannot use a valid-looking plan or --live CLI flag to create
    # draft shells, reserve a session, or get close to a Provider dispatch.
    if authorizer is None:
        raise FormalProviderAcceptanceBlocked("formal_coordinator_authorization_required")
    preparer = target_preparer or _default_target_preparer()
    reserver = session_reserver or _default_session_reserver()
    completer = session_completer or _default_session_completer()
    failer = session_failer or _default_session_failer()
    terminal_resolver = session_terminal_resolver or _default_session_terminal_resolver()
    result_reader = task_result_reader or _default_task_result_reader()
    gateway = promotion_gateway or _default_promotion_gateway()
    if preparer is None:
        raise FormalProviderAcceptanceBlocked("formal_generation_target_preparer_unavailable")
    if reserver is None:
        raise FormalProviderAcceptanceBlocked("formal_session_reservation_unavailable")
    if completer is None:
        raise FormalProviderAcceptanceBlocked("formal_session_completion_unavailable")
    if failer is None:
        raise FormalProviderAcceptanceBlocked("formal_session_failure_writer_unavailable")
    if terminal_resolver is None:
        raise FormalProviderAcceptanceBlocked("formal_session_terminal_resolver_unavailable")
    if result_reader is None:
        raise FormalProviderAcceptanceBlocked("formal_result_receipt_reader_unavailable")
    if gateway is None:
        raise FormalProviderAcceptanceBlocked("formal_promotion_gateway_unavailable")
    bundle_binder = task_bundle_binder or _default_task_bundle_binder()
    bundle_assertor = persona_bundle_assertor or _default_persona_bundle_assertor()
    if bundle_binder is None:
        raise FormalProviderAcceptanceBlocked("formal_session_task_bundle_binder_unavailable")
    if bundle_assertor is None:
        raise FormalProviderAcceptanceBlocked("formal_session_persona_bundle_unavailable")
    prepare_promotion, after_seal_promotion = _promotion_methods(gateway)
    claimer = task_claimer or _default_task_claimer()
    executor = task_executor or _default_task_executor()
    precondition_validator = task_precondition_validator or _default_task_precondition_validator()
    if completion_validator is None:
        try:
            from app.services.formal_generation_service import (
                assert_formal_generation_completion,
            )
        except Exception as exc:  # pragma: no cover - live import boundary
            raise FormalProviderAcceptanceBlocked("formal_generation_gateway_unavailable") from exc
        completion_validator = assert_formal_generation_completion

    task_model = _generation_task_model()
    prepared_tasks: list[tuple[Mapping[str, Any], object]] = []
    for binding in normalized["persona_tasks"]:
        task = getattr(db, "get")(task_model, binding["task_id"])
        if task is None:
            raise FormalProviderAcceptanceBlocked("formal_task_not_found")
        _assert_task_ready(
            task,
            binding=binding,
        )
        prepared_tasks.append((binding, task))

    # This is a zero-Provider preparation step.  It accepts only task/persona
    # IDs and must derive the formal release/index and course shells itself.
    _call_target_preparer(preparer, db, plan=normalized)
    prepared_tasks = []
    for binding in normalized["persona_tasks"]:
        task = getattr(db, "get")(task_model, binding["task_id"])
        if task is None:
            raise FormalProviderAcceptanceBlocked("formal_task_not_found")
        _assert_task_ready(task, binding=binding)
        prepared_tasks.append((binding, task))

    # The coordinator/evidence boundary validates the current clean SHA,
    # current formal DB authority, and all three committed target rows before
    # issuing an opaque receipt.  Only that receipt can enter reservation.
    preflight_authorization_id = _call_preflight_authorizer(
        authorizer,
        db,
        plan=normalized,
    )

    # Final pre-dispatch boundary: targets are server-created, the receipt is
    # durable and server-authoritative, tasks are still fresh, and the one-shot
    # reservation happens before any lease.
    reservation = _call_session_reserver(
        reserver,
        db,
        plan=normalized,
        preflight_authorization_id=preflight_authorization_id,
    )
    outcomes: list[dict[str, Any]] = []
    attempted_tasks: list[tuple[object, int]] = []
    failure_reason: str | None = None
    promotion_plan_sha256: str | None = None
    terminal_attempted = False
    terminal_requested_status: str | None = None
    try:
        # The formal-evidence service re-derives ownership, the active formal
        # course/knowledge binding and candidate from database rows.  Only its
        # returned three-persona bundle is trusted below; task JSON is not.
        _call_task_bundle_binder(
            bundle_binder,
            db,
            reservation=reservation,
            plan=normalized,
        )
        server_bundle = _assert_server_bound_persona_bundle(
            bundle_assertor(db, reservation_id=reservation["reservation_id"]),
            plan=normalized,
        )
        _assert_bundle_matches_prepared_tasks(server_bundle, prepared_tasks)
        for binding, before_task in prepared_tasks:
            persona = binding["persona"]
            server_binding = server_bundle[persona]
            precondition_validator(
                before_task,
                db=db,
                reservation_id=reservation["reservation_id"],
                persona=persona,
            )
            worker_owner = (
                f"formal-provider-acceptance:{normalized['session_id']}:{persona}"
            )
            runtime_guard = claimer(
                db,
                task_id=binding["task_id"],
                worker_owner=worker_owner,
            )
            if runtime_guard is None:
                raise FormalProviderAcceptanceBlocked("formal_task_lease_unavailable")
            initial_count = _task_nonnegative_int(
                getattr(before_task, "provider_request_count", None),
                code="formal_task_dispatch_counter_invalid",
            )
            attempted_tasks.append((before_task, initial_count))
            executor(
                db,
                task_id=binding["task_id"],
                runtime_guard=runtime_guard,
                reservation_id=reservation["reservation_id"],
                persona=persona,
            )
            completed_task = getattr(db, "get")(task_model, binding["task_id"])
            if completed_task is None:
                raise FormalProviderAcceptanceBlocked("formal_task_missing_after_execution")
            raw_outcome = result_reader(
                db,
                task=completed_task,
                persona=persona,
                task_contract_sha256=binding["task_contract_sha256"],
                candidate_sha=normalized["candidate_sha"],
                session_id=normalized["session_id"],
                reservation_id=reservation["reservation_id"],
                formal_session_binding=server_binding,
            )
            outcome = _normalize_task_outcome(
                raw_outcome,
                task=completed_task,
                persona=persona,
                server_binding=server_binding,
                task_contract_sha256=binding["task_contract_sha256"],
                initial_provider_count=initial_count,
            )
            outcomes.append(outcome)
            source_summary = _require_mapping(
                raw_outcome.get("source_summary"),
                code="formal_generation_source_receipt_invalid",
            )
            # A controlled real-provider receipt exists at this point.  If a
            # quality/fallback check rejects it, retain only its safe hash and
            # seal a formal FAIL rather than retrying or silently dropping it.
            completion_validator(source_summary)
            _assert_acceptable_source_receipt(_source_receipt(source_summary))
            if sum(item["actual_cost_cny_micros"] for item in outcomes) > normalized[
                "budget_limit_cny_micros"
            ]:
                raise FormalProviderAcceptanceBlocked("formal_cost_budget_exceeded")
            if sum(item["physical_dispatches"] for item in outcomes) > normalized[
                "max_physical_dispatches"
            ]:
                raise FormalProviderAcceptanceBlocked("formal_physical_dispatch_budget_exceeded")

        prepared_promotion = _validate_promotion_preparation(
            prepare_promotion(db, plan=normalized, outcomes=outcomes, reservation=reservation),
            outcomes=outcomes,
        )
        promotion_plan_sha256 = prepared_promotion["promotion_plan_sha256"]
        verification_by_persona = prepared_promotion["persona_verifications"]
        for outcome in outcomes:
            outcome.update(verification_by_persona[outcome["persona"]])
        success_report = _build_terminal_report(
            plan=normalized,
            status="SEALED_PASS",
            outcomes=outcomes,
            failure_reason=None,
            promotion_plan_sha256=promotion_plan_sha256,
        )

        def after_seal_hook(session: object, formal_run: object) -> object:
            result = after_seal_promotion(
                session,
                formal_run=formal_run,
                plan=normalized,
                prepared=prepared_promotion,
                outcomes=outcomes,
            )
            safe_result = _require_mapping(result, code="formal_promotion_receipt_invalid")
            if set(safe_result) != {"promotion_receipt_sha256"}:
                raise FormalProviderAcceptanceBlocked("formal_promotion_receipt_fields_invalid")
            _require_sha256(
                safe_result.get("promotion_receipt_sha256"),
                code="formal_promotion_receipt_invalid",
            )
            return safe_result

        terminal_attempted = True
        terminal_requested_status = "SEALED_PASS"
        formal_run = _call_session_completer(
            completer,
            db,
            reservation=reservation,
            status="SEALED_PASS",
            report=success_report,
            reason_code=None,
            after_seal_hook=after_seal_hook,
        )
        if str(getattr(formal_run, "status", "") or "") != "SEALED_PASS":
            return _failed_terminal_summary(
                plan=normalized,
                outcomes=outcomes,
                failure_reason="formal_promotion_transaction_failed",
                promotion_plan_sha256=promotion_plan_sha256,
                terminal={
                    "terminal_status": "FAILED",
                    "formal_acceptance_run_id": getattr(formal_run, "id", None),
                },
            )
        return {**success_report, "formal_acceptance_run_id": getattr(formal_run, "id", None)}
    except FormalProviderAcceptanceBlocked as exc:
        failure_reason = _safe_reason(str(exc))
    except Exception:
        # Never retain arbitrary exception text, which can contain a provider
        # response, prompt fragment, or connection credential.
        failure_reason = "formal_execution_failed"

    if terminal_attempted:
        # A writer exception may happen after its transaction has consumed the
        # ticket (notably a failed PASS promotion hook).  Never retry that
        # ticket; only a controlled read-only resolver may prove a safe FAIL.
        resolved_terminal = _call_session_terminal_resolver(
            terminal_resolver,
            db,
            reservation=reservation,
        )
        return _failed_terminal_summary(
            plan=normalized,
            outcomes=outcomes,
            failure_reason=(
                "formal_promotion_transaction_failed"
                if terminal_requested_status == "SEALED_PASS"
                else str(failure_reason or "formal_terminal_evidence_write_failed")
            ),
            promotion_plan_sha256=promotion_plan_sha256,
            terminal=resolved_terminal,
            unreceipted_physical_dispatches=_unreceipted_physical_dispatches(
                attempted_tasks, outcomes
            ),
        )

    unreceipted_physical_dispatches = _unreceipted_physical_dispatches(
        attempted_tasks, outcomes
    )
    failure_report = _build_terminal_report(
        plan=normalized,
        status="SEALED_FAIL",
        outcomes=outcomes,
        failure_reason=failure_reason,
        promotion_plan_sha256=promotion_plan_sha256,
        unreceipted_physical_dispatches=unreceipted_physical_dispatches,
    )
    if outcomes:
        # At least one controlled result receipt exists.  Preserve the quality
        # failure as an immutable formal run rather than discarding it through
        # the no-run writer.
        terminal_attempted = True
        terminal_requested_status = "SEALED_FAIL"
        try:
            formal_run = _call_session_completer(
                completer,
                db,
                reservation=reservation,
                status="SEALED_FAIL",
                report=failure_report,
                reason_code=failure_reason,
                after_seal_hook=None,
            )
        except Exception:
            resolved_terminal = _call_session_terminal_resolver(
                terminal_resolver,
                db,
                reservation=reservation,
            )
            return _failed_terminal_summary(
                plan=normalized,
                outcomes=outcomes,
                failure_reason=str(failure_reason or "formal_terminal_evidence_write_failed"),
                promotion_plan_sha256=promotion_plan_sha256,
                terminal=resolved_terminal,
                unreceipted_physical_dispatches=unreceipted_physical_dispatches,
            )
        if str(getattr(formal_run, "status", "") or "") != "SEALED_FAIL":
            raise FormalProviderAcceptanceBlocked("formal_terminal_status_invalid")
        return {**failure_report, "formal_acceptance_run_id": getattr(formal_run, "id", None)}

    # No receipt exists: this must not manufacture a formal acceptance run.
    # The durable ticket is still consumed so an attacker cannot resume it.
    try:
        terminal = _call_session_failer(
            failer,
            db,
            reservation=reservation,
            report=failure_report,
            reason_code=str(failure_reason or "formal_execution_failed"),
        )
    except Exception:
        resolved_terminal = _call_session_terminal_resolver(
            terminal_resolver,
            db,
            reservation=reservation,
        )
        return _failed_terminal_summary(
            plan=normalized,
            outcomes=outcomes,
            failure_reason=str(failure_reason or "formal_terminal_evidence_write_failed"),
            promotion_plan_sha256=promotion_plan_sha256,
            terminal=resolved_terminal,
            unreceipted_physical_dispatches=unreceipted_physical_dispatches,
        )
    return _failed_terminal_summary(
        plan=normalized,
        outcomes=outcomes,
        failure_reason=str(failure_reason or "formal_execution_failed"),
        promotion_plan_sha256=promotion_plan_sha256,
        terminal=terminal,
        unreceipted_physical_dispatches=unreceipted_physical_dispatches,
    )


def _read_plan(path: Path) -> Mapping[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FormalProviderPlanError("plan_unavailable") from exc
    return _require_mapping(value, code="plan_not_object")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-dispatch / explicit-live formal Provider acceptance coordinator"
    )
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "reserved for the formal-delivery coordinator; this standalone CLI "
            "never self-authorizes Provider execution"
        ),
    )
    args = parser.parse_args(argv)
    try:
        plan = parse_formal_provider_acceptance_plan(_read_plan(args.plan))
        if not args.live:
            print(json.dumps(zero_dispatch_preflight(plan), ensure_ascii=False, sort_keys=True))
            return 0
        # A CLI flag and a metadata-only plan are never Provider authority.
        # The controlled formal-delivery coordinator must call the Python
        # entry point with a freshly persisted, server-owned preflight
        # authorization.  Block before importing a DB session, preparing
        # targets, reserving a ticket, or reaching any execution adapter.
        raise FormalProviderAcceptanceBlocked("formal_coordinator_authorization_required")
    except FormalProviderPlanError as exc:
        print(json.dumps({"status": "INVALID", "error": _safe_reason(str(exc), default="plan_invalid")}, ensure_ascii=False))
        return 2
    except FormalProviderAcceptanceBlocked as exc:
        print(json.dumps({"status": "BLOCKED", "error": _safe_reason(str(exc), default="formal_precondition_failed")}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if summary["status"] == "SEALED_PASS" else 1


if __name__ == "__main__":  # pragma: no cover - CLI boundary
    raise SystemExit(main())
