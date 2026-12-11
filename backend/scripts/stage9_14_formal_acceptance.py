"""Formal Stage 9-14 acceptance result contract.

The runner's live execution adapter is intentionally separate from this module:
this module only evaluates already-safe per-persona summaries.  It therefore
supports offline contract tests without importing a Provider client or retaining
raw prompts, responses, credentials, or private grounding text.
"""

from __future__ import annotations

import argparse
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence


REQUIRED_PERSONAS = ("beginner", "backend_developer", "knowledge_operator")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SESSION_RE = re.compile(r"^formal-accept-[0-9a-f]{8}-[0-9]{3}$")
_REQUIRED_BOOLEAN_FIELDS = (
    "schema_passed",
    "typed_blocks_verified",
    "scene_action_verified",
    "multi_agent_verified",
    "learning_projection_verified",
)
_SAFE_EVIDENCE_FIELDS = frozenset(
    {
        "trace_id",
        "safe_trace_sha256",
        "status",
        "cost",
        "actual_cost_cny",
        "physical_dispatches",
        "logical_dispatches",
        "candidate_sha",
        "session_id",
        "artifact_hash",
        "report_sha256",
    }
)


class FormalAcceptanceContractError(ValueError):
    """A formal acceptance summary cannot be trusted."""


def _decimal(value: object, *, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise FormalAcceptanceContractError(f"{field} must be decimal") from exc
    if not result.is_finite() or result < Decimal("0"):
        raise FormalAcceptanceContractError(f"{field} must be non-negative")
    return result


def _require_candidate(value: object) -> str:
    normalized = str(value or "").lower()
    if not _GIT_SHA_RE.fullmatch(normalized):
        raise FormalAcceptanceContractError("candidate_sha must be a full lowercase Git SHA")
    return normalized


def _validate_session(value: object, candidate_sha: str) -> str:
    session_id = str(value or "")
    if not _SESSION_RE.fullmatch(session_id):
        raise FormalAcceptanceContractError("session_id is invalid")
    if session_id.split("-")[2] != candidate_sha[:8]:
        raise FormalAcceptanceContractError("session_id candidate SHA prefix mismatch")
    return session_id


def redact_evidence(value: Mapping[str, Any]) -> dict[str, Any]:
    """Project a safe, non-content-bearing evidence subset for archives."""

    result: dict[str, Any] = {}
    for key in _SAFE_EVIDENCE_FIELDS:
        item = value.get(key)
        if item is None:
            continue
        if isinstance(item, (str, int, float, bool)) and not isinstance(item, bytes):
            result[key] = item
    return result


def _validate_result_shape(result: Mapping[str, Any]) -> dict[str, Any]:
    persona = str(result.get("persona") or "")
    if persona not in REQUIRED_PERSONAS:
        raise FormalAcceptanceContractError(f"unknown persona {persona!r}")
    if result.get("execution_mode") != "real_provider":
        raise FormalAcceptanceContractError(f"{persona}: execution_mode must be real_provider")
    if result.get("provider_role") != "generation":
        raise FormalAcceptanceContractError(f"{persona}: provider_role must be generation")
    trace_sha = str(result.get("safe_trace_sha256") or "").lower()
    if not _SHA256_RE.fullmatch(trace_sha):
        raise FormalAcceptanceContractError(f"{persona}: safe_trace_sha256 is invalid")
    dispatches = result.get("physical_dispatches")
    if isinstance(dispatches, bool) or not isinstance(dispatches, int) or dispatches < 0:
        raise FormalAcceptanceContractError(f"{persona}: physical_dispatches must be non-negative")
    gate_artifact_count = result.get("formal_gate_artifact_count")
    if isinstance(gate_artifact_count, bool) or not isinstance(gate_artifact_count, int) or gate_artifact_count < 1:
        raise FormalAcceptanceContractError(f"{persona}: formal_gate_artifact_count must be positive")
    normalized = dict(result)
    normalized["persona"] = persona
    normalized["safe_trace_sha256"] = trace_sha
    normalized["physical_dispatches"] = dispatches
    normalized["formal_gate_artifact_count"] = gate_artifact_count
    normalized["actual_cost_cny"] = _decimal(result.get("actual_cost_cny"), field=f"{persona}.actual_cost_cny")
    for field in _REQUIRED_BOOLEAN_FIELDS:
        if not isinstance(result.get(field), bool):
            raise FormalAcceptanceContractError(f"{persona}: {field} must be bool")
    if not isinstance(result.get("fallback_used"), bool):
        raise FormalAcceptanceContractError(f"{persona}: fallback_used must be bool")
    return normalized


def evaluate_acceptance_results(
    *,
    candidate_sha: str,
    session_id: str,
    results: Sequence[Mapping[str, Any]],
    budget_cny: str | Decimal,
    max_physical_dispatches: int,
) -> dict[str, Any]:
    """Evaluate three safe summaries; this does not dispatch a Provider."""

    candidate = _require_candidate(candidate_sha)
    checked_session = _validate_session(session_id, candidate)
    if isinstance(max_physical_dispatches, bool) or max_physical_dispatches < 1:
        raise FormalAcceptanceContractError("max_physical_dispatches must be positive")
    budget = _decimal(budget_cny, field="budget_cny")
    if len(results) != len(REQUIRED_PERSONAS):
        raise FormalAcceptanceContractError("results must include exactly the three required personas")
    normalized = [_validate_result_shape(result) for result in results]
    personas = tuple(item["persona"] for item in normalized)
    if set(personas) != set(REQUIRED_PERSONAS) or len(set(personas)) != len(REQUIRED_PERSONAS):
        raise FormalAcceptanceContractError("results personas must be unique and complete")

    blockers: list[str] = []
    for item in normalized:
        persona = str(item["persona"])
        if item["fallback_used"]:
            blockers.append("fallback_used")
        for field in _REQUIRED_BOOLEAN_FIELDS:
            if not item[field]:
                blockers.append(f"{persona}:{field}")
    physical_dispatches = sum(int(item["physical_dispatches"]) for item in normalized)
    actual_cost = sum((item["actual_cost_cny"] for item in normalized), Decimal("0"))
    if physical_dispatches > max_physical_dispatches:
        blockers.append("physical_dispatch_budget_exceeded")
    if actual_cost > budget:
        blockers.append("cost_budget_exceeded")

    status = "PASS" if not blockers else "FAIL"
    safe_results = [
        {
            "persona": item["persona"],
            "safe_trace_sha256": item["safe_trace_sha256"],
            "physical_dispatches": item["physical_dispatches"],
            "formal_gate_artifact_count": item["formal_gate_artifact_count"],
            "fallback_used": item["fallback_used"],
            **{field: item[field] for field in _REQUIRED_BOOLEAN_FIELDS},
        }
        for item in normalized
    ]
    return {
        "contract_version": "eduagent.stage9-14-formal-acceptance.v1",
        "candidate_sha": candidate,
        "session_id": checked_session,
        "status": status,
        "gate_state": {
            "real_llm": "PASS" if status == "PASS" else "FAIL",
            "phase4_6_exit_gate": "PASS" if status == "PASS" else "FAIL",
            "task7_formal_gate": "PASS" if status == "PASS" else "BLOCKED",
        },
        "actual_cost_cny": f"{actual_cost:.2f}",
        "budget_cny": f"{budget:.2f}",
        "physical_dispatches": physical_dispatches,
        "max_physical_dispatches": max_physical_dispatches,
        "blockers": blockers,
        "personas": safe_results,
    }


def _read_results(path: Path) -> list[Mapping[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FormalAcceptanceContractError("results file unavailable") from exc
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise FormalAcceptanceContractError("results file must be a list of objects")
    return data


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate safe Stage 9-14 formal summaries")
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--budget-cny", default="80.00")
    parser.add_argument("--max-physical-dispatches", type=int, default=160)
    args = parser.parse_args(argv)
    try:
        summary = evaluate_acceptance_results(
            candidate_sha=args.candidate_sha,
            session_id=args.session_id,
            results=_read_results(args.results),
            budget_cny=args.budget_cny,
            max_physical_dispatches=args.max_physical_dispatches,
        )
    except FormalAcceptanceContractError as exc:
        print(json.dumps({"status": "INVALID", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":  # pragma: no cover - CLI boundary
    raise SystemExit(main())
