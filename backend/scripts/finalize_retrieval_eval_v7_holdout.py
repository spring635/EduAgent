from __future__ import annotations

"""Append terminal v7 holdout evidence to the frozen evaluation protocol.

This is intentionally an evidence-only tool.  It cannot reserve or rerun a
holdout.  ``--write`` is allowed only after the generic runner has produced a
terminal, hash-bound state and the append-only holdout report.  Both PASS and
FAIL are finalizable so a failed one-time holdout remains durable evidence for
the next dataset version rather than becoming an invitation to retry.
"""

import argparse
import copy
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.canonical_hash_service import canonical_sha256

try:
    from scripts import generate_retrieval_eval_v7 as v7
    from scripts import run_retrieval_eval_v7_holdout_once as holdout_once
except ModuleNotFoundError:  # Direct ``python scripts/...`` invocation.
    import generate_retrieval_eval_v7 as v7
    import run_retrieval_eval_v7_holdout_once as holdout_once


DATA_DIR = holdout_once.DATA_DIR
DATASET_PATH = holdout_once.DATASET_PATH
FREEZE_PATH = holdout_once.FREEZE_PATH
STATE_PATH = holdout_once.STATE_PATH
BASELINE_PATH = holdout_once.BASELINE_PATH
HOLDOUT_REPORT_PATH = holdout_once.HOLDOUT_REPORT_PATH
PRE_HOLDOUT_RECEIPT_PATH = holdout_once.PRE_HOLDOUT_RECEIPT_PATH
REPOSITORY_DIR = holdout_once.REPOSITORY_DIR
ROOT_WORKTREE_DIR = holdout_once.ROOT_WORKTREE_DIR


