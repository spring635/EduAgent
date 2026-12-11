"""Stage 13: metric computation, denominator rules, frozen gates and
unmeasured handling (evals/metrics.py + evals/config.py)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from evals.config import FROZEN_METRICS_BY_NAME, UNMEASURED_UNTIL_REAL
from evals.datasets import default_dataset_paths, load_evaluation_set
from evals.metrics import (
    Observation,
    compute_metrics,
    count_outcomes,
    denominator_from_counts,
)

DATASET_PATH, _, _ = default_dataset_paths()


def _dev_cases():
    ds = load_evaluation_set(DATASET_PATH)
    return ds.split_cases("development"), ds.canonical_selectors


def _perfect_observations(cases):
    """Every case answered with exactly its expected selectors."""
    observations = []
    for case in cases:
        if case.expected_knowledge_insufficient:
            observations.append(
                Observation(case_id=case.case_id, knowledge_insufficient=True)
            )
        else:
            observations.append(
                Observation(
                    case_id=case.case_id,
                    returned_selectors=case.acceptable_citation_selectors,
                    answer=" ".join(case.expected_answer_points),
                    difficulty=case.difficulty,
                    schema_valid=True,
                    latency_ms=10.0,
                )
            )
    return observations


def test_denominator_includes_all_outcome_buckets():
    counts = {
        "passed": 3,
        "failed": 2,
        "timeout": 1,
        "fallback": 1,
        "aborted": 1,
        "skipped": 1,
    }
    assert denominator_from_counts(counts) == 9


def test_perfect_observations_pass_all_gates():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="retrieval"
    )
    assert metrics["citation_coverage"].value == 1.0
    assert metrics["invalid_citation_rate"].value == 0.0
    assert metrics["knowledge_insufficient_accuracy"].value == 1.0
    assert metrics["citation_coverage"].gate_passed is True
    assert metrics["invalid_citation_rate"].gate_passed is True
    assert metrics["knowledge_insufficient_accuracy"].gate_passed is True
    # non-regression metrics are informational (no absolute frozen threshold)
    assert metrics["mrr_at_5"].gate_passed is None


def test_failure_enters_denominator_and_fails_gate():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    # Break enough answerable cases so citation_coverage drops below the
    # frozen 0.8 gate; failures must enter the denominator.
    answerable = [c for c in cases if c.acceptable_citation_selectors]
    broken = answerable[: len(answerable) // 2]
    broken_ids = {c.case_id for c in broken}
    for i, o in enumerate(obs):
        if o.case_id in broken_ids:
            obs[i] = replace(
                o,
                returned_selectors=("markdown-chunking",),
                outcome="failed",
            )
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="retrieval"
    )
    counts = count_outcomes(obs)
    assert counts["failed"] == len(broken)
    assert counts["passed"] == len(cases) - len(broken)
    assert metrics["citation_coverage"].value < 0.8
    assert metrics["citation_coverage"].gate_passed is False
    assert metrics["invalid_citation_rate"].value == 0.0  # still a canonical selector


def test_invalid_citation_detected():
    cases, canonical = _dev_cases()
    target = next(c for c in cases if not c.is_negative)
    obs = [
        Observation(
            case_id=target.case_id,
            returned_selectors=("not-canonical",),
        )
    ]
    metrics = compute_metrics(
        [target], obs, canonical_selectors=canonical, dimension="retrieval"
    )
    assert metrics["invalid_citation_rate"].value == pytest.approx(1.0)
    assert metrics["invalid_citation_rate"].gate_passed is False


def test_negative_case_abstention_required():
    cases, canonical = _dev_cases()
    negative = next(c for c in cases if c.expected_knowledge_insufficient)
    obs = _perfect_observations(cases)
    for i, o in enumerate(obs):
        if o.case_id == negative.case_id:
            obs[i] = replace(
                o, knowledge_insufficient=False
            )  # system answered instead of abstaining
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="retrieval"
    )
    assert metrics["knowledge_insufficient_accuracy"].value < 1.0
    assert metrics["knowledge_insufficient_accuracy"].gate_passed is False


def test_content_dimension_metrics():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="content"
    )
    assert metrics["schema_pass_rate"].value == 1.0
    assert metrics["core_knowledge_point_coverage"].value == 1.0
    assert metrics["difficulty_match_rate"].value == 1.0
    assert metrics["knowledge_insufficient_truth"].value == 0.0
    # formal chain requires real provider evidence -> unmeasured
    assert metrics["formal_completion_rate"].value == "unmeasured"


def test_unmeasured_dimensions_reported_not_pretended():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    for dimension in ("learning", "multi_agent", "reliability", "deploy"):
        metrics = compute_metrics(
            cases, obs, canonical_selectors=canonical, dimension=dimension
        )
        for name, metric in metrics.items():
            assert metric.value == "unmeasured"
            assert metric.gate_passed is None
    # the four real-evidence metrics are in the unmeasured-until-real set
    for name in UNMEASURED_UNTIL_REAL:
        assert name in FROZEN_METRICS_BY_NAME


def test_cost_dimension_tracks_calls_and_latency():
    cases, canonical = _dev_cases()
    obs = [
        Observation(
            case_id=c.case_id,
            latency_ms=100.0 if i % 2 else 400.0,
            external_call_count=0,
            external_cost_usd=0.0,
        )
        for i, c in enumerate(cases)
    ]
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="cost"
    )
    assert metrics["external_call_count"].value == 0.0
    assert metrics["external_cost_usd"].value == 0.0
    assert metrics["latency_p95_ms"].value <= 500.0
    assert metrics["external_call_count"].gate_passed is True


def test_unfrozen_metric_name_rejected():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    from evals.metrics import MetricResult, validate_metric_names

    with pytest.raises(ValueError, match="unfrozen"):
        validate_metric_names({"made_up_metric": MetricResult("x", 1.0, 1)})


def test_outcome_buckets_exhaustive():
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    counts = count_outcomes(obs)
    assert sum(counts.values()) == len(cases)


def test_latency_p95_small_sample_does_not_crash():
    """statistics.quantiles(n=20) crashes below 20 samples; our deterministic
    percentile must not."""
    cases, canonical = _dev_cases()
    obs = [
        Observation(case_id=c.case_id, latency_ms=float(i % 5 + 1))
        for i, c in enumerate(cases[:5])
    ]
    metrics = compute_metrics(
        cases[:5], obs, canonical_selectors=canonical, dimension="cost"
    )
    assert metrics["latency_p95_ms"].value is not None
    assert metrics["latency_p95_ms"].value <= 500.0


def test_real_provider_forbidden_in_compute_metrics_paths():
    """Offline compute path evaluates numeric gates; real-provider evidence
    is never fabricated inside compute_metrics."""
    cases, canonical = _dev_cases()
    obs = _perfect_observations(cases)
    metrics = compute_metrics(
        cases, obs, canonical_selectors=canonical, dimension="retrieval"
    )
    assert all(m.value != "unmeasured" for m in metrics.values())
