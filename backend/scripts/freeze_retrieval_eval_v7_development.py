from __future__ import annotations

"""Freeze the first passing v7 development candidate without touching holdout.

The v7 data/protocol freeze is append-only.  This utility binds the already
recorded development PASS to the exact candidate implementation, local model,
SBOM and deterministically rebuilt temporary index before a holdout can be
reserved.  It never reads a holdout case or executes a candidate query.
"""

import argparse
import copy
import hashlib
import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from app.models.knowledge import IndexVersion
from app.models.knowledge import KnowledgeIndexPointer
from app.services.canonical_hash_service import canonical_sha256
from app.services.knowledge_retrieval_service import HYBRID_RETRIEVAL_CONFIG
from app.services.retrieval_evaluation_adapter import (
    _CANDIDATE_IMPLEMENTATION_FILES,
)
from app.services.retrieval_evaluation_adapter import (
    create_local_hybrid_evaluation_adapter,
)
from app.services.knowledge_retrieval_service import file_sha256

try:
    from scripts import generate_retrieval_eval_v7 as v7
except ModuleNotFoundError:  # Direct ``python scripts/...`` invocation.
    import generate_retrieval_eval_v7 as v7


REPOSITORY_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
DATASET_PATH = DATA_DIR / "retrieval-eval-v7.json"
FREEZE_PATH = DATA_DIR / "retrieval-eval-v7.freeze.json"
STATE_PATH = DATA_DIR / "retrieval-eval-v7.state.json"
REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-development-attempt-02.json"
)
CALIBRATION_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v7-development-attempt-02-calibration.json"
)
SBOM_PATH = DATA_DIR / "retrieval-sbom-v1.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Freeze the passing retrieval-eval-v7 development candidate; "
            "this command never reserves or runs holdout."
        )
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true")
    action.add_argument("--check", action="store_true")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--freeze", type=Path, default=FREEZE_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--calibration", type=Path, default=CALIBRATION_PATH)
    parser.add_argument("--sbom", type=Path, default=SBOM_PATH)
    parser.add_argument(
        "--candidate-commit",
        required=True,
        help="The immutable candidate implementation commit to freeze.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    paths = _resolve_paths(args)
    candidate_commit = _resolve_candidate_commit(args.candidate_commit)
    artifacts = _load_and_validate_development_artifacts(paths)

    if args.check:
        _validate_frozen_candidate(
            paths=paths,
            artifacts=artifacts,
            candidate_commit=candidate_commit,
        )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_id": artifacts["report"]["dataset_id"],
                    "candidate_signature": artifacts["candidate_signature"],
                    "candidate_commit": candidate_commit,
                    "holdout_status": "NOT_RUN",
                },
                sort_keys=True,
            )
        )
        return 0

    _validate_initial_freeze(paths["freeze"])
    _assert_candidate_implementation_clean(candidate_commit)
    identity = _collect_candidate_identity(
        candidate_signature=artifacts["candidate_signature"],
        sbom_path=paths["sbom"],
        candidate_commit=candidate_commit,
        evaluation_definition_sha256=str(
            artifacts["report"]["evaluation_definition_sha256"]
        ),
    )
    _write_development_freeze(
        freeze_path=paths["freeze"],
        paths=paths,
        artifacts=artifacts,
        identity=identity,
    )
    _validate_frozen_candidate(
        paths=paths,
        artifacts=artifacts,
        candidate_commit=candidate_commit,
    )
    print(
        json.dumps(
            {
                "status": "DEVELOPMENT_FROZEN",
                "dataset_id": artifacts["report"]["dataset_id"],
                "candidate_signature": artifacts["candidate_signature"],
                "candidate_commit": candidate_commit,
                "holdout_status": "NOT_RUN",
            },
            sort_keys=True,
        )
    )
    return 0


def _resolve_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths = {
        "dataset": Path(args.dataset).resolve(),
        "freeze": Path(args.freeze).resolve(),
        "state": Path(args.state).resolve(),
        "report": Path(args.report).resolve(),
        "calibration": Path(args.calibration).resolve(),
        "sbom": Path(args.sbom).resolve(),
    }
    expected_names = {
        "dataset": "retrieval-eval-v7.json",
        "freeze": "retrieval-eval-v7.freeze.json",
        "state": "retrieval-eval-v7.state.json",
    }
    for key, expected_name in expected_names.items():
        if paths[key].name != expected_name:
            raise SystemExit(f"v7 {key} filename must be {expected_name}")
    if len({paths[key].parent for key in expected_names}) != 1:
        raise SystemExit("v7 dataset, freeze and state must share one directory")
    for key in ("dataset", "freeze", "state", "report", "calibration", "sbom"):
        if not paths[key].is_file():
            raise SystemExit(f"required v7 artifact is missing: {paths[key]}")
    return paths


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"invalid JSON artifact: {path}") from exc
    if not isinstance(value, dict):
        raise SystemExit(f"JSON artifact must be an object: {path}")
    return value


