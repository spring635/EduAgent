"""Stage 13 evaluation harness — pure metric computation.

Metric definitions are frozen in evals/config.py and documented in
docs/designs/stage13-evaluation-baseline.md section 3. Retrieval metric
definitions (mrr_at_5 / recall_at_3 / citation_accuracy) follow the stage 6
definitions in app/services/retrieval_evaluation_service.py
(_score_case_observation); they are re-implemented here as pure functions so
the harness has no service-layer dependency.

Denominator rule (frozen): denominator = passed + failed + timeout + fallback
+ aborted + skipped. Reporting only successful samples is forbidden.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from evals.config import FROZEN_METRICS_BY_NAME, OUTCOME_BUCKETS, validate_metric_names
from evals.datasets import EvalCase

UNMEASURED = "unmeasured"


@dataclass(frozen=True)
class Observation:
    """A single case observation produced by the system under evaluation.

    Outcome classification is authoritative: exactly one bucket per case so
    the denominator equals the case count.
    """

    case_id: str
    returned_selectors: tuple[str, ...] = ()
    returned_chunk_ids: tuple[str, ...] = ()
    knowledge_insufficient: bool = False
    fallback_used: bool = False
    latency_ms: float | None = None
    answer: str = ""
    schema_valid: bool | None = None
    difficulty: str | None = None
    external_call_count: int = 0
    external_cost_usd: float = 0.0
    outcome: str = "passed"

    def __post_init__(self) -> None:
        if self.outcome not in OUTCOME_BUCKETS:
            raise ValueError(f"invalid outcome bucket: {self.outcome}")


@dataclass
class MetricResult:
    name: str
    value: float | str
    denominator: int
    passed_count: int = 0
    failed_count: int = 0
    gate_passed: bool | None = None
    reason: str = ""


def _index_observations(
    observations: Iterable[Observation],
) -> dict[str, Observation]:
    return {obs.case_id: obs for obs in observations}


def count_outcomes(
    observations: Iterable[Observation],
) -> dict[str, int]:
    counts = {bucket: 0 for bucket in OUTCOME_BUCKETS}
    for obs in observations:
        counts[obs.outcome] += 1
    return counts


def denominator_from_counts(counts: Mapping[str, int]) -> int:
    return sum(counts[bucket] for bucket in OUTCOME_BUCKETS)


# ---------------------------------------------------------------- retrieval


def mrr_at_5(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    """Inverse rank of first relevant selector in top-5; stage 6 definition."""
    obs_index = _index_observations(observations)
    answerable = [
        c for c in cases if not c.is_negative and c.acceptable_citation_selectors
    ]
    if not answerable:
        return MetricResult("mrr_at_5", UNMEASURED, 0)
    total = 0.0
    for case in answerable:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        if obs.fallback_used:
            continue  # stage 6: fallback observations are excluded from metrics
        relevant = set(case.acceptable_citation_selectors)
        rank = next(
            (i for i, s in enumerate(obs.returned_selectors[:5], start=1) if s in relevant),
            None,
        )
        total += 1.0 / rank if rank else 0.0
    denominator = max(len(answerable), 1)
    return MetricResult("mrr_at_5", round(total / denominator, 4), denominator)


def recall_at_3(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    obs_index = _index_observations(observations)
    answerable = [
        c for c in cases if not c.is_negative and c.acceptable_citation_selectors
    ]
    if not answerable:
        return MetricResult("recall_at_3", UNMEASURED, 0)
    total = 0.0
    for case in answerable:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        if obs.fallback_used:
            continue
        relevant = set(case.acceptable_citation_selectors)
        returned = set(obs.returned_selectors[:3])
        total += len(relevant & returned) / len(relevant)
    denominator = max(len(answerable), 1)
    return MetricResult("recall_at_3", round(total / denominator, 4), denominator)


def citation_accuracy(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    obs_index = _index_observations(observations)
    answerable = [
        c for c in cases if not c.is_negative and c.acceptable_citation_selectors
    ]
    if not answerable:
        return MetricResult("citation_accuracy", UNMEASURED, 0)
    hits = 0
    for case in answerable:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        if obs.fallback_used:
            continue
        relevant = set(case.acceptable_citation_selectors)
        if obs.returned_selectors and obs.returned_selectors[0] in relevant:
            hits += 1
    denominator = max(len(answerable), 1)
    return MetricResult("citation_accuracy", round(hits / denominator, 4), denominator)


def citation_coverage(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    """Fraction of expected citation selectors covered by returned selectors."""
    obs_index = _index_observations(observations)
    answerable = [
        c for c in cases if not c.is_negative and c.acceptable_citation_selectors
    ]
    if not answerable:
        return MetricResult("citation_coverage", UNMEASURED, 0)
    total = 0.0
    for case in answerable:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        expected = set(case.acceptable_citation_selectors)
        returned = set(obs.returned_selectors)
        total += len(expected & returned) / len(expected)
    denominator = max(len(answerable), 1)
    return MetricResult(
        "citation_coverage",
        round(total / denominator, 4),
        denominator,
    )


def invalid_citation_rate(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
    canonical_selectors: Mapping[str, Any],
) -> MetricResult:
    """Fraction of returned selectors not present in the canonical set."""
    obs_index = _index_observations(observations)
    canonical = set(canonical_selectors)
    invalid_total = 0
    returned_total = 0
    for case in cases:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        for selector in obs.returned_selectors:
            returned_total += 1
            if selector not in canonical:
                invalid_total += 1
    if returned_total == 0:
        return MetricResult("invalid_citation_rate", 0.0, 0)
    return MetricResult(
        "invalid_citation_rate",
        round(invalid_total / returned_total, 4),
        returned_total,
    )


def knowledge_insufficient_accuracy(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    """Agreement between expected and observed knowledge_insufficient."""
    obs_index = _index_observations(observations)
    matched = 0
    total = 0
    for case in cases:
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        total += 1
        if case.expected_knowledge_insufficient == obs.knowledge_insufficient:
            matched += 1
    if total == 0:
        return MetricResult("knowledge_insufficient_accuracy", UNMEASURED, 0)
    return MetricResult(
        "knowledge_insufficient_accuracy",
        round(matched / total, 4),
        total,
    )


# ---------------------------------------------------------------- content


def schema_pass_rate(observations: Iterable[Observation]) -> MetricResult:
    valid = 0
    total = 0
    for obs in observations:
        if obs.schema_valid is None:
            continue
        total += 1
        if obs.schema_valid:
            valid += 1
    if total == 0:
        return MetricResult("schema_pass_rate", UNMEASURED, 0)
    return MetricResult("schema_pass_rate", round(valid / total, 4), total)


def _point_coverage(answer: str, point: str) -> bool:
    # Deterministic substring/term overlap on normalized text; judge-agnostic.
    needle = point.strip().strip("。，,;；")
    return needle in answer or any(
        token in answer for token in needle.split() if len(token) >= 2
    )


def core_knowledge_point_coverage(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    """Fraction of expected answer points covered by the observed answer."""
    obs_index = _index_observations(observations)
    total_points = 0
    covered_points = 0
    answerable_total = 0
    for case in cases:
        if not case.expected_answer_points:
            continue
        if case.is_negative:
            # Abstention cases are not answerable; their answer is empty by
            # design and must not drag down coverage.
            continue
        obs = obs_index.get(case.case_id)
        if obs is None:
            continue
        answerable_total += 1
        for point in case.expected_answer_points:
            total_points += 1
            if _point_coverage(obs.answer, point):
                covered_points += 1
    if total_points == 0:
        return MetricResult("core_knowledge_point_coverage", UNMEASURED, 0)
    return MetricResult(
        "core_knowledge_point_coverage",
        round(covered_points / total_points, 4),
        answerable_total,
    )


def difficulty_match_rate(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
) -> MetricResult:
    obs_index = _index_observations(observations)
    matched = 0
    total = 0
    for case in cases:
        obs = obs_index.get(case.case_id)
        if obs is None or obs.difficulty is None:
            continue
        total += 1
        if obs.difficulty == case.difficulty:
            matched += 1
    if total == 0:
        return MetricResult("difficulty_match_rate", UNMEASURED, 0)
    return MetricResult("difficulty_match_rate", round(matched / total, 4), total)


def knowledge_insufficient_truth(observations: Iterable[Observation]) -> MetricResult:
    """Count of unsourced conclusions observed (must be 0)."""
    unsourced = sum(
        1 for obs in observations if obs.answer and not obs.returned_selectors
    )
    total = sum(1 for obs in observations if obs.answer)
    return MetricResult(
        "knowledge_insufficient_truth",
        float(unsourced),
        total,
    )


# ---------------------------------------------------------------- cost


def latency_p95(observations: Iterable[Observation]) -> MetricResult:
    values = sorted(
        obs.latency_ms for obs in observations if obs.latency_ms is not None
    )
    if not values:
        return MetricResult("latency_p95_ms", UNMEASURED, 0)
    # Deterministic percentile: works for any sample size (unlike
    # statistics.quantiles which requires n >= 20).
    index = min(len(values) - 1, int(0.95 * (len(values) - 1)))
    return MetricResult(
        "latency_p95_ms",
        round(values[index], 2),
        len(values),
    )


def external_call_count(observations: Iterable[Observation]) -> MetricResult:
    total = 0
    count = 0
    for obs in observations:
        total += obs.external_call_count
        count += 1
    return MetricResult("external_call_count", float(total), count)


def external_cost_usd(observations: Iterable[Observation]) -> MetricResult:
    total = 0.0
    count = 0
    for obs in observations:
        total += obs.external_cost_usd
        count += 1
    return MetricResult("external_cost_usd", round(total, 6), count)


# ---------------------------------------------------------------- runner glue


def _apply_gate(metric: MetricResult, frozen_minimum: float | None,
                frozen_exact: float | None) -> None:
    value = metric.value
    if isinstance(value, str):  # unmeasured / not applicable
        metric.gate_passed = None
        metric.reason = "unmeasured"
        return
    if frozen_exact is not None:
        ok = abs(float(value) - frozen_exact) < 1e-9
        metric.gate_passed = ok
        metric.reason = (
            "pass" if ok else f"expected exact {frozen_exact}, got {value}"
        )
        return
    if frozen_minimum is not None:
        ok = float(value) >= frozen_minimum
        metric.gate_passed = ok
        metric.reason = (
            "pass" if ok else f"below frozen minimum {frozen_minimum}"
        )
        return
    metric.gate_passed = None
    metric.reason = "no numeric gate (informational)"


def compute_metrics(
    cases: Iterable[EvalCase],
    observations: Iterable[Observation],
    *,
    canonical_selectors: Mapping[str, Any],
    dimension: str,
) -> dict[str, MetricResult]:
    """Compute every frozen metric for the requested dimension.

    Real-provider / human-learner metrics are reported as 'unmeasured' unless
    explicit observation evidence is supplied (they cannot pass silently).
    """
    obs_list = list(observations)
    counts = count_outcomes(obs_list)
    denominator = denominator_from_counts(counts)
    results: dict[str, MetricResult] = {}

    if dimension == "retrieval":
        results["mrr_at_5"] = mrr_at_5(cases, obs_list)
        results["recall_at_3"] = recall_at_3(cases, obs_list)
        results["citation_accuracy"] = citation_accuracy(cases, obs_list)
        results["citation_coverage"] = citation_coverage(cases, obs_list)
        results["invalid_citation_rate"] = invalid_citation_rate(
            cases, obs_list, canonical_selectors
        )
        results["knowledge_insufficient_accuracy"] = knowledge_insufficient_accuracy(
            cases, obs_list
        )
    elif dimension == "content":
        results["schema_pass_rate"] = schema_pass_rate(obs_list)
        results["core_knowledge_point_coverage"] = core_knowledge_point_coverage(
            cases, obs_list
        )
        results["difficulty_match_rate"] = difficulty_match_rate(cases, obs_list)
        results["formal_completion_rate"] = MetricResult(
            "formal_completion_rate", UNMEASURED, denominator
        )
        results["knowledge_insufficient_truth"] = knowledge_insufficient_truth(
            obs_list
        )
    elif dimension == "learning":
        results["mastery_calibration_replay"] = MetricResult(
            "mastery_calibration_replay", UNMEASURED, denominator
        )
        for name in (
            "review_due_completion_rate",
            "recommendation_acceptance_rate",
            "path_completion_rate",
        ):
            results[name] = MetricResult(name, UNMEASURED, denominator)
    elif dimension == "multi_agent":
        # Rule/single-decision records are correctly labelled non-independent;
        # real multi-agent proof requires the stage 11B formal chain.
        results["participant_independent_output"] = MetricResult(
            "participant_independent_output", UNMEASURED, denominator
        )
        for name in (
            "dispute_evidence_completeness",
            "unresolved_retention",
            "arbitration_contract_pass_rate",
        ):
            results[name] = MetricResult(name, UNMEASURED, denominator)
    elif dimension == "reliability":
        for name in (
            "task_recovery_after_restart",
            "duplicate_artifact_rate",
            "terminal_state_coverage",
            "cancellation_correctness",
        ):
            results[name] = MetricResult(name, UNMEASURED, denominator)
    elif dimension == "cost":
        results["external_call_count"] = external_call_count(obs_list)
        results["external_cost_usd"] = external_cost_usd(obs_list)
        results["latency_p95_ms"] = latency_p95(obs_list)
    elif dimension == "experience":
        results["fallback_visibility"] = MetricResult(
            "fallback_visibility", UNMEASURED, denominator
        )
        results["unmeasured_display"] = MetricResult(
            "unmeasured_display", UNMEASURED, denominator
        )
    elif dimension == "deploy":
        for name in (
            "startup_health_pass",
            "migration_roundtrip_pass",
            "config_boundary_pass",
        ):
            results[name] = MetricResult(name, UNMEASURED, denominator)
    else:
        raise ValueError(f"unknown dimension: {dimension}")

    validate_metric_names(results)
    for name, metric in results.items():
        frozen = FROZEN_METRICS_BY_NAME[name]
        _apply_gate(metric, frozen.minimum, frozen.target_exact)
    return results


def metrics_to_dict(results: Mapping[str, MetricResult]) -> dict[str, Any]:
    return {
        name: {
            "value": result.value,
            "denominator": result.denominator,
            "gate_passed": result.gate_passed,
            "reason": result.reason,
        }
        for name, result in sorted(results.items())
    }
