from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.retrieval_evaluation_service import adapter_candidate_signature
from app.services.retrieval_evaluation_service import (
    build_development_calibration_receipt,
)
from app.services.retrieval_evaluation_service import build_keyword_baseline_bundle
from app.services.retrieval_evaluation_service import evaluate_split
from app.services.retrieval_evaluation_service import FROZEN_CANDIDATE_ADAPTER_SPEC
from app.services.retrieval_evaluation_service import load_adapter
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from app.services.retrieval_evaluation_service import load_keyword_baseline_bundle
from app.services.retrieval_evaluation_service import record_evaluation_state
from app.services.retrieval_evaluation_service import reserve_development
from app.services.retrieval_evaluation_service import reserve_holdout
from app.services.retrieval_evaluation_service import (
    write_development_calibration_receipt,
)
from app.services.retrieval_evaluation_service import write_json


DEFAULT_DATASET = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "data"
    / "retrieval_eval"
    / "retrieval-eval-v1.json"
)
DEFAULT_FREEZE = DEFAULT_DATASET.with_name("retrieval-eval-v1.freeze.json")
DEFAULT_STATE = DEFAULT_DATASET.with_name("retrieval-eval-v1.state.json")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the frozen Stage 6 retrieval evaluation without network access. "
            "Candidate holdout is single-use and requires a recorded development PASS."
        )
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--freeze", type=Path, default=DEFAULT_FREEZE)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument(
        "--knowledge-root",
        type=Path,
        default=None,
        help="Defaults to the repository RAG Demo knowledge root.",
    )
    parser.add_argument(
        "--kind",
        choices=("baseline", "candidate"),
        required=True,
    )
    parser.add_argument(
        "--split",
        choices=("development", "holdout"),
        help="Required for candidate; baseline always records both splits.",
    )
    parser.add_argument("--baseline-report", type=Path)
    parser.add_argument(
        "--development-calibration-receipt",
        type=Path,
        help=(
            "Write an append-only, privacy-safe diagnostic receipt for a "
            "candidate development run only. This never enables or mutates "
            "holdout evaluation."
        ),
    )
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    calibration_receipt_path = getattr(
        args,
        "development_calibration_receipt",
        None,
    )
    _validate_development_calibration_receipt_request(
        kind=args.kind,
        split=args.split,
        output_path=args.output,
        state_path=args.state,
        receipt_path=calibration_receipt_path,
    )
    knowledge_base = MarkdownKnowledgeBase(root_path=args.knowledge_root)
    dataset = load_evaluation_dataset(
        args.dataset,
        freeze_path=args.freeze,
        knowledge_base=knowledge_base,
    )
    _validate_versioned_paths(
        dataset_path=args.dataset,
        freeze_path=args.freeze,
        state_path=args.state,
        dataset_id=dataset.dataset_id,
    )

    if args.kind == "baseline":
        if args.split is not None:
            raise SystemExit("baseline does not accept --split; both splits are frozen")
        bundle = build_keyword_baseline_bundle(
            dataset,
            knowledge_base=knowledge_base,
        )
        write_json(args.output, bundle)
        print(json.dumps({"status": "BASELINE_RECORDED", "output": str(args.output)}))
        return 0

    required = {
        "--split": args.split,
        "--baseline-report": args.baseline_report,
    }
    missing = [name for name, value in required.items() if value in {None, ""}]
    if missing:
        raise SystemExit(f"candidate missing required arguments: {', '.join(missing)}")

    assert args.split is not None
    assert args.baseline_report is not None
    if args.output.exists():
        raise SystemExit(
            "candidate output already exists; evidence is append-only"
        )
    baseline_bundle = load_keyword_baseline_bundle(
        args.baseline_report,
        dataset=dataset,
        freeze_path=args.freeze,
    )
    baseline_sha256 = hashlib.sha256(
        args.baseline_report.read_bytes()
    ).hexdigest()
    baseline_split = baseline_bundle["splits"][args.split]
    calibration_diagnostics: list[dict[str, object]] | None = (
        [] if calibration_receipt_path is not None else None
    )
    adapter = load_adapter(FROZEN_CANDIDATE_ADAPTER_SPEC)
    try:
        candidate_signature = adapter_candidate_signature(adapter)
        index_build_seconds = getattr(adapter, "index_build_seconds", None)
        if index_build_seconds is None:
            raise SystemExit(
                "frozen candidate adapter must expose index_build_seconds"
            )
        if args.split == "development":
            state = reserve_development(
                args.state,
                dataset=dataset,
                candidate_signature=candidate_signature,
                baseline_sha256=baseline_sha256,
                baseline_split=baseline_split,
                index_build_seconds=float(index_build_seconds),
                freeze_path=args.freeze,
            )
            reservation_id = state["development_reservation"]
            attempt_number = state["active_development_attempt"]
        else:
            if not args.state.exists():
                raise SystemExit(
                    "holdout requires a frozen development state file"
                )
            expected_state_sha256 = hashlib.sha256(
                args.state.read_bytes()
            ).hexdigest()
            state = reserve_holdout(
                args.state,
                dataset=dataset,
                candidate_signature=candidate_signature,
                baseline_sha256=baseline_sha256,
                baseline_split=baseline_split,
                index_build_seconds=float(index_build_seconds),
                freeze_path=args.freeze,
                expected_state_sha256=expected_state_sha256,
            )
            reservation_id = state["holdout_reservation"]
            attempt_number = state["active_development_attempt"]
        evaluate_kwargs = {
            "split": args.split,
            "searcher": adapter,
            "evaluation_kind": "candidate",
            "baseline_split": baseline_split,
            "index_build_seconds": float(index_build_seconds),
        }
        if calibration_diagnostics is not None:
            evaluate_kwargs["calibration_diagnostics"] = (
                calibration_diagnostics
            )
        report = evaluate_split(dataset, **evaluate_kwargs)
        report["candidate_signature"] = candidate_signature
        report["state_contract_version"] = state["contract_version"]
        report["evaluation_definition_sha256"] = (
            dataset.evaluation_definition_sha256
        )
        report["development_attempt_number"] = attempt_number
        report["evaluation_reservation"] = reservation_id
        report["baseline_sha256"] = baseline_sha256
        write_json(args.output, report)
        if calibration_receipt_path is not None:
            assert calibration_diagnostics is not None
            receipt = build_development_calibration_receipt(
                dataset=dataset,
                report=report,
                candidate_signature=candidate_signature,
                source_report_raw_sha256=hashlib.sha256(
                    args.output.read_bytes()
                ).hexdigest(),
                diagnostics=calibration_diagnostics,
            )
            write_development_calibration_receipt(
                calibration_receipt_path,
                receipt,
            )
        record_evaluation_state(
            args.state,
            dataset=dataset,
            candidate_signature=candidate_signature,
            report=report,
            reservation_id=reservation_id,
            baseline_split=baseline_split,
            baseline_sha256=baseline_sha256,
            index_build_seconds=float(index_build_seconds),
            report_path=args.output.resolve(),
        )
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()
    print(
        json.dumps(
            {
                "status": report["status"],
                "split": args.split,
                "output": str(args.output),
            }
        )
    )
    return 0 if report["status"] == "PASS" else 2