def _raw_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative_data_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(DATA_DIR.resolve()).as_posix()
    except ValueError as exc:
        raise SystemExit(f"v7 evidence must remain below {DATA_DIR}: {path}") from exc


def _load_and_validate_development_artifacts(
    paths: Mapping[str, Path],
) -> dict[str, Any]:
    dataset = _read_json(paths["dataset"])
    state = _read_json(paths["state"])
    report = _read_json(paths["report"])
    calibration = _read_json(paths["calibration"])
    report_raw_sha256 = _raw_sha256(paths["report"])
    report_canonical_sha256 = canonical_sha256(report)
    calibration_raw_sha256 = _raw_sha256(paths["calibration"])
    calibration_canonical_sha256 = canonical_sha256(calibration)
    state_raw_sha256 = _raw_sha256(paths["state"])
    state_canonical_sha256 = canonical_sha256(state)
    candidate_signature = str(report.get("candidate_signature") or "")

    if (
        dataset.get("dataset_id") != "retrieval-eval-v7"
        or dataset.get("dataset_version") != "7"
        or report.get("dataset_id") != dataset["dataset_id"]
        or report.get("dataset_sha256") != _raw_sha256(paths["dataset"])
        or report.get("dataset_version") != dataset["dataset_version"]
        or report.get("split") != "development"
        or report.get("evaluation_kind") != "candidate"
        or report.get("status") != "PASS"
        or report.get("development_attempt_number") != 2
        or not candidate_signature.startswith("sha256:")
    ):
        raise SystemExit("v7 development report identity/status is invalid")
    gates = report.get("gates")
    if not isinstance(gates, list) or len(gates) != 22 or any(
        not isinstance(gate, Mapping) or gate.get("passed") is not True
        for gate in gates
    ):
        raise SystemExit("v7 development report does not pass all 22 gates")
    metrics = report.get("metrics")
    if not isinstance(metrics, Mapping) or (
        metrics.get("case_count"),
        metrics.get("answerable_count"),
        metrics.get("answerable_not_insufficient_count"),
        metrics.get("no_answer_count"),
        metrics.get("no_answer_strict_abstention_count"),
        metrics.get("runtime_network_dispatch_count"),
        metrics.get("external_call_count"),
        metrics.get("external_cost_usd"),
    ) != (180, 144, 144, 36, 36, 0, 0, 0.0):
        raise SystemExit("v7 development metrics do not satisfy the frozen policy")
    if float(metrics.get("latency_p95_ms") or 0.0) > 500.0 or float(
        metrics.get("index_build_seconds") or 0.0
    ) > 60.0:
        raise SystemExit("v7 development latency/build metric exceeds frozen limit")

    attempts = state.get("development_attempts")
    if (
        state.get("contract_version") != "knowledge.retrieval-eval-state.v2"
        or state.get("dataset_id") != "retrieval-eval-v7"
        or state.get("dataset_sha256") != _raw_sha256(paths["dataset"])
        or state.get("development_status") != "PASS"
        or state.get("active_development_attempt") != 2
        or state.get("candidate_signature") != candidate_signature
        or state.get("development_report_sha256") != report_canonical_sha256
        or not isinstance(attempts, list)
        or [attempt.get("status") for attempt in attempts] != ["FAIL", "PASS"]
        or [attempt.get("attempt_number") for attempt in attempts] != [1, 2]
        or attempts[-1].get("candidate_signature") != candidate_signature
        or attempts[-1].get("report_raw_sha256") != report_raw_sha256
        or attempts[-1].get("report_canonical_json_sha256")
        != report_canonical_sha256
        or attempts[-1].get("report_path") != _relative_data_path(paths["report"])
    ):
        raise SystemExit("v7 state does not preserve the PASS attempt faithfully")

    source_report = calibration.get("source_report")
    outcome = calibration.get("development_outcome_summary")
    scope = calibration.get("scope")
    if (
        calibration.get("contract_version")
        != "knowledge.retrieval-eval-development-calibration.v1"
        or calibration.get("candidate_signature") != candidate_signature
        or not isinstance(source_report, Mapping)
        or source_report.get("raw_sha256") != report_raw_sha256
        or source_report.get("canonical_json_sha256") != report_canonical_sha256
        or not isinstance(outcome, Mapping)
        or outcome.get("case_count") != 180
        or outcome.get("answerable_not_false_insufficient_count") != 144
        or outcome.get("no_answer_strict_abstention_count") != 36
        or not isinstance(scope, Mapping)
        or scope.get("split") != "development"
        or scope.get("holdout_state_mutated") is not False
        or scope.get("holdout_truth_accessed") is not False
    ):
        raise SystemExit("v7 development calibration receipt is invalid")
    return {
        "dataset": dataset,
        "state": state,
        "report": report,
        "calibration": calibration,
        "candidate_signature": candidate_signature,
        "report_raw_sha256": report_raw_sha256,
        "report_canonical_sha256": report_canonical_sha256,
        "calibration_raw_sha256": calibration_raw_sha256,
        "calibration_canonical_sha256": calibration_canonical_sha256,
        "state_raw_sha256": state_raw_sha256,
        "state_canonical_sha256": state_canonical_sha256,
    }


