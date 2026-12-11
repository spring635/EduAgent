"""Stage 12B EvalRun persistence.

``persist_eval_run`` writes an assembled eval report (the same JSON document
produced by ``evals.report.build_report``) into the ``eval_run`` table so the
admin operations pages can link every dashboard metric back to a reproducible,
frozen evaluation run.  Idempotent on ``run_id``: re-persisting an existing
run is a no-op (the frozen report must not be silently overwritten).
"""

from __future__ import annotations

import re
import hmac
import os
from datetime import UTC, datetime
from typing import Any, Mapping

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.evaluation import (
    EvalDatasetVersion,
    EvalRun,
    EvalRunEvidence,
    EvalSplitReservation,
)
from evals.config import (
    DATA_SCOPES,
    DIMENSIONS,
    EXECUTION_MODES,
    FROZEN_METRICS,
    OUTCOME_BUCKETS,
    PARTICIPANT_AUTHENTICITY,
    PROVIDER_ROLES,
    SPLITS,
)
from evals.report import (
    TEST_EVIDENCE_SIGNATURE_ALGORITHM,
    canonical_report_sha256,
    evidence_attestation_signature,
)

# 未测量/占位值：仅允许在缺失时显式声明，不代表真实测量。
_PLACEHOLDER_VALUES = ("unmeasured", "unknown", "")
_REPORT_CONTRACT = "eduagent.eval-report.v2"
_REPORT_STATUSES = frozenset({"completed", "gate_failed"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_TEST_EVIDENCE_MODE_ENV = "EDUAGENT_EVAL_TEST_MODE"
_TEST_EVIDENCE_SIGNING_KEY_ENV = "EDUAGENT_EVAL_TEST_SIGNING_KEY"


def _validate_truth_quadrants(truth: Mapping[str, Any]) -> list[str]:
    """truth 四维枚举与真实性校验（审查 #6 P0 修复，fail-closed）。

    返回 blocker 列表：
    - execution_mode / provider_role / data_scope 必须在合法枚举内
      （权威枚举：evals.config，与阶段 13 评测矩阵冻结一致）；
    - participant_authenticity 必须在枚举内（fixed_sample/simulated_student/
      human_learner，或显式 unmeasured 占位）；
    - 不允许用占位值（unmeasured/unknown/空串）冒充真实测量：
      当 execution_mode 声明为 real_provider 时，participant_authenticity
      必须为 real 类参与；声明离线规则时不得声称 human_learner 真实参与。
    """
    blockers: list[str] = []
    execution_mode = str(truth.get("execution_mode") or "unmeasured")
    provider_role = str(truth.get("provider_role") or "unmeasured")
    data_scope = str(truth.get("data_scope") or "test")
    participant_authenticity = str(
        truth.get("participant_authenticity") or "unmeasured"
    )
    if execution_mode not in EXECUTION_MODES:
        blockers.append(f"unknown execution_mode {execution_mode!r}")
    if provider_role not in PROVIDER_ROLES:
        blockers.append(f"unknown provider_role {provider_role!r}")
    if data_scope not in DATA_SCOPES:
        blockers.append(f"unknown data_scope {data_scope!r}")
    if (
        participant_authenticity not in PARTICIPANT_AUTHENTICITY
        and participant_authenticity not in _PLACEHOLDER_VALUES
    ):
        blockers.append(
            f"unknown participant_authenticity {participant_authenticity!r}"
        )
    # 真实性一致性（修正：execution_mode 与 participant_authenticity 正交——
    # 真实 Provider 跑固定样例（fixed_sample）是合法组合，只需参与者来源明确）：
    # - real_provider：参与者来源必须明确（禁止占位值冒充测量）；
    # - offline/seed/mock/fallback：不得声称真人学习者参与。
    if (
        execution_mode == "real_provider"
        and participant_authenticity in _PLACEHOLDER_VALUES
    ):
        blockers.append(
            "execution_mode=real_provider requires explicit participant_authenticity "
            "(fixed_sample/simulated_student/human_learner)"
        )
    if (
        execution_mode in ("offline_rule", "seed", "mock", "fallback")
        and participant_authenticity == "human_learner"
    ):
        blockers.append(
            "offline/seed/mock/fallback runs cannot claim human learner participants"
        )
    return blockers


def _invalid_report(blockers: list[str]) -> None:
    raise AppException(
        code=422,
        message="invalid eval report v2",
        error={"error_code": "invalid_eval_report_v2", "blockers": blockers},
    )


def _nonempty_string(value: Any, field: str, blockers: list[str]) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        blockers.append(f"{field} is required")
    return normalized


def _nonnegative_int(value: Any, field: str, blockers: list[str]) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        blockers.append(f"{field} must be a non-negative integer")
        return 0
    return value


def _validate_report_v2(report: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the shared runner/import contract before any DB write."""
    blockers: list[str] = []
    if report.get("contract_version") != _REPORT_CONTRACT:
        blockers.append(f"contract_version must be {_REPORT_CONTRACT}")
    report_sha256 = str(report.get("report_sha256") or "").lower()
    if not _SHA256_RE.fullmatch(report_sha256):
        blockers.append("report_sha256 must be a SHA-256 digest")
    elif report_sha256 != canonical_report_sha256(report):
        blockers.append("report_sha256 mismatch")
    signing_key = os.getenv(_TEST_EVIDENCE_SIGNING_KEY_ENV)
    if os.getenv(_TEST_EVIDENCE_MODE_ENV) != "1" or not signing_key:
        blockers.append(
            "test-only evidence attestation is unavailable outside the isolated test environment"
        )
    elif report.get("evidence_signature_algorithm") != TEST_EVIDENCE_SIGNATURE_ALGORITHM:
        blockers.append(
            "evidence_signature_algorithm must be hmac-sha256-test-only"
        )
    else:
        signature = str(report.get("evidence_signature") or "").lower()
        if not _SHA256_RE.fullmatch(signature):
            blockers.append("evidence_signature must be an HMAC-SHA256 digest")
        elif not hmac.compare_digest(
            signature, evidence_attestation_signature(report, signing_key)
        ):
            blockers.append("evidence attestation signature verification failed")

    run_id = _nonempty_string(report.get("run_id"), "run_id", blockers)
    dataset_id = _nonempty_string(report.get("dataset_id"), "dataset_id", blockers)
    dataset_version = _nonempty_string(
        report.get("dataset_version"), "dataset_version", blockers
    )
    dataset_sha256 = str(report.get("dataset_sha256") or "").lower()
    if not _SHA256_RE.fullmatch(dataset_sha256):
        blockers.append("dataset_sha256 must be a SHA-256 digest")
    split = str(report.get("split") or "")
    if split not in SPLITS:
        blockers.append(f"unknown split {split!r}")
    elif split != "development":
        blockers.append(
            "offline eval import accepts development evidence only; holdout requires "
            "the separately authorized private runner"
        )
    dimension = str(report.get("dimension") or "")
    if dimension not in DIMENSIONS:
        blockers.append(f"unknown dimension {dimension!r}")

    truth = report.get("truth_quadrants")
    if not isinstance(truth, Mapping):
        blockers.append("truth_quadrants must be an object")
        truth = {}
    blockers.extend(_validate_truth_quadrants(truth))
    if truth.get("execution_mode") != "offline_rule":
        blockers.append("only offline_rule evidence may be imported through this endpoint")
    if truth.get("provider_role") != "none":
        blockers.append("offline import requires provider_role=none")
    if truth.get("data_scope") != "test":
        blockers.append("offline import requires data_scope=test")

    outcomes = report.get("outcomes")
    if not isinstance(outcomes, Mapping):
        blockers.append("outcomes must be an object")
        outcomes = {}
    actual_buckets = set(outcomes)
    expected_buckets = set(OUTCOME_BUCKETS)
    if actual_buckets != expected_buckets:
        blockers.append(
            f"outcomes must contain exactly {sorted(expected_buckets)}"
        )
    normalized_outcomes = {
        bucket: _nonnegative_int(outcomes.get(bucket), f"outcomes.{bucket}", blockers)
        for bucket in OUTCOME_BUCKETS
    }
    denominator = _nonnegative_int(report.get("denominator"), "denominator", blockers)
    case_total = _nonnegative_int(report.get("case_total"), "case_total", blockers)
    counted = sum(normalized_outcomes.values())
    if denominator <= 0:
        blockers.append("denominator must be greater than zero")
    if counted != denominator:
        blockers.append(
            f"outcome count {counted} must equal denominator {denominator}"
        )
    if case_total != denominator:
        blockers.append(
            f"case_total {case_total} must equal denominator {denominator}"
        )

    metrics = report.get("metrics")
    if not isinstance(metrics, Mapping):
        blockers.append("metrics must be an object")
        metrics = {}
    expected_metric_names = {
        metric.name for metric in FROZEN_METRICS if metric.dimension == dimension
    }
    if set(metrics) != expected_metric_names:
        blockers.append(
            f"metrics must exactly match frozen {dimension} metrics "
            f"{sorted(expected_metric_names)}"
        )
    for name in expected_metric_names & set(metrics):
        metric = metrics[name]
        if not isinstance(metric, Mapping):
            blockers.append(f"metrics.{name} must be an object")
            continue
        required_metric_fields = {"value", "denominator", "gate_passed", "reason"}
        if set(metric) != required_metric_fields:
            blockers.append(
                f"metrics.{name} must contain exactly {sorted(required_metric_fields)}"
            )
            continue
        _nonnegative_int(metric.get("denominator"), f"metrics.{name}.denominator", blockers)
        if metric.get("gate_passed") is not None and not isinstance(
            metric.get("gate_passed"), bool
        ):
            blockers.append(f"metrics.{name}.gate_passed must be bool or null")
        if not isinstance(metric.get("reason"), str):
            blockers.append(f"metrics.{name}.reason must be a string")
        if not isinstance(metric.get("value"), (str, int, float)) or isinstance(
            metric.get("value"), bool
        ):
            blockers.append(f"metrics.{name}.value must be string or number")

    trace_id = _nonempty_string(report.get("trace_id"), "trace_id", blockers)
    report_path = _nonempty_string(report.get("report_path"), "report_path", blockers)
    if not isinstance(report.get("failed_cases"), list):
        blockers.append("failed_cases must be a list")
    if not isinstance(report.get("gate_failures"), list):
        blockers.append("gate_failures must be a list")

    provenance = report.get("provenance")
    if not isinstance(provenance, Mapping):
        blockers.append("provenance must be an object")
        provenance = {}
    candidate_sha256 = str(provenance.get("candidate_sha256") or "").lower()
    if not _GIT_SHA_RE.fullmatch(candidate_sha256):
        blockers.append("provenance.candidate_sha256 must be a full Git SHA")
    for field in (
        "freeze_sha256",
        "config_sha256",
        "input_sha256",
        "observation_receipt_sha256",
    ):
        if not _SHA256_RE.fullmatch(str(provenance.get(field) or "").lower()):
            blockers.append(f"provenance.{field} must be a SHA-256 digest")
    if provenance.get("observation_mode") != "test_only_precomputed":
        blockers.append("provenance.observation_mode must be test_only_precomputed")

    derived_status = (
        "gate_failed"
        if any(
            isinstance(metric, Mapping) and metric.get("gate_passed") is False
            for metric in metrics.values()
        )
        else "completed"
    )
    supplied_status = str(report.get("status") or "")
    if supplied_status not in _REPORT_STATUSES:
        blockers.append(f"unknown report status {supplied_status!r}")
    elif supplied_status != derived_status:
        blockers.append(
            f"status is server-derived as {derived_status!r}, not {supplied_status!r}"
        )

    if blockers:
        _invalid_report(blockers)
    return {
        "run_id": run_id,
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "dataset_sha256": dataset_sha256,
        "split": split,
        "dimension": dimension,
        "truth": dict(truth),
        "outcomes": normalized_outcomes,
        "denominator": denominator,
        "case_total": case_total,
        "metrics": dict(metrics),
        "report_path": report_path,
        "trace_id": trace_id,
        "status": derived_status,
        "report_sha256": report_sha256,
        "canonical_report": dict(report),
        "provenance": dict(provenance),
    }


def persist_eval_run(db: Session, *, report: Mapping[str, Any]) -> dict[str, Any]:
    """Persist only a verified v2 test-evidence report, append-only by run ID."""
    validated = _validate_report_v2(report)
    existing = db.scalar(
        select(EvalRun).where(EvalRun.run_id == validated["run_id"])
    )
    if existing is not None:
        raise AppException(
            code=409,
            message="eval run already persisted (frozen, append-only)",
            error={
                "error_code": "eval_run_already_exists",
                "run_id": validated["run_id"],
            },
        )
    dataset_version = db.scalar(
        select(EvalDatasetVersion).where(
            EvalDatasetVersion.dataset_id == validated["dataset_id"],
            EvalDatasetVersion.dataset_version == validated["dataset_version"],
            EvalDatasetVersion.source_sha256 == validated["dataset_sha256"],
        )
    )
    if dataset_version is None:
        _invalid_report(["dataset_id/version/sha256 does not resolve to a frozen dataset row"])

    outcomes = validated["outcomes"]
    truth = validated["truth"]
    provenance = validated["provenance"]
    now = datetime.now(UTC)
    try:
        # The reservation, the summary row, and canonical source evidence are
        # one savepoint.  A failed insert cannot leave an apparently completed
        # EvalRun without the report it claims to summarize.
        with db.begin_nested():
            reservation = EvalSplitReservation(
                dataset_version_id=dataset_version.id,
                split=validated["split"],
                run_id=validated["run_id"],
                candidate_sha=str(provenance["candidate_sha256"]).lower(),
                status="COMPLETED",
                reason=None,
                reserved_at=now,
                completed_at=now,
            )
            db.add(reservation)
            run = EvalRun(
                run_id=validated["run_id"],
                dataset_version_id=dataset_version.id,
                split=validated["split"],
                dimension=validated["dimension"],
                execution_mode=truth["execution_mode"],
                provider_role=truth["provider_role"],
                participant_authenticity=truth["participant_authenticity"],
                data_scope=truth["data_scope"],
                case_total=validated["case_total"],
                case_passed=outcomes["passed"],
                case_failed=outcomes["failed"],
                case_timeout=outcomes["timeout"],
                case_fallback=outcomes["fallback"],
                case_aborted=outcomes["aborted"],
                case_skipped=outcomes["skipped"],
                denominator=validated["denominator"],
                metrics_json=validated["metrics"],
                report_path=validated["report_path"],
                trace_id=validated["trace_id"],
                status=validated["status"],
            )
            db.add(run)
            db.flush()
            db.add(
                EvalRunEvidence(
                    eval_run_id=run.id,
                    evidence_kind="offline_eval_report",
                    evidence_version=_REPORT_CONTRACT,
                    canonical_report_json=validated["canonical_report"],
                    report_sha256=validated["report_sha256"],
                    provenance_json=provenance,
                    observation_receipt_sha256=str(
                        provenance["observation_receipt_sha256"]
                    ).lower(),
                    candidate_sha=str(provenance["candidate_sha256"]).lower(),
                    dataset_sha256=validated["dataset_sha256"],
                    freeze_sha256=str(provenance["freeze_sha256"]).lower(),
                    config_sha256=str(provenance["config_sha256"]).lower(),
                    input_sha256=str(provenance["input_sha256"]).lower(),
                    trace_id=validated["trace_id"],
                    reservation_run_id=reservation.run_id,
                )
            )
            db.flush()
    except IntegrityError as exc:
        raise AppException(
            code=409,
            message="eval reservation or evidence already exists",
            error={
                "error_code": "eval_run_evidence_already_exists",
                "run_id": validated["run_id"],
            },
        ) from exc
    return _run_projection(run)


def _run_projection(run: EvalRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "run_id": run.run_id,
        "dataset_version_id": run.dataset_version_id,
        "split": run.split,
        "dimension": run.dimension,
        "execution_mode": run.execution_mode,
        "provider_role": run.provider_role,
        "participant_authenticity": run.participant_authenticity,
        "data_scope": run.data_scope,
        "case_total": run.case_total,
        "case_passed": run.case_passed,
        "case_failed": run.case_failed,
        "case_timeout": run.case_timeout,
        "case_fallback": run.case_fallback,
        "case_aborted": run.case_aborted,
        "case_skipped": run.case_skipped,
        "denominator": run.denominator,
        "metrics_json": run.metrics_json,
        "report_path": run.report_path,
        "trace_id": run.trace_id,
        "status": run.status,
        "run_at": run.run_at.isoformat() if run.run_at else None,
    }


def list_eval_runs(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    dimension: str | None = None,
    split: str | None = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
) -> dict[str, Any]:
    filters = []
    if dimension:
        filters.append(EvalRun.dimension == dimension)
    if split:
        filters.append(EvalRun.split == split)
    if data_scope:
        filters.append(EvalRun.data_scope == data_scope)
    if execution_mode:
        filters.append(EvalRun.execution_mode == execution_mode)
    stmt = select(EvalRun).where(*filters)
    total = int(
        db.scalar(
            select(func.count()).select_from(stmt.order_by(None).subquery())
        )
        or 0
    )
    rows = db.scalars(
        stmt.order_by(EvalRun.run_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [_run_projection(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
    }