class HoldoutFinalizationError(RuntimeError):
    """Terminal evidence is absent, inconsistent, or unsafe to append."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate or append the terminal retrieval-eval-v7 holdout "
            "evidence. This command never executes holdout."
        )
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate terminal inputs and show the planned immutable result.",
    )
    action.add_argument(
        "--write",
        action="store_true",
        help="Append terminal evidence to the v7 freeze once.",
    )
    action.add_argument(
        "--check",
        action="store_true",
        help="Verify an already finalized v7 freeze without writing it.",
    )
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--freeze", type=Path, default=FREEZE_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--gate-receipt", type=Path, default=PRE_HOLDOUT_RECEIPT_PATH)
    parser.add_argument("--report", type=Path, default=HOLDOUT_REPORT_PATH)
    parser.add_argument(
        "--candidate-commit",
        help="Optional candidate commit, which must equal the development freeze.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = finalize_or_check(args)
    except HoldoutFinalizationError as exc:
        print(
            json.dumps(
                {"status": "BLOCKED", "reason": str(exc)},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 3
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


def finalize_or_check(args: argparse.Namespace) -> dict[str, Any]:
    """Validate terminal evidence, optionally append it, and return a receipt.

    The terminal state/report checks always happen before any write.  Therefore
    calling ``--dry-run`` or ``--write`` while holdout is still NOT_RUN is a
    read-only refusal; it cannot create a reservation, report, or state field.
    """

    paths = _resolve_paths(args)
    freeze = _read_json(paths["freeze"])
    state = _read_json(paths["state"])
    report = _read_json_required(paths["report"], "v7_holdout_report_missing")
    terminal = _validate_terminal_inputs(
        paths=paths,
        freeze=freeze,
        state=state,
        report=report,
        supplied_candidate_commit=getattr(args, "candidate_commit", None),
        # --check 只验证冻结 receipt，不比较当前可变根树 status（整改）
        root_protection_from_receipt=bool(args.check),
    )
    expected = _build_final_freeze(freeze=freeze, terminal=terminal)

    if args.check:
        _validate_already_finalized(
            current=freeze,
            expected=expected,
            freeze_path=paths["freeze"],
        )
        status = "PASS"
    elif args.write:
        _assert_write_is_allowed(freeze)
        _write_json_atomically(paths["freeze"], expected)
        _validate_already_finalized(
            current=_read_json(paths["freeze"]),
            expected=expected,
            freeze_path=paths["freeze"],
        )
        status = "FINALIZED"
    else:
        status = "READY_TO_FINALIZE"

    return {
        "status": status,
        "dataset_id": "retrieval-eval-v7",
        "holdout_status": terminal["status"],
        "holdout_consumed": True,
        "candidate_signature": terminal["candidate_signature"],
        "report_raw_sha256": terminal["report_raw_sha256"],
        "report_canonical_json_sha256": terminal[
            "report_canonical_json_sha256"
        ],
        "stage6_offline_status": (
            "OFFLINE_PASS" if terminal["status"] == "PASS" else "HOLDOUT_FAIL"
        ),
        "stage7_offline_development": (
            "ALLOWED" if terminal["status"] == "PASS" else "BLOCKED"
        ),
    }


def _resolve_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths = {
        "dataset": Path(args.dataset).resolve(),
        "freeze": Path(args.freeze).resolve(),
        "state": Path(args.state).resolve(),
        "baseline": Path(args.baseline).resolve(),
        "gate_receipt": Path(args.gate_receipt).resolve(),
        "report": Path(args.report).resolve(),
    }
    expected = {
        "dataset": DATASET_PATH.resolve(),
        "freeze": FREEZE_PATH.resolve(),
        "state": STATE_PATH.resolve(),
        "baseline": BASELINE_PATH.resolve(),
        "gate_receipt": PRE_HOLDOUT_RECEIPT_PATH.resolve(),
        "report": HOLDOUT_REPORT_PATH.resolve(),
    }
    for key, target in expected.items():
        if paths[key] != target:
            raise HoldoutFinalizationError(f"v7_{key}_path_must_be_frozen")
    for key in ("dataset", "freeze", "state", "baseline"):
        if not paths[key].is_file():
            raise HoldoutFinalizationError(f"v7_{key}_missing")
    return paths


def _validate_terminal_inputs(
    *,
    paths: Mapping[str, Path],
    freeze: Mapping[str, Any],
    state: Mapping[str, Any],
    report: Mapping[str, Any],
    supplied_candidate_commit: str | None,
    root_protection_from_receipt: bool = False,
) -> dict[str, Any]:
    """Return a hash-bound, terminal representation of the consumed holdout."""

    development = _required_mapping(freeze, "development_result")
    candidate = _required_mapping(development, "candidate_freeze")
    if (
        development.get("status") != "PASS"
        or development.get("holdout_status") not in {"NOT_RUN", "PASS", "FAIL"}
        or development.get("development_attempt_number") != 2
        or development.get("report_path")
        != "evidence/retrieval-eval-v7-development-attempt-02.json"
        or development.get("state_path") != STATE_PATH.name
    ):
        raise HoldoutFinalizationError("v7_development_freeze_invalid")
    candidate_commit = _required_string(candidate, "candidate_implementation_commit")
    if supplied_candidate_commit is not None and supplied_candidate_commit != candidate_commit:
        raise HoldoutFinalizationError("v7_candidate_commit_differs_from_freeze")
    if root_protection_from_receipt:
        _assert_candidate_still_frozen(
            candidate_commit,
            candidate,
            # A terminal --check verifies an already sealed historical
            # candidate. It must not treat later work in a different
            # candidate worktree as a mutation of the consumed v7 evidence.
            frozen_check=True,
        )
    else:
        # Preserve the established write/dry-run call contract as well as its
        # live-worktree protection.
        _assert_candidate_still_frozen(candidate_commit, candidate)
    # 整改（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：--check 只验证冻结 receipt，
    # 不再比较当前可变根树 status（一次性 holdout 执行前的根树保护仅在 write/dry-run 保留）
    if root_protection_from_receipt:
        root_protection = _root_protection_from_receipt(_read_json(paths["gate_receipt"]))
    else:
        root_protection = _verify_root_protection()
    _validate_gate_receipt_for_terminal(
        path=paths["gate_receipt"],
        dataset=_read_json(paths["dataset"]),
        freeze=freeze,
        development_report_path=paths["freeze"].parent
        / str(development.get("report_path") or ""),
        development_state_raw_sha256=_required_string(
            development, "state_sha256"
        ),
        candidate_commit=candidate_commit,
        candidate_signature=_required_string(
            development, "candidate_signature_at_execution"
        ),
        root_protection=root_protection,
    )
    gate_receipt_path = _safe_relative_data_path(paths["gate_receipt"])
    gate_receipt_raw_sha256 = holdout_once._sha256_file(paths["gate_receipt"])
    gate_receipt_canonical_sha256 = canonical_sha256(
        _read_json(paths["gate_receipt"])
    )

    dataset_sha256 = holdout_once._sha256_file(paths["dataset"])
    baseline_sha256 = holdout_once._sha256_file(paths["baseline"])
    candidate_signature = _required_string(
        development, "candidate_signature_at_execution"
    )
    definition_sha256 = _required_string(
        development, "evaluation_definition_sha256"
    )
    if (
        state.get("contract_version") != "knowledge.retrieval-eval-state.v2"
        or state.get("dataset_id") != "retrieval-eval-v7"
        or state.get("dataset_version") != "7"
        or state.get("dataset_sha256") != dataset_sha256
        or state.get("development_status") != "PASS"
        or state.get("candidate_signature") != candidate_signature
        or state.get("evaluation_definition_sha256") != definition_sha256
    ):
        raise HoldoutFinalizationError("v7_terminal_state_identity_invalid")

    holdout = _required_mapping(state, "holdout")
    status = holdout.get("status")
    if status not in {"PASS", "FAIL"} or state.get("holdout_status") != status:
        raise HoldoutFinalizationError("v7_holdout_not_terminal")
    if development.get("holdout_status") not in {"NOT_RUN", status}:
        raise HoldoutFinalizationError("v7_development_holdout_status_mismatch")
    reservation_id = _required_string(holdout, "reservation_id")
    if state.get("holdout_reservation") != reservation_id:
        raise HoldoutFinalizationError("v7_terminal_reservation_invalid")

    report_raw_sha256 = holdout_once._sha256_file(paths["report"])
    report_canonical_sha256 = canonical_sha256(report)
    report_relative_path = _safe_relative_data_path(paths["report"])
    state_relative_path = _safe_relative_data_path(paths["state"])
    if (
        report.get("contract_version") != "knowledge.retrieval-eval-report.v1"
        or report.get("evaluation_kind") != "candidate"
        or report.get("dataset_id") != "retrieval-eval-v7"
        or report.get("dataset_version") != "7"
        or report.get("dataset_sha256") != dataset_sha256
        or report.get("split") != "holdout"
        or report.get("status") != status
        or report.get("candidate_signature") != candidate_signature
        or report.get("evaluation_definition_sha256") != definition_sha256
        or report.get("development_attempt_number")
        != development.get("development_attempt_number")
        or report.get("evaluation_reservation") != reservation_id
        or report.get("baseline_sha256") != baseline_sha256
    ):
        raise HoldoutFinalizationError("v7_terminal_report_identity_invalid")
    if (
        holdout.get("candidate_signature") != candidate_signature
        or holdout.get("development_attempt_number")
        != development.get("development_attempt_number")
        or holdout.get("baseline_sha256") != baseline_sha256
        or holdout.get("report_path") != report_relative_path
        or holdout.get("report_raw_sha256") != report_raw_sha256
        or holdout.get("report_canonical_json_sha256") != report_canonical_sha256
        or holdout.get("report_sha256") != report_canonical_sha256
        or state.get("holdout_report_sha256") != report_canonical_sha256
    ):
        raise HoldoutFinalizationError("v7_terminal_state_report_binding_invalid")

    gates = report.get("gates")
    if not isinstance(gates, list) or not gates or any(
        not isinstance(gate, Mapping) or not isinstance(gate.get("passed"), bool)
        for gate in gates
    ):
        raise HoldoutFinalizationError("v7_terminal_report_gates_invalid")
    all_gates_passed = all(gate["passed"] for gate in gates)
    if (status == "PASS") != all_gates_passed:
        raise HoldoutFinalizationError("v7_terminal_status_gate_mismatch")
    metrics = _required_mapping(report, "metrics")
    if (
        metrics.get("case_count") != 30
        or metrics.get("answerable_count") != 24
        or metrics.get("no_answer_count") != 6
        or not isinstance(metrics.get("no_answer_strict_abstention_count"), int)
        or not isinstance(metrics.get("answerable_not_insufficient_count"), int)
        or not isinstance(metrics.get("runtime_network_dispatch_count"), int)
        or not isinstance(metrics.get("external_call_count"), int)
        or not isinstance(metrics.get("external_cost_usd"), (int, float))
    ):
        raise HoldoutFinalizationError("v7_terminal_metrics_invalid")

    return {
        "status": status,
        "candidate_signature": candidate_signature,
        "evaluation_definition_sha256": definition_sha256,
        "development_attempt_number": development["development_attempt_number"],
        "reservation_id": reservation_id,
        "report_path": report_relative_path,
        "report_raw_sha256": report_raw_sha256,
        "report_canonical_json_sha256": report_canonical_sha256,
        "state_path": state_relative_path,
        "state_sha256": holdout_once._sha256_file(paths["state"]),
        "state_canonical_json_sha256": canonical_sha256(state),
        "pre_holdout_gate_receipt_path": gate_receipt_path,
        "pre_holdout_gate_receipt_raw_sha256": gate_receipt_raw_sha256,
        "pre_holdout_gate_receipt_canonical_json_sha256": (
            gate_receipt_canonical_sha256
        ),
        "failed_gates": [
            gate["name"]
            for gate in gates
            if gate["passed"] is not True and isinstance(gate.get("name"), str)
        ],
        "gate_count": len(gates),
        "passed_gate_count": sum(1 for gate in gates if gate["passed"]),
        "metrics": dict(metrics),
    }


def _assert_candidate_still_frozen(
    candidate_commit: str,
    candidate: Mapping[str, Any],
    *,
    frozen_check: bool = False,
) -> None:
    try:
        resolved = development_freeze_commit(candidate_commit)
    except holdout_once.HoldoutPreflightError as exc:
        raise HoldoutFinalizationError("v7_candidate_implementation_drift") from exc
    expected_hashes = candidate.get("candidate_implementation_files_sha256")
    expected_files = set(holdout_once.development_freeze._CANDIDATE_IMPLEMENTATION_FILES)
    if (
        not isinstance(expected_hashes, Mapping)
        or set(expected_hashes) != expected_files
        or any(
            not isinstance(value, str) or len(value) != 64
            for value in expected_hashes.values()
        )
    ):
        raise HoldoutFinalizationError("v7_candidate_hash_freeze_invalid")
    if frozen_check:
        actual_hashes = _frozen_candidate_file_hashes(
            candidate_commit=resolved,
            expected_files=expected_hashes,
        )
    else:
        try:
            holdout_once._assert_candidate_git_clean(resolved)
        except holdout_once.HoldoutPreflightError as exc:
            raise HoldoutFinalizationError(
                "v7_candidate_implementation_drift"
            ) from exc
        actual_hashes = {
            relative: holdout_once._sha256_file(BACKEND_DIR / str(relative))
            for relative in expected_hashes
        }
    if actual_hashes != dict(expected_hashes):
        raise HoldoutFinalizationError("v7_candidate_hash_drift")


def _frozen_candidate_file_hashes(
    *,
    candidate_commit: str,
    expected_files: Mapping[str, Any],
) -> dict[str, str]:
    """Hash v7's recorded files from the immutable Git commit, never HEAD.

    The evaluation evidence was bound to a historical commit.  A check after
    later feature work must verify those Git blobs, while ``--write`` and
    ``--dry-run`` retain their current-worktree protection above.
    """

    hashes: dict[str, str] = {}
    for relative in expected_files:
        result = holdout_once._run_git(
            ["show", f"{candidate_commit}:backend/{relative}"],
            cwd=holdout_once.REPOSITORY_DIR,
            check=False,
            text=False,
        )
        if result.returncode != 0 or not isinstance(result.stdout, bytes):
            raise HoldoutFinalizationError("v7_candidate_implementation_drift")
        hashes[str(relative)] = hashlib.sha256(result.stdout).hexdigest()
    return hashes


def development_freeze_commit(candidate_commit: str) -> str:
    try:
        return holdout_once.development_freeze._resolve_candidate_commit(candidate_commit)
    except SystemExit as exc:
        raise HoldoutFinalizationError("v7_candidate_commit_invalid") from exc


def _root_protection_from_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """从冻结的 pre-holdout gate receipt 读取 root protection receipt（--check 模式）。

    只验证冻结 receipt 的 protected_root_tree 结构完整（不比较当前可变根树 status）；
    一次性 holdout 执行前的根树保护仍由 write/dry-run 路径的 _verify_root_protection 承担。
    """
    protected = receipt.get("protected_root_tree")
    if not isinstance(protected, Mapping):
        raise HoldoutFinalizationError("v7_root_protection_receipt_missing")
    for key in (
        "learning_center_vue_sha256",
        "subsequent_development_plan_sha256",
        "subsequent_development_implementation_plan_sha256",
        "backups_untouched",
    ):
        if key not in protected:
            raise HoldoutFinalizationError("v7_root_protection_receipt_invalid")
    return {
        "source": "frozen_pre_holdout_receipt",
        "receipt": dict(protected),
    }


def _verify_root_protection() -> dict[str, Any]:
    try:
        return holdout_once._verify_root_protection(ROOT_WORKTREE_DIR)
    except holdout_once.HoldoutPreflightError as exc:
        raise HoldoutFinalizationError("v7_root_protection_invalid") from exc


def _validate_gate_receipt_for_terminal(
    *,
    path: Path,
    dataset: Mapping[str, Any],
    freeze: Mapping[str, Any],
    development_report_path: Path,
    development_state_raw_sha256: str,
    candidate_commit: str,
    candidate_signature: str,
    root_protection: Mapping[str, Any],
) -> None:
    report = _read_json_required(
        development_report_path,
        "v7_development_report_missing_for_gate_receipt",
    )
    try:
        holdout_once._validate_gate_receipt(
            path=path,
            dataset=dataset,
            freeze=freeze,
            development_report=report,
            development_state_raw_sha256=development_state_raw_sha256,
            candidate_commit=candidate_commit,
            candidate_signature=candidate_signature,
            root_protection=root_protection,
            pre_holdout_freeze=_pre_holdout_freeze_view(freeze),
        )
    except holdout_once.HoldoutPreflightError as exc:
        raise HoldoutFinalizationError("v7_pre_holdout_gate_receipt_invalid") from exc


def _build_final_freeze(
    *, freeze: Mapping[str, Any], terminal: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the only append-only terminal representation for this report."""

    metrics = _required_mapping(terminal, "metrics")
    status = _required_string(terminal, "status")
    if status not in {"PASS", "FAIL"}:
        raise HoldoutFinalizationError("v7_terminal_status_invalid")
    if (
        not isinstance(terminal.get("gate_count"), int)
        or not isinstance(terminal.get("passed_gate_count"), int)
    ):
        raise HoldoutFinalizationError("v7_terminal_gate_count_missing")
    finalized = copy.deepcopy(dict(freeze))
    development = finalized.get("development_result")
    if isinstance(development, dict):
        development["holdout_status"] = status
    finalized["holdout_result"] = {
        "status": status,
        "consumed": True,
        "candidate_signature_at_execution": terminal["candidate_signature"],
        "evaluation_definition_sha256": terminal["evaluation_definition_sha256"],
        "development_attempt_number": terminal["development_attempt_number"],
        "reservation_id": terminal["reservation_id"],
        "report_path": terminal["report_path"],
        "report_sha256": terminal["report_raw_sha256"],
        "report_raw_sha256": terminal["report_raw_sha256"],
        "report_canonical_json_sha256": terminal[
            "report_canonical_json_sha256"
        ],
        "state_path": terminal["state_path"],
        "state_sha256": terminal["state_sha256"],
        "state_canonical_json_sha256": terminal["state_canonical_json_sha256"],
        "pre_holdout_gate_receipt_path": terminal[
            "pre_holdout_gate_receipt_path"
        ],
        "pre_holdout_gate_receipt_raw_sha256": terminal[
            "pre_holdout_gate_receipt_raw_sha256"
        ],
        "pre_holdout_gate_receipt_canonical_json_sha256": terminal[
            "pre_holdout_gate_receipt_canonical_json_sha256"
        ],
        "failed_gates": list(terminal["failed_gates"]),
        "no_answer_strict_abstention": (
            f"{metrics['no_answer_strict_abstention_count']}/"
            f"{metrics['no_answer_count']}"
        ),
        "answerable_not_false_insufficient": (
            f"{metrics['answerable_not_insufficient_count']}/"
            f"{metrics['answerable_count']}"
        ),
        "runtime_network_dispatch_count": metrics["runtime_network_dispatch_count"],
        "external_call_count": metrics["external_call_count"],
        "external_cost_usd": metrics["external_cost_usd"],
        "fallback_count": metrics.get("fallback_count"),
        "index_build_seconds": metrics.get("index_build_seconds"),
        "cpu_latency_p95_ms": metrics.get("latency_p95_ms"),
        "programmatic_gate_count": terminal["gate_count"],
        "programmatic_passed_gate_count": terminal["passed_gate_count"],
    }
    finalized["version_disposition"] = {
        "status": "HOLDOUT_PASS" if status == "PASS" else "HOLDOUT_FAIL",
        "development": "PASS",
        "candidate": "FROZEN",
        "stage6_offline_status": (
            "OFFLINE_PASS" if status == "PASS" else "HOLDOUT_FAIL"
        ),
        "stage7_offline_development": (
            "ALLOWED" if status == "PASS" else "BLOCKED"
        ),
        "holdout": {
            "status": status,
            "consumed": True,
            "reservation_id": terminal["reservation_id"],
            "report_path": terminal["report_path"],
        },
    }
    return finalized