def _validate_initial_freeze(freeze_path: Path) -> None:
    _dataset, initial_freeze = v7.build_artifacts()
    current = _read_json(freeze_path)
    if freeze_path.read_bytes() != v7._json_bytes(initial_freeze):
        raise SystemExit("v7 development freeze is not at its initial append-only state")
    if current.get("development_result", {}).get("status") != "NOT_RUN":
        raise SystemExit("v7 development result was already frozen")


def _resolve_candidate_commit(value: str) -> str:
    completed = subprocess.run(
        ["git", "rev-parse", f"{value}^{{commit}}"],
        cwd=REPOSITORY_DIR,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        raise SystemExit("candidate commit cannot be resolved")
    resolved = completed.stdout.strip()
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", resolved, "HEAD"],
        cwd=REPOSITORY_DIR,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if ancestor.returncode != 0:
        raise SystemExit("candidate commit is not an ancestor of current HEAD")
    return resolved


def _assert_candidate_implementation_clean(candidate_commit: str) -> None:
    completed = subprocess.run(
        [
            "git",
            "diff",
            "--quiet",
            candidate_commit,
            "--",
            *_CANDIDATE_IMPLEMENTATION_FILES,
        ],
        cwd=REPOSITORY_DIR,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        raise SystemExit("candidate implementation differs from frozen commit")


def _collect_candidate_identity(
    *,
    candidate_signature: str,
    sbom_path: Path,
    candidate_commit: str,
    evaluation_definition_sha256: str,
) -> dict[str, Any]:
    _assert_candidate_implementation_clean(candidate_commit)
    adapter = create_local_hybrid_evaluation_adapter()
    try:
        indexes = adapter._db.execute(
            select(IndexVersion).order_by(IndexVersion.id.desc())
        ).scalars().all()
        pointers = adapter._db.execute(select(KnowledgeIndexPointer)).scalars().all()
        if len(indexes) != 1 or len(pointers) != 1:
            raise SystemExit("ephemeral candidate build did not create one scoped index")
        index = indexes[0]
        pointer = pointers[0]
        if pointer.active_index_version_id != index.id or index.status != "validated":
            raise SystemExit("ephemeral candidate index was not CAS activated")
        if adapter.candidate_signature != candidate_signature:
            raise SystemExit("ephemeral candidate signature differs from development report")
        provider = dict(adapter._provider.signature)
        if (
            provider.get("device") != "cpu"
            or provider.get("dtype") != "float32"
            or provider.get("local_files_only") is not True
            or provider.get("trust_remote_code") is not False
            or provider.get("dimensions") != 512
            or provider.get("normalization") != "l2"
        ):
            raise SystemExit("local embedding provider violates the frozen acceptance mode")
        sbom = _read_json(sbom_path)
        sbom_dependencies = {
            str(component.get("name")): str(component.get("version"))
            for component in sbom.get("components", [])
            if isinstance(component, Mapping) and component.get("type") == "library"
        }
        if sbom_dependencies != provider.get("dependencies"):
            raise SystemExit("SBOM dependencies differ from the local provider signature")
        implementation_hashes = {
            relative_path: file_sha256(BACKEND_DIR / relative_path)
            for relative_path in _CANDIDATE_IMPLEMENTATION_FILES
        }
        return {
            "candidate_implementation_commit": candidate_commit,
            "candidate_signature": candidate_signature,
            "candidate_implementation_files_sha256": implementation_hashes,
            "retrieval_config_canonical_sha256": canonical_sha256(
                HYBRID_RETRIEVAL_CONFIG
            ),
            "embedding_model": provider["model"],
            "embedding_revision": provider["revision"],
            "embedding_weights_sha256": provider["weights_sha256"],
            "embedding_weights_bytes": provider["weights_bytes"],
            "embedding_snapshot_manifest_sha256": provider[
                "snapshot_manifest_sha256"
            ],
            "document_serialization_version": provider[
                "document_serialization_version"
            ],
            "query_serialization_version": provider[
                "query_serialization_version"
            ],
            "query_code_token_emphasis": provider["query_code_token_emphasis"],
            "vector_score_space": provider["vector_score_space"],
            "vector_representation_sha256": provider[
                "vector_representation_sha256"
            ],
            "dependency_sbom_path": _relative_data_path(sbom_path),
            "dependency_sbom_sha256": _raw_sha256(sbom_path),
            "active_index_signature_sha256": index.signature_sha256,
            "active_index_status": index.status,
            "activation_pointer_revision": pointer.revision,
            "evaluation_definition_sha256": evaluation_definition_sha256,
            "ephemeral_rebuild": {
                "network_dispatch": "socket-forbidden-by-adapter",
                "query_execution": 0,
                "index_build_seconds": adapter.index_build_seconds,
            },
        }
    finally:
        adapter.close()


def _attempt_entry(
    *,
    attempt: Mapping[str, Any],
    report_path: Path,
    report: Mapping[str, Any],
    report_raw_sha256: str,
    report_canonical_sha256: str,
    calibration_path: Path | None = None,
    calibration_raw_sha256: str | None = None,
    calibration_canonical_sha256: str | None = None,
) -> dict[str, Any]:
    entry = {
        "attempt_number": attempt["attempt_number"],
        "status": attempt["status"],
        "candidate_signature": attempt["candidate_signature"],
        "report_path": _relative_data_path(report_path),
        "report_sha256": report_canonical_sha256,
        "report_raw_sha256": report_raw_sha256,
        "report_canonical_json_sha256": report_canonical_sha256,
        "failed_gates": [
            gate["name"]
            for gate in report["gates"]
            if isinstance(gate, Mapping) and gate.get("passed") is not True
        ],
    }
    if calibration_path is not None:
        entry.update(
            {
                "calibration_receipt_path": _relative_data_path(calibration_path),
                "calibration_receipt_sha256": calibration_raw_sha256,
                "calibration_receipt_canonical_json_sha256": (
                    calibration_canonical_sha256
                ),
            }
        )
    return entry


def _write_development_freeze(
    *,
    freeze_path: Path,
    paths: Mapping[str, Path],
    artifacts: Mapping[str, Any],
    identity: Mapping[str, Any],
) -> None:
    freeze = _read_json(freeze_path)
    state = artifacts["state"]
    report = artifacts["report"]
    calibration = artifacts["calibration"]
    attempts = state["development_attempts"]
    first_report_path = DATA_DIR / str(attempts[0]["report_path"])
    first_report = _read_json(first_report_path)
    first_report_raw_sha256 = _raw_sha256(first_report_path)
    first_report_canonical_sha256 = canonical_sha256(first_report)
    if (
        attempts[0].get("report_raw_sha256") != first_report_raw_sha256
        or attempts[0].get("report_canonical_json_sha256")
        != first_report_canonical_sha256
    ):
        raise SystemExit("v7 failed development attempt evidence is inconsistent")
    metrics = report["metrics"]
    frozen = copy.deepcopy(freeze)
    frozen[v7.V7_INITIAL_FREEZE_ANCHOR_FIELD] = v7.V7_INITIAL_DATA_FREEZE_SHA256
    frozen["development_attempts"] = [
        _attempt_entry(
            attempt=attempts[0],
            report_path=first_report_path,
            report=first_report,
            report_raw_sha256=first_report_raw_sha256,
            report_canonical_sha256=first_report_canonical_sha256,
        ),
        _attempt_entry(
            attempt=attempts[1],
            report_path=paths["report"],
            report=report,
            report_raw_sha256=artifacts["report_raw_sha256"],
            report_canonical_sha256=artifacts["report_canonical_sha256"],
            calibration_path=paths["calibration"],
            calibration_raw_sha256=artifacts["calibration_raw_sha256"],
            calibration_canonical_sha256=artifacts[
                "calibration_canonical_sha256"
            ],
        ),
    ]
    frozen["development_result"] = {
        "status": "PASS",
        "holdout_status": "NOT_RUN",
        "candidate_signature_at_execution": artifacts["candidate_signature"],
        "evaluation_definition_sha256": report["evaluation_definition_sha256"],
        "development_attempt_number": 2,
        "report_path": _relative_data_path(paths["report"]),
        "report_sha256": artifacts["report_raw_sha256"],
        "report_raw_sha256": artifacts["report_raw_sha256"],
        "report_canonical_json_sha256": artifacts["report_canonical_sha256"],
        "calibration_receipt_path": _relative_data_path(paths["calibration"]),
        "calibration_receipt_sha256": artifacts["calibration_raw_sha256"],
        "calibration_receipt_canonical_json_sha256": artifacts[
            "calibration_canonical_sha256"
        ],
        "state_path": _relative_data_path(paths["state"]),
        "state_sha256": artifacts["state_raw_sha256"],
        "state_canonical_json_sha256": artifacts["state_canonical_sha256"],
        "failed_gates": [],
        "no_answer_strict_abstention": "36/36",
        "answerable_not_false_insufficient": "144/144",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "index_build_seconds": metrics["index_build_seconds"],
        "cpu_latency_p95_ms": metrics["latency_p95_ms"],
        "programmatic_gate_count": 22,
        "programmatic_passed_gate_count": 22,
        "candidate_freeze": dict(identity),
        "calibration_scope": {
            "development_only": True,
            "holdout_truth_accessed": False,
            "candidate_parameter_mutated": False,
        },
    }
    frozen["version_disposition"] = {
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
    _write_json_atomically(freeze_path, frozen)


def _validate_frozen_candidate(
    *,
    paths: Mapping[str, Path],
    artifacts: Mapping[str, Any],
    candidate_commit: str,
) -> None:
    _assert_candidate_implementation_clean(candidate_commit)
    _dataset, initial_freeze = v7.build_artifacts()
    freeze = _read_json(paths["freeze"])
    v7._validate_append_only_freeze(
        initial_freeze=initial_freeze,
        current_freeze=freeze,
        current_freeze_bytes=paths["freeze"].read_bytes(),
    )
    result = freeze.get("development_result")
    attempts = freeze.get("development_attempts")
    disposition = freeze.get("version_disposition")
    if (
        freeze.get(v7.V7_INITIAL_FREEZE_ANCHOR_FIELD)
        != v7.V7_INITIAL_DATA_FREEZE_SHA256
        or not isinstance(result, Mapping)
        or result.get("status") != "PASS"
        or result.get("candidate_signature_at_execution")
        != artifacts["candidate_signature"]
        or result.get("report_raw_sha256") != artifacts["report_raw_sha256"]
        or result.get("report_sha256") != artifacts["report_raw_sha256"]
        or result.get("report_canonical_json_sha256")
        != artifacts["report_canonical_sha256"]
        or result.get("state_sha256") != artifacts["state_raw_sha256"]
        or result.get("state_canonical_json_sha256")
        != artifacts["state_canonical_sha256"]
        or result.get("calibration_receipt_sha256")
        != artifacts["calibration_raw_sha256"]
        or result.get("calibration_receipt_canonical_json_sha256")
        != artifacts["calibration_canonical_sha256"]
        or not isinstance(attempts, list)
        or [attempt.get("status") for attempt in attempts] != ["FAIL", "PASS"]
        or not isinstance(disposition, Mapping)
        or disposition.get("status") != "DEVELOPMENT_PASS_FROZEN"
        or disposition.get("candidate") != "FROZEN"
        or disposition.get("holdout", {}).get("status") != "NOT_RUN"
        or disposition.get("holdout", {}).get("consumed") is not False
    ):
        raise SystemExit("v7 frozen development evidence is inconsistent")
    candidate = result.get("candidate_freeze")
    if not isinstance(candidate, Mapping):
        raise SystemExit("v7 frozen candidate identity is missing")
    if (
        candidate.get("candidate_implementation_commit") != candidate_commit
        or candidate.get("candidate_signature") != artifacts["candidate_signature"]
        or candidate.get("retrieval_config_canonical_sha256")
        != canonical_sha256(HYBRID_RETRIEVAL_CONFIG)
        or candidate.get("dependency_sbom_sha256") != _raw_sha256(paths["sbom"])
        or candidate.get("evaluation_definition_sha256")
        != artifacts["report"]["evaluation_definition_sha256"]
        or candidate.get("active_index_status") != "validated"
    ):
        raise SystemExit("v7 frozen candidate identity has drifted")
    implementation_hashes = candidate.get("candidate_implementation_files_sha256")
    expected_hashes = {
        relative_path: file_sha256(BACKEND_DIR / relative_path)
        for relative_path in _CANDIDATE_IMPLEMENTATION_FILES
    }
    if implementation_hashes != expected_hashes:
        raise SystemExit("v7 frozen candidate implementation hash drift")


def _write_json_atomically(path: Path, value: Mapping[str, Any]) -> None:
    raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary_path.write_bytes(raw)
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
