from __future__ import annotations

"""Safely authorize and run the one-time retrieval-eval-v7 holdout.

The generic evaluation runner already owns the atomic holdout reservation and
state transition.  This thin v7-only wrapper adds the delivery controls that
must be true *before* that reservation is even attempted:

* the append-only v7 development freeze is internally consistent;
* the frozen candidate implementation has not drifted;
* a completed pre-holdout gate receipt binds the same frozen identity;
* the isolated worktree is clean and the known dirty root worktree is intact;
* no v7 holdout reservation or report exists yet.

With no action flag the command is deliberately read-only and performs the
preflight only.  ``--execute`` is the sole mode that can call the generic
runner.  It is intentionally unsuitable for development calibration and never
accepts alternate dataset/version paths.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.canonical_hash_service import canonical_sha256

try:
    from scripts import freeze_retrieval_eval_v7_development as development_freeze
except ModuleNotFoundError:  # Direct ``python scripts/...`` invocation.
    import freeze_retrieval_eval_v7_development as development_freeze


REPOSITORY_DIR = BACKEND_DIR.parent
ROOT_WORKTREE_DIR = REPOSITORY_DIR.parent.parent
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
EVIDENCE_DIR = DATA_DIR / "evidence"
DATASET_PATH = DATA_DIR / "retrieval-eval-v7.json"
FREEZE_PATH = DATA_DIR / "retrieval-eval-v7.freeze.json"
STATE_PATH = DATA_DIR / "retrieval-eval-v7.state.json"
BASELINE_PATH = DATA_DIR / "retrieval-eval-v7-keyword-baseline.json"
HOLDOUT_REPORT_PATH = EVIDENCE_DIR / "retrieval-eval-v7-holdout-once.json"
PRE_HOLDOUT_RECEIPT_PATH = EVIDENCE_DIR / "retrieval-eval-v7-pre-holdout-gates.json"
DEVELOPMENT_REPORT_PATH = (
    EVIDENCE_DIR / "retrieval-eval-v7-development-attempt-02.json"
)
DEVELOPMENT_CALIBRATION_PATH = (
    EVIDENCE_DIR / "retrieval-eval-v7-development-attempt-02-calibration.json"
)
SBOM_PATH = DATA_DIR / "retrieval-sbom-v1.json"
GENERIC_RUNNER_PATH = BACKEND_DIR / "scripts" / "run_retrieval_evaluation.py"

# These are deliberately immutable root-worktree facts, not a request for a
# clean root.  The root was intentionally dirty before Stage 6 remediation;
# its known files must remain byte-for-byte intact while the isolated worktree
# progresses.
PROTECTED_ROOT_FILES: dict[str, str] = {
    "frontend/src/views/user/LearningCenter.vue": (
        "47874D2A6EF131A810F34F7D7C07505A5E9FB3A9C457033F32761899ADDF0AE2"
    ),
    "后续开发计划.md": (
        "F36F0A7389BD50D7228D23C72CB7B34F910227939024C384A55B78511D02E10E"
    ),
    "后续开发实施方案.md": (
        "467AB072EC21A5DC119B59589A8CA4738ADDC6FB7B9D52C9C92C64834D35B7F9"
    ),
}
PROTECTED_BACKUP_FILES: dict[str, str] = {
    "backups/phase6/phase6-historical-isolate-20260716T085623Z-journal.json": (
        "A27ED6FC33BE0330E3BF79C40EEE0A6B1090FAF96D6DA3654717B3E07D03E146"
    ),
    "backups/phase6/phase6-historical-isolate-20260716T085623Z-zhixue.db": (
        "644C0C9232F417C4F1ECE6ACA55AA5C4699D1DE34CC551E1009C71DF7D15A911"
    ),
}
EXPECTED_ROOT_STATUS = frozenset(
    {
        " M frontend/src/views/user/LearningCenter.vue",
        " M 后续开发计划.md",
        "?? backups/",
        "?? 后续开发实施方案.md",
    }
)
EXPECTED_GATE_IDS = frozenset(
    {
        "stage5_6_focused_regression",
        "backend_full_provider_disabled",
        "provider_configuration_zero_dispatch",
        "retrieval_dependency_and_sbom",
        "python_compile_and_dataset_generators",
        "local_bge_socket_forbidden",
        "temporary_sqlite_migration_roundtrip",
        "frontend_full_gates",
        "v7_holdout_evidence_tools",
        "git_and_root_protection",
    }
)


class HoldoutPreflightError(RuntimeError):
    """A safety condition failed before the one-time holdout reservation."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Preflight or execute the single-use retrieval-eval-v7 holdout. "
            "The default is read-only preflight."
        )
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--preflight",
        action="store_true",
        help="Validate every precondition without reserving or running holdout.",
    )
    action.add_argument(
        "--execute",
        action="store_true",
        help="Run preflight, then delegate the one-time holdout to the generic runner.",
    )
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--freeze", type=Path, default=FREEZE_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--gate-receipt", type=Path, default=PRE_HOLDOUT_RECEIPT_PATH)
    parser.add_argument("--output", type=Path, default=HOLDOUT_REPORT_PATH)
    parser.add_argument(
        "--candidate-commit",
        help=(
            "Optional explicit candidate commit. If supplied it must equal the "
            "commit frozen by the v7 development receipt."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        preflight = run_preflight(args)
    except HoldoutPreflightError as exc:
        print(
            json.dumps(
                {"status": "BLOCKED", "reason": str(exc)},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 3

    if not args.execute:
        print(
            json.dumps(
                {
                    "status": "PREFLIGHT_PASS",
                    "dataset_id": "retrieval-eval-v7",
                    "candidate_commit": preflight["candidate_commit"],
                    "candidate_signature": preflight["candidate_signature"],
                    "output": str(preflight["output"]),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0

    completed = subprocess.run(
        _generic_runner_command(preflight),
        cwd=BACKEND_DIR,
        env=_offline_runner_environment(),
        check=False,
    )
    # A non-zero status is still valuable evidence: after the generic runner
    # has reserved holdout, a FAIL must be preserved rather than retried here.
    return completed.returncode


def run_preflight(args: argparse.Namespace) -> dict[str, Any]:
    """Validate every condition required before a v7 holdout reservation.

    This function is purposefully side-effect free.  It is public within this
    script so focused tests can exercise safety conditions without any model,
    database or holdout invocation.
    """

    paths = _resolve_paths(args)
    artifacts, candidate_commit = _validate_frozen_development(
        paths=paths,
        supplied_candidate_commit=getattr(args, "candidate_commit", None),
    )
    _validate_holdout_not_run(
        state=artifacts["state"],
        freeze=artifacts["freeze"],
        output=paths["output"],
    )

    # Deliberately validate the historical receipt before demanding a clean
    # isolated tree.  A missing receipt should be reported as the actionable
    # blocker even while this new tool itself is awaiting its first commit.
    root_protection = _verify_root_protection(ROOT_WORKTREE_DIR)
    _validate_gate_receipt(
        path=paths["gate_receipt"],
        dataset=artifacts["dataset"],
        freeze=artifacts["freeze"],
        development_report=artifacts["development_report"],
        development_state_raw_sha256=artifacts["development_state_raw_sha256"],
        candidate_commit=candidate_commit,
        candidate_signature=artifacts["candidate_signature"],
        root_protection=root_protection,
    )
    _assert_candidate_git_clean(candidate_commit)
    _assert_isolated_worktree_clean()
    _assert_git_diff_check()
    return {
        "candidate_commit": candidate_commit,
        "candidate_signature": artifacts["candidate_signature"],
        "dataset": paths["dataset"],
        "freeze": paths["freeze"],
        "state": paths["state"],
        "baseline": paths["baseline"],
        "output": paths["output"],
    }


def _resolve_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths = {
        "dataset": Path(args.dataset).resolve(),
        "freeze": Path(args.freeze).resolve(),
        "state": Path(args.state).resolve(),
        "baseline": Path(args.baseline).resolve(),
        "gate_receipt": Path(args.gate_receipt).resolve(),
        "output": Path(args.output).resolve(),
    }
    expected = {
        "dataset": DATASET_PATH.resolve(),
        "freeze": FREEZE_PATH.resolve(),
        "state": STATE_PATH.resolve(),
        "baseline": BASELINE_PATH.resolve(),
        "gate_receipt": PRE_HOLDOUT_RECEIPT_PATH.resolve(),
        "output": HOLDOUT_REPORT_PATH.resolve(),
    }
    for key, target in expected.items():
        if paths[key] != target:
            raise HoldoutPreflightError(f"v7_{key}_path_must_be_frozen")
    for key in ("dataset", "freeze", "state", "baseline"):
        if not paths[key].is_file():
            raise HoldoutPreflightError(f"v7_{key}_missing")
    if not GENERIC_RUNNER_PATH.is_file():
        raise HoldoutPreflightError("generic_runner_missing")
    return paths


def _validate_frozen_development(
    *,
    paths: Mapping[str, Path],
    supplied_candidate_commit: str | None,
) -> tuple[dict[str, Any], str]:
    """Reuse the established development-freeze verifier without rebuilding.

    Its ``--check`` path only reads artifacts and hashes the frozen candidate
    source; it never initializes the local BGE provider or accesses holdout
    cases.  Calling its internal validators here prevents the execution wrapper
    from accidentally becoming a second, subtly divergent definition of a
    frozen development PASS.
    """

    dev_paths = {
        "dataset": paths["dataset"],
        "freeze": paths["freeze"],
        "state": paths["state"],
        "report": DEVELOPMENT_REPORT_PATH.resolve(),
        "calibration": DEVELOPMENT_CALIBRATION_PATH.resolve(),
        "sbom": SBOM_PATH.resolve(),
    }
    for key, path in dev_paths.items():
        if not path.is_file():
            raise HoldoutPreflightError(f"v7_development_{key}_missing")
    try:
        development = development_freeze._load_and_validate_development_artifacts(
            dev_paths
        )
    except SystemExit as exc:
        raise HoldoutPreflightError("v7_development_evidence_invalid") from exc

    freeze = _read_json(paths["freeze"])
    candidate = freeze.get("development_result", {}).get("candidate_freeze")
    if not isinstance(candidate, Mapping):
        raise HoldoutPreflightError("v7_candidate_freeze_missing")
    frozen_commit = candidate.get("candidate_implementation_commit")
    if not isinstance(frozen_commit, str) or not frozen_commit:
        raise HoldoutPreflightError("v7_candidate_commit_missing")
    if supplied_candidate_commit is not None and supplied_candidate_commit != frozen_commit:
        raise HoldoutPreflightError("v7_candidate_commit_differs_from_freeze")
    try:
        candidate_commit = development_freeze._resolve_candidate_commit(frozen_commit)
        development_freeze._validate_frozen_candidate(
            paths=dev_paths,
            artifacts=development,
            candidate_commit=candidate_commit,
        )
    except SystemExit as exc:
        raise HoldoutPreflightError("v7_frozen_development_candidate_invalid") from exc

    dataset = _read_json(paths["dataset"])
    candidate_signature = str(development["candidate_signature"])
    baseline_sha256 = _sha256_file(paths["baseline"])
    frozen_baseline = freeze.get("keyword_baseline")
    if (
        not isinstance(frozen_baseline, Mapping)
        or frozen_baseline.get("path") != BASELINE_PATH.name
        or frozen_baseline.get("sha256") != baseline_sha256
        or frozen_baseline.get("status") != "FROZEN"
    ):
        raise HoldoutPreflightError("v7_keyword_baseline_binding_invalid")
    baseline = _read_json(paths["baseline"])
    if (
        baseline.get("dataset_id") != "retrieval-eval-v7"
        or baseline.get("dataset_version") != "7"
        or baseline.get("dataset_sha256") != _sha256_file(paths["dataset"])
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise HoldoutPreflightError("v7_keyword_baseline_identity_invalid")

    return (
        {
            "dataset": dataset,
            "freeze": freeze,
            "state": development["state"],
            "development_report": development["report"],
            "development_state_raw_sha256": development["state_raw_sha256"],
            "candidate_signature": candidate_signature,
        },
        candidate_commit,
    )


def _validate_holdout_not_run(
    *,
    state: Mapping[str, Any],
    freeze: Mapping[str, Any],
    output: Path,
) -> None:
    if output.exists() or output.with_suffix(output.suffix + ".tmp").exists():
        raise HoldoutPreflightError("v7_holdout_report_already_exists")
    forbidden_state_fields = {
        "holdout",
        "holdout_status",
        "holdout_reservation",
        "holdout_report_sha256",
    }
    present = sorted(key for key in forbidden_state_fields if key in state)
    if present:
        raise HoldoutPreflightError("v7_holdout_state_already_consumed")
    result = freeze.get("holdout_result")
    disposition = freeze.get("version_disposition")
    expected_result = {
        "status": "NOT_RUN",
        "consumed": False,
        "candidate_signature_at_execution": None,
        "report_path": None,
    }
    if result != expected_result:
        raise HoldoutPreflightError("v7_holdout_freeze_not_unconsumed")
    if (
        not isinstance(disposition, Mapping)
        or disposition.get("status") != "DEVELOPMENT_PASS_FROZEN"
        or disposition.get("development") != "PASS"
        or disposition.get("candidate") != "FROZEN"
        or disposition.get("holdout")
        != {
            "status": "NOT_RUN",
            "reservation_created": False,
            "execution_started": False,
            "report_created": False,
            "consumed": False,
        }
    ):
        raise HoldoutPreflightError("v7_holdout_disposition_not_unconsumed")


def _validate_gate_receipt(
    *,
    path: Path,
    dataset: Mapping[str, Any],
    freeze: Mapping[str, Any],
    development_report: Mapping[str, Any],
    development_state_raw_sha256: str,
    candidate_commit: str,
    candidate_signature: str,
    root_protection: Mapping[str, Any],
    pre_holdout_freeze: Mapping[str, Any] | None = None,
) -> None:
    if not path.is_file():
        raise HoldoutPreflightError("v7_pre_holdout_gate_receipt_missing")
    receipt = _read_json(path)
    if (
        receipt.get("contract_version")
        != "knowledge.retrieval-eval-pre-holdout-gate-receipt.v1"
        or receipt.get("overall_status") != "PASS"
    ):
        raise HoldoutPreflightError("v7_pre_holdout_gate_receipt_invalid")

    dataset_sha256 = _sha256_file(DATASET_PATH)
    evaluation_definition_sha256 = freeze.get("development_result", {}).get(
        "evaluation_definition_sha256"
    )
    receipt_freeze = pre_holdout_freeze or freeze
    evaluation = receipt.get("evaluation")
    if evaluation != {
        "dataset_id": "retrieval-eval-v7",
        "dataset_version": "7",
        "dataset_sha256": dataset_sha256,
        "baseline_path": BASELINE_PATH.name,
        "baseline_sha256": _sha256_file(BASELINE_PATH),
        "evaluation_definition_sha256": evaluation_definition_sha256,
    } or dataset.get("dataset_id") != "retrieval-eval-v7":
        raise HoldoutPreflightError("v7_gate_receipt_evaluation_binding_invalid")

    candidate = receipt.get("candidate")
    if candidate != {
        "commit": candidate_commit,
        "signature": candidate_signature,
        "implementation_diff_from_commit": 0,
        "implementation_change_after_candidate_freeze_allowed": False,
    }:
        raise HoldoutPreflightError("v7_gate_receipt_candidate_binding_invalid")
    if receipt.get("frozen_identity") != freeze.get("development_result", {}).get(
        "candidate_freeze"
    ):
        raise HoldoutPreflightError("v7_gate_receipt_frozen_identity_invalid")

    development = receipt.get("development_freeze")
    expected_development = {
        "freeze_path": FREEZE_PATH.name,
        "freeze_raw_sha256": _canonical_file_sha256(receipt_freeze),
        "freeze_canonical_json_sha256": canonical_sha256(receipt_freeze),
        "state_path": STATE_PATH.name,
        "state_raw_sha256": development_state_raw_sha256,
        "state_canonical_json_sha256": freeze.get("development_result", {}).get(
            "state_canonical_json_sha256"
        ),
        "development_attempt": 2,
        "development_report_path": (
            "evidence/retrieval-eval-v7-development-attempt-02.json"
        ),
        "development_report_raw_sha256": _sha256_file(DEVELOPMENT_REPORT_PATH),
        "development_report_canonical_json_sha256": canonical_sha256(
            development_report
        ),
        "development_status": "PASS",
        "development_case_count": 180,
        "development_answerable_not_false_insufficient": "144/144",
        "development_no_answer_strict_abstention": "36/36",
        "development_gate_count": 22,
        "development_passed_gate_count": 22,
    }
    if not isinstance(development, Mapping) or any(
        development.get(key) != value for key, value in expected_development.items()
    ):
        raise HoldoutPreflightError("v7_gate_receipt_development_binding_invalid")

    precondition = receipt.get("holdout_precondition")
    if precondition != {
        "status": "NOT_RUN",
        "consumed": False,
        "reservation_exists": False,
        "report_exists": False,
        "one_time_execution_authorized_after_this_receipt": True,
    }:
        raise HoldoutPreflightError("v7_gate_receipt_holdout_precondition_invalid")
    gates = receipt.get("gates")
    if (
        not isinstance(gates, list)
        or {gate.get("id") for gate in gates if isinstance(gate, Mapping)}
        != EXPECTED_GATE_IDS
        or len(gates) != len(EXPECTED_GATE_IDS)
        or any(
            not isinstance(gate, Mapping)
            or not isinstance(gate.get("id"), str)
            or gate.get("result") != "PASS"
            for gate in gates
        )
    ):
        raise HoldoutPreflightError("v7_gate_receipt_gate_results_invalid")

    protected = receipt.get("protected_root_tree")
    expected_protected = {
        "learning_center_vue_sha256": PROTECTED_ROOT_FILES[
            "frontend/src/views/user/LearningCenter.vue"
        ],
        "subsequent_development_plan_sha256": PROTECTED_ROOT_FILES[
            "后续开发计划.md"
        ],
        "subsequent_development_implementation_plan_sha256": PROTECTED_ROOT_FILES[
            "后续开发实施方案.md"
        ],
        "backups_untouched": True,
    }
    if protected != expected_protected or root_protection.get("receipt") != expected_protected:
        raise HoldoutPreflightError("v7_gate_receipt_root_protection_invalid")


def _assert_candidate_git_clean(candidate_commit: str) -> None:
    candidates = tuple(development_freeze._CANDIDATE_IMPLEMENTATION_FILES)
    result = _run_git(
        ["diff", "--quiet", candidate_commit, "--", *candidates],
        cwd=REPOSITORY_DIR,
        check=False,
    )
    if result.returncode != 0:
        raise HoldoutPreflightError("v7_candidate_implementation_drift")


def _assert_isolated_worktree_clean() -> None:
    result = _run_git(
        ["status", "--porcelain=v1", "-z"],
        cwd=REPOSITORY_DIR,
        check=True,
        text=False,
    )
    if result.stdout:
        raise HoldoutPreflightError("v7_isolated_worktree_not_clean")


def _assert_git_diff_check() -> None:
    result = _run_git(["diff", "--check"], cwd=REPOSITORY_DIR, check=False)
    if result.returncode != 0:
        raise HoldoutPreflightError("v7_git_diff_check_failed")


def _verify_root_protection(root_dir: Path) -> dict[str, Any]:
    if not root_dir.is_dir():
        raise HoldoutPreflightError("v7_root_worktree_missing")
    observed: dict[str, str] = {}
    for relative_path, expected_hash in PROTECTED_ROOT_FILES.items():
        path = root_dir / relative_path
        if not path.is_file() or _sha256_file(path).upper() != expected_hash:
            raise HoldoutPreflightError("v7_root_protected_file_drift")
        observed[relative_path] = expected_hash

    backup_root = root_dir / "backups"
    actual_backup_files = {
        path.relative_to(root_dir).as_posix()
        for path in backup_root.rglob("*")
        if path.is_file()
    }
    if actual_backup_files != set(PROTECTED_BACKUP_FILES):
        raise HoldoutPreflightError("v7_root_backup_inventory_drift")
    for relative_path, expected_hash in PROTECTED_BACKUP_FILES.items():
        if _sha256_file(root_dir / relative_path).upper() != expected_hash:
            raise HoldoutPreflightError("v7_root_backup_hash_drift")

    result = _run_git(
        ["status", "--porcelain=v1", "-z"],
        cwd=root_dir,
        check=True,
        text=False,
    )
    entries = _porcelain_entries(result.stdout)
    if frozenset(entries) != EXPECTED_ROOT_STATUS:
        raise HoldoutPreflightError("v7_root_worktree_status_drift")
    return {
        "files": observed,
        "backups": dict(PROTECTED_BACKUP_FILES),
        "status": tuple(sorted(entries)),
        "receipt": {
            "learning_center_vue_sha256": PROTECTED_ROOT_FILES[
                "frontend/src/views/user/LearningCenter.vue"
            ],
            "subsequent_development_plan_sha256": PROTECTED_ROOT_FILES[
                "后续开发计划.md"
            ],
            "subsequent_development_implementation_plan_sha256": PROTECTED_ROOT_FILES[
                "后续开发实施方案.md"
            ],
            "backups_untouched": True,
        },
    }


def _porcelain_entries(value: str | bytes) -> list[str]:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    if not raw:
        return []
    try:
        return [item.decode("utf-8") for item in raw.split(b"\0") if item]
    except UnicodeDecodeError as exc:
        raise HoldoutPreflightError("v7_git_status_encoding_invalid") from exc


def _generic_runner_command(preflight: Mapping[str, Any]) -> list[str]:
    return [
        sys.executable,
        str(GENERIC_RUNNER_PATH),
        "--dataset",
        str(preflight["dataset"]),
        "--freeze",
        str(preflight["freeze"]),
        "--state",
        str(preflight["state"]),
        "--kind",
        "candidate",
        "--split",
        "holdout",
        "--baseline-report",
        str(preflight["baseline"]),
        "--output",
        str(preflight["output"]),
    ]


def _offline_runner_environment() -> dict[str, str]:
    """Force the only executable path to stay local/offline.

    The candidate adapter independently blocks sockets.  These environment
    values make the intended no-provider/no-download boundary explicit even if
    a developer has unrelated values in a shell profile.
    """

    environment = os.environ.copy()
    environment.update(
        {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "LLM_PROVIDER": "none",
            "TUTOR_PROVIDER": "none",
            "VOICE_PROVIDER": "none",
            "EMBEDDING_DEVICE": "cpu",
        }
    )
    for proxy_name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        environment.pop(proxy_name, None)
    return environment


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HoldoutPreflightError(f"invalid_json:{path.name}") from exc
    if not isinstance(value, dict):
        raise HoldoutPreflightError(f"json_object_required:{path.name}")
    return value


def _sha256_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise HoldoutPreflightError(f"artifact_missing:{path.name}") from exc


def _canonical_file_sha256(value: Mapping[str, Any]) -> str:
    """Digest the repository's canonical pretty-printed JSON representation."""

    raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    return hashlib.sha256(raw).hexdigest()


def _run_git(
    arguments: Sequence[str],
    *,
    cwd: Path,
    check: bool,
    text: bool = True,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        ["git", "-c", "core.quotepath=false", *arguments],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
    )
    if check and completed.returncode != 0:
        raise HoldoutPreflightError("v7_git_command_failed")
    return completed


if __name__ == "__main__":
    raise SystemExit(main())