def _assert_write_is_allowed(freeze: Mapping[str, Any]) -> None:
    result = freeze.get("holdout_result")
    disposition = freeze.get("version_disposition")
    if (
        result
        != {
            "status": "NOT_RUN",
            "consumed": False,
            "candidate_signature_at_execution": None,
            "report_path": None,
        }
        or not isinstance(disposition, Mapping)
        or disposition.get("status") != "DEVELOPMENT_PASS_FROZEN"
    ):
        raise HoldoutFinalizationError("v7_holdout_freeze_already_finalized")


def _validate_already_finalized(
    *,
    current: Mapping[str, Any],
    expected: Mapping[str, Any],
    freeze_path: Path,
) -> None:
    _validate_append_only_freeze(current=current, freeze_path=freeze_path)
    if dict(current) != dict(expected):
        raise HoldoutFinalizationError("v7_final_freeze_evidence_mismatch")


def _validate_append_only_freeze(*, current: Mapping[str, Any], freeze_path: Path) -> None:
    try:
        _dataset, initial = v7.build_artifacts()
        v7._validate_append_only_freeze(
            initial_freeze=initial,
            current_freeze=current,
            current_freeze_bytes=freeze_path.read_bytes(),
        )
    except (OSError, ValueError) as exc:
        raise HoldoutFinalizationError("v7_append_only_freeze_invalid") from exc


