"""Stage 13 offline evaluation runner with fail-closed evidence handling.

``--harness-smoke`` checks only local plumbing.  It never writes observations
or quality metrics.  Precomputed observations are accepted solely for isolated
test fixtures, signed with a test-only HMAC and bound to this checkout.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from evals.config import (
    DATA_SCOPES,
    DIMENSIONS,
    EXECUTION_MODES,
    FROZEN_BASELINE,
    FROZEN_CONTRACT_VERSION,
    FROZEN_DATE,
    FROZEN_METRICS,
    OUTCOME_BUCKETS,
    PARTICIPANT_AUTHENTICITY,
    PROVIDER_ROLES,
    SPLITS,
)
from evals.datasets import (
    EvaluationDataError,
    assert_split_available,
    assert_state_dataset_binding,
    case_to_dict,
    check_dataset_freeze,
    complete_split,
    default_dataset_paths,
    fail_split,
    load_evaluation_set,
    load_freeze,
    reserve_split,
)
from evals.metrics import Observation, compute_metrics, count_outcomes
from evals.report import (
    attach_test_evidence_attestation,
    build_report,
    write_json_report,
    write_markdown_report,
)


OBSERVATION_CONTRACT = "eduagent.observation.v2"
TEST_OBSERVATION_ENV = "EDUAGENT_EVAL_TEST_MODE"
TEST_OBSERVATION_SIGNING_KEY_ENV = "EDUAGENT_EVAL_TEST_SIGNING_KEY"
TEST_OBSERVATION_PRODUCERS = frozenset({("eduagent.eval.test-harness", "v1")})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class LoadedObservations:
    observations: tuple[Observation, ...]
    trace_id: str
    receipt_sha256: str
    failure_details: Mapping[str, dict[str, str]]


def _observation_from_dict(raw: Mapping[str, Any]) -> Observation:
    outcome = str(raw.get("outcome", "passed"))
    if outcome == "failed" and raw.get("timeout"):
        outcome = "timeout"
    if raw.get("aborted"):
        outcome = "aborted"
    if raw.get("fallback_used") and outcome == "passed":
        outcome = "fallback"
    return Observation(
        case_id=str(raw["case_id"]),
        returned_selectors=tuple(str(value) for value in raw.get("returned_selectors", [])),
        returned_chunk_ids=tuple(str(value) for value in raw.get("returned_chunk_ids", [])),
        knowledge_insufficient=bool(raw.get("knowledge_insufficient", False)),
        fallback_used=bool(raw.get("fallback_used", False)),
        latency_ms=(
            float(raw["latency_ms"])
            if raw.get("latency_ms") is not None
            else None
        ),
        answer=str(raw.get("answer", "")),
        schema_valid=raw.get("schema_valid"),
        difficulty=raw.get("difficulty"),
        external_call_count=int(raw.get("external_call_count", 0)),
        external_cost_usd=float(raw.get("external_cost_usd", 0.0)),
        outcome=outcome,
    )


def canonical_json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def frozen_config_sha256() -> str:
    return canonical_json_sha256(
        {
            "contract_version": FROZEN_CONTRACT_VERSION,
            "frozen_date": FROZEN_DATE,
            "baseline": FROZEN_BASELINE,
            "dimensions": sorted(DIMENSIONS),
            "outcome_buckets": list(OUTCOME_BUCKETS),
            "metrics": [asdict(metric) for metric in FROZEN_METRICS],
        }
    )


def _split_input_sha256(split_cases: tuple[Any, ...]) -> str:
    return canonical_json_sha256([case_to_dict(case) for case in split_cases])


def observation_signature(payload: Mapping[str, Any], signing_key: str) -> str:
    """HMAC for test-only precomputed fixtures; it is not a formal signature."""
    unsigned = {key: value for key, value in payload.items() if key != "signature"}
    canonical = json.dumps(
        unsigned,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(signing_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _require_sha256(value: Any, field: str) -> str:
    normalized = str(value or "").lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise ValueError(f"observations missing or invalid {field}")
    return normalized


def _validate_captured_at(value: Any) -> str:
    captured_at = str(value or "").strip()
    if not captured_at:
        raise ValueError("observations missing provenance field 'captured_at'")
    try:
        datetime.datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("observations captured_at must be ISO-8601") from exc
    return captured_at


def load_observations(
    path: str | Path,
    *,
    expected_provenance: Mapping[str, str],
) -> LoadedObservations:
    """Load a signed v2 fixture receipt, never a production eval result."""
    if os.getenv(TEST_OBSERVATION_ENV) != "1":
        raise ValueError(
            "precomputed observations are accepted only in the test environment"
        )
    signing_key = os.getenv(TEST_OBSERVATION_SIGNING_KEY_ENV)
    if not signing_key:
        raise ValueError("test observation signing key is required")

    with open(path, encoding="utf-8") as file_handle:
        raw = json.load(file_handle)
    if not isinstance(raw, dict):
        raise ValueError("observations file must be an object with provenance")
    if raw.get("contract_version") != OBSERVATION_CONTRACT:
        raise ValueError(
            f"observations contract_version={raw.get('contract_version')!r} "
            f"(need {OBSERVATION_CONTRACT})"
        )
    producer = raw.get("producer")
    if not isinstance(producer, dict):
        raise ValueError("observations missing producer name/version")
    producer_pair = (str(producer.get("name") or ""), str(producer.get("version") or ""))
    if producer_pair not in TEST_OBSERVATION_PRODUCERS:
        raise ValueError(f"observations producer is not allowlisted: {producer_pair!r}")

    for field, expected in expected_provenance.items():
        actual = str(raw.get(field) or "")
        if actual != expected:
            raise ValueError(
                f"observations {field} does not match this run "
                f"(expected {expected!r}, got {actual!r})"
            )
    _validate_captured_at(raw.get("captured_at"))
    trace_id = str(raw.get("trace_id") or "").strip()
    if not trace_id:
        raise ValueError("observations missing trace_id")
    if raw.get("signature_algorithm") != "hmac-sha256-test-only":
        raise ValueError("observations require hmac-sha256-test-only signature_algorithm")
    signature = _require_sha256(raw.get("signature"), "signature")
    if not hmac.compare_digest(signature, observation_signature(raw, signing_key)):
        raise ValueError("observations signature verification failed")

    items = raw.get("observations")
    if not isinstance(items, list) or not items:
        raise ValueError("observations must be a non-empty list")
    if _require_sha256(raw.get("output_sha256"), "output_sha256") != canonical_json_sha256(items):
        raise ValueError("observations output_sha256 mismatch")

    observations: list[Observation] = []
    details: dict[str, dict[str, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each observation must be an object")
        try:
            observation = _observation_from_dict(item)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid observation: {exc}") from exc
        if observation.case_id in details:
            raise ValueError(f"duplicate observation case_id: {observation.case_id}")
        observations.append(observation)
        details[observation.case_id] = {
            "case_id": observation.case_id,
            "outcome": observation.outcome,
            "reason": str(item.get("reason") or f"outcome={observation.outcome}"),
            "trace_id": str(item.get("trace_id") or trace_id),
        }
    return LoadedObservations(
        observations=tuple(observations),
        trace_id=trace_id,
        receipt_sha256=canonical_json_sha256(raw),
        failure_details=details,
    )


def _load_kb_text() -> str:
    return (
        BASE_DIR
        / "app"
        / "data"
        / "knowledge_base"
        / "rag_knowledge_base_demo.md"
    ).read_text(encoding="utf-8")


def _run_harness_smoke(dataset: Any, split: str) -> str:
    if not _load_kb_text().strip():
        raise EvaluationDataError("harness smoke requires a non-empty local knowledge base")
    cases = dataset.split_cases(split)
    if not cases:
        raise EvaluationDataError(f"split {split!r} has no cases")
    if not dataset.canonical_selectors:
        raise EvaluationDataError("harness smoke requires canonical selectors")
    return (
        f"harness-smoke ok: dataset={dataset.dataset_id} split={split} "
        f"cases={len(cases)} selectors={len(dataset.canonical_selectors)}"
    )


def _current_candidate_sha() -> str:
    result = subprocess.run(
        ["git", "-C", str(BASE_DIR), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    candidate_sha = result.stdout.strip().lower()
    if result.returncode != 0 or not _GIT_SHA_RE.fullmatch(candidate_sha):
        raise EvaluationDataError("unable to resolve the current Git candidate SHA")
    return candidate_sha


def _validate_observation_coverage(
    cases: tuple[Any, ...], observations: tuple[Observation, ...]
) -> None:
    case_ids = {case.case_id for case in cases}
    observation_ids = {observation.case_id for observation in observations}
    missing = case_ids - observation_ids
    if missing:
        raise EvaluationDataError(
            f"observations missing {len(missing)} cases: {sorted(missing)[:5]}..."
        )
    extra = observation_ids - case_ids
    if extra:
        raise EvaluationDataError(
            f"observations contain {len(extra)} cases outside split: {sorted(extra)[:5]}..."
        )
    if len(observations) != len(cases):
        raise EvaluationDataError(
            "observation denominator does not equal frozen split case count"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stage 13 offline evaluation runner")
    parser.add_argument("--dataset", type=Path, default=None)
    parser.add_argument("--freeze", type=Path, default=None)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--split", choices=sorted(SPLITS), default="development")
    parser.add_argument("--dimension", choices=sorted(DIMENSIONS), required=True)
    parser.add_argument(
        "--execution-mode", choices=sorted(EXECUTION_MODES), default="offline_rule"
    )
    parser.add_argument("--provider-role", choices=sorted(PROVIDER_ROLES), default="none")
    parser.add_argument(
        "--participant-authenticity",
        choices=sorted(PARTICIPANT_AUTHENTICITY),
        default="fixed_sample",
    )
    parser.add_argument("--data-scope", choices=sorted(DATA_SCOPES), default="test")
    parser.add_argument("--observations", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report-md", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--harness-smoke",
        dest="harness_smoke",
        action="store_true",
        help="validate local plumbing only; never emits quality evidence",
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="retired; formal quality self-checks are not permitted",
    )
    parser.add_argument("--run-id", type=str, default=None)
    parser.add_argument("--candidate-sha", type=str, default=None)
    parser.add_argument("--force-reproduction", action="store_true")
    parser.add_argument("--reproduction-lineage", type=str, default=None)
    return parser.parse_args()


def _load_checked_dataset(dataset_path: Path, freeze_path: Path, state_path: Path):
    dataset = load_evaluation_set(dataset_path)
    freeze = load_freeze(freeze_path)
    check_dataset_freeze(dataset, freeze)
    assert_state_dataset_binding(
        state_path,
        dataset_id=dataset.dataset_id,
        dataset_version=dataset.dataset_version,
    )
    return dataset, freeze


def main() -> int:
    args = parse_args()
    if args.self_check:
        print(
            "error: --self-check is retired; use --harness-smoke only for local plumbing",
            file=sys.stderr,
        )
        return 2
    default_dataset_path, default_freeze_path, default_state_path = default_dataset_paths()
    dataset_path = args.dataset or default_dataset_path
    freeze_path = args.freeze or default_freeze_path

    # Do this before opening a dataset or observations file.
    if args.split == "holdout":
        try:
            assert_split_available(default_state_path, "holdout")
        except EvaluationDataError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(
            "error: no active holdout evaluator is available; a separately "
            "authorized v2 runner is required",
            file=sys.stderr,
        )
        return 2

    # v1 co-locates development data with the exposed holdout.
    if dataset_path.resolve() == default_dataset_path.resolve():
        print(
            "error: eval-set-v1 is retired because it co-locates a TAINTED holdout; "
            "use a separately authored, split-isolated v2 dataset",
            file=sys.stderr,
        )
        return 2
    if args.force_reproduction or args.reproduction_lineage:
        print("error: force reproduction is disabled for the evaluation runner", file=sys.stderr)
        return 2

    if args.harness_smoke:
        if args.dimension != "retrieval":
            print(
                "error: harness smoke supports retrieval plumbing only and cannot "
                "measure quality dimensions",
                file=sys.stderr,
            )
            return 2
        if args.output or args.report_md or args.observations:
            print(
                "error: harness smoke cannot emit reports or observation receipts",
                file=sys.stderr,
            )
            return 2
        try:
            # State is not mutable in smoke mode; only dataset/freeze are checked.
            dataset = load_evaluation_set(dataset_path)
            freeze = load_freeze(freeze_path)
            check_dataset_freeze(dataset, freeze)
            print(_run_harness_smoke(dataset, args.split))
            return 0
        except (OSError, ValueError, EvaluationDataError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if args.dry_run:
        try:
            dataset = load_evaluation_set(dataset_path)
            freeze = load_freeze(freeze_path)
            check_dataset_freeze(dataset, freeze)
        except (OSError, ValueError, EvaluationDataError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(
            f"dry-run ok: {dataset.dataset_id} v{dataset.dataset_version} "
            f"sha256={dataset.sha256} cases={len(dataset.cases)}"
        )
        return 0

    if args.output is None:
        print("error: --output is required (unless --dry-run)", file=sys.stderr)
        return 2
    if args.state is None:
        print(
            "error: --state is required for a mutable run; use an isolated state path",
            file=sys.stderr,
        )
        return 2
    if args.execution_mode != "offline_rule" or args.provider_role != "none":
        print(
            "error: the offline runner requires execution_mode=offline_rule and "
            "provider_role=none",
            file=sys.stderr,
        )
        return 2
    if args.data_scope != "test":
        print("error: the offline runner requires data_scope=test", file=sys.stderr)
        return 2
    candidate_arg = str(args.candidate_sha or "").lower()
    if not _GIT_SHA_RE.fullmatch(candidate_arg):
        print("error: --candidate-sha must be a full 40-character Git SHA", file=sys.stderr)
        return 2
    try:
        current_candidate = _current_candidate_sha()
    except EvaluationDataError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if candidate_arg != current_candidate:
        print("error: candidate SHA does not match the current checkout", file=sys.stderr)
        return 2

    try:
        dataset, freeze = _load_checked_dataset(dataset_path, freeze_path, args.state)
        cases = dataset.split_cases(args.split)
        if not cases:
            raise EvaluationDataError(f"split {args.split} has no cases")
    except (OSError, ValueError, EvaluationDataError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    run_id = args.run_id or f"s13-{args.split}-{args.dimension}-{uuid.uuid4().hex[:12]}"
    expected_provenance = {
        "run_id": run_id,
        "candidate_sha256": current_candidate,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "freeze_sha256": canonical_json_sha256(freeze),
        "config_sha256": frozen_config_sha256(),
        "input_sha256": _split_input_sha256(cases),
    }

    reserved = False
    try:
        reserve_split(
            args.state,
            args.split,
            run_id,
            candidate_sha256=current_candidate,
            dataset_id=dataset.dataset_id,
            dataset_version=dataset.dataset_version,
        )
        reserved = True
        if args.observations is None:
            raise EvaluationDataError(
                "offline quality runs require a signed test-only observation receipt"
            )
        loaded = load_observations(
            args.observations,
            expected_provenance=expected_provenance,
        )
        _validate_observation_coverage(cases, loaded.observations)
        outcomes = count_outcomes(loaded.observations)
        if sum(outcomes.values()) != len(cases):
            raise EvaluationDataError(
                "outcome bucket denominator does not equal frozen split case count"
            )
        metrics = compute_metrics(
            cases,
            loaded.observations,
            canonical_selectors=dataset.canonical_selectors,
            dimension=args.dimension,
        )
        gate_failures = [
            {"metric": metric.name, "value": metric.value, "reason": metric.reason}
            for metric in metrics.values()
            if metric.gate_passed is False
        ]
        failed_cases = [
            loaded.failure_details[observation.case_id]
            for observation in loaded.observations
            if observation.outcome != "passed"
        ]
        status = "gate_failed" if gate_failures else "completed"
        report = build_report(
            dataset=dataset,
            split=args.split,
            dimension=args.dimension,
            execution_mode=args.execution_mode,
            provider_role=args.provider_role,
            participant_authenticity=args.participant_authenticity,
            data_scope=args.data_scope,
            run_id=run_id,
            metrics=metrics,
            outcomes=outcomes,
            trace_id=loaded.trace_id,
            report_path=args.output,
            failed_cases=failed_cases,
            gate_failures=gate_failures,
            case_total=len(cases),
            status=status,
            provenance={
                **expected_provenance,
                "observation_receipt_sha256": loaded.receipt_sha256,
                "observation_mode": "test_only_precomputed",
            },
        )
        # A client-computable JSON checksum is not an authorization token.  The
        # only importable offline evidence is a test-mode receipt signed by the
        # same isolated harness key that authenticated observations above.
        signing_key = os.getenv(TEST_OBSERVATION_SIGNING_KEY_ENV)
        if not signing_key:
            raise EvaluationDataError("test observation signing key is required")
        attach_test_evidence_attestation(report, signing_key)
        write_json_report(report, args.output)
        if args.report_md:
            write_markdown_report(report, args.report_md)
        complete_split(args.state, args.split, run_id)
    except (OSError, ValueError, EvaluationDataError) as exc:
        if reserved:
            try:
                fail_split(args.state, args.split, run_id, reason=str(exc))
            except EvaluationDataError:
                pass
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"report written: {args.output}")
    print(f"denominator={report['denominator']} outcomes={outcomes}")
    print(
        "gates: "
        + ", ".join(
            f"{name}={'PASS' if payload.get('gate_passed') is True else ('FAIL' if payload.get('gate_passed') is False else 'NA')}"
            for name, payload in sorted(report["metrics"].items())
        )
    )
    return 1 if report["status"] == "gate_failed" else 0


if __name__ == "__main__":
    sys.exit(main())