def _validate_versioned_paths(
    *,
    dataset_path: Path,
    freeze_path: Path,
    state_path: Path,
    dataset_id: str,
) -> None:
    expected_names = {
        dataset_path.resolve(): f"{dataset_id}.json",
        freeze_path.resolve(): f"{dataset_id}.freeze.json",
        state_path.resolve(): f"{dataset_id}.state.json",
    }
    if len(expected_names) != 3:
        raise SystemExit("dataset, freeze, and state paths must be distinct")
    for resolved, expected_name in expected_names.items():
        if resolved.name != expected_name:
            raise SystemExit(
                "dataset, freeze, and state filenames must share "
                f"the frozen dataset id {dataset_id}"
            )
    parents = {resolved.parent for resolved in expected_names}
    if len(parents) != 1:
        raise SystemExit(
            "dataset, freeze, and state must share one version directory"
        )


def _validate_development_calibration_receipt_request(
    *,
    kind: str,
    split: str | None,
    output_path: Path,
    state_path: Path,
    receipt_path: Path | None,
) -> None:
    if receipt_path is None:
        return
    if kind != "candidate" or split != "development":
        raise SystemExit(
            "development calibration receipt requires candidate --split development"
        )
    resolved_receipt = receipt_path.resolve()
    if resolved_receipt in {output_path.resolve(), state_path.resolve()}:
        raise SystemExit(
            "development calibration receipt path must be distinct from output and state"
        )
    if receipt_path.exists():
        raise SystemExit(
            "development calibration receipt already exists; evidence is append-only"
        )


if __name__ == "__main__":
    raise SystemExit(main())