def _pre_holdout_freeze_view(freeze: Mapping[str, Any]) -> dict[str, Any]:
    """Reconstruct the dev-frozen view that the gate receipt was bound to."""

    result = copy.deepcopy(dict(freeze))
    development = result.get("development_result")
    if isinstance(development, dict):
        development["holdout_status"] = "NOT_RUN"
    result["holdout_result"] = {
        "status": "NOT_RUN",
        "consumed": False,
        "candidate_signature_at_execution": None,
        "report_path": None,
    }
    result["version_disposition"] = {
        "status": "DEVELOPMENT_PASS_FROZEN",
        "development": "PASS",
        "candidate": "FROZEN",
        "holdout": {
            "status": "NOT_RUN",
            "reservation_created": False,
            "execution_started": False,
            "report_created": False,
            "consumed": False,
        },
    }
    return result


def _safe_relative_data_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(DATA_DIR.resolve()).as_posix()
    except ValueError as exc:
        raise HoldoutFinalizationError("v7_evidence_path_outside_data_dir") from exc


def _read_json(path: Path) -> dict[str, Any]:
    return _read_json_required(path, "v7_json_invalid")


def _read_json_required(path: Path, error: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HoldoutFinalizationError(error) from exc
    if not isinstance(value, dict):
        raise HoldoutFinalizationError(error)
    return value


def _required_mapping(value: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    item = value.get(key)
    if not isinstance(item, Mapping):
        raise HoldoutFinalizationError(f"v7_required_mapping_missing:{key}")
    return item


def _required_string(value: Mapping[str, Any], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item:
        raise HoldoutFinalizationError(f"v7_required_string_missing:{key}")
    return item


def _write_json_atomically(path: Path, value: Mapping[str, Any]) -> None:
    raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_bytes(raw)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
