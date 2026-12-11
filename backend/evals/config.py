"""Stage 13 evaluation harness — frozen thresholds and gate policy.

Every metric in this module is frozen before runs per
docs/designs/stage13-evaluation-baseline.md section 3. A metric that is not
declared here must NOT be reported (fail closed).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

FROZEN_CONTRACT_VERSION = "eduagent.eval-config.v1"
FROZEN_DATE = "2026-08-05"
FROZEN_BASELINE = "3fef20231231d4f508fc01d79d2b2ff9defd2424"

EXECUTION_MODES = frozenset(
    {"real_provider", "offline_rule", "seed", "mock", "fallback", "human_authored"}
)
PROVIDER_ROLES = frozenset(
    {"generation", "embedding", "reranker", "parser", "media", "none"}
)
PARTICIPANT_AUTHENTICITY = frozenset(
    {"fixed_sample", "simulated_student", "human_learner"}
)
DATA_SCOPES = frozenset({"formal", "demo", "test"})
SPLITS = frozenset({"development", "holdout"})
PERSONAS = frozenset({"beginner", "backend_developer", "knowledge_operator"})
DIFFICULTIES = frozenset({"beginner", "intermediate", "business_applied"})
GROUPS = frozenset(
    {
        "rag_boundary",
        "markdown_chunking",
        "embedding_vector",
        "prompt_citation",
        "fastapi_acceptance",
    }
)
DIMENSIONS = frozenset(
    {
        "retrieval",
        "content",
        "learning",
        "multi_agent",
        "reliability",
        "cost",
        "experience",
        "deploy",
    }
)

# A run outcome classification; every case maps to exactly one bucket so that
# the denominator equals the total case count (passed + failed + timeout +
# fallback + aborted + skipped).
OUTCOME_BUCKETS = ("passed", "failed", "timeout", "fallback", "aborted", "skipped")


@dataclass(frozen=True)
class FrozenMetric:
    """A single frozen metric: name, calculation contract, denominator rule."""

    name: str
    dimension: str
    minimum: float | None  # None means "must be reported as unmeasured/NA"
    target_exact: float | None  # exact-value gate (e.g. 0.0, 1.0)
    denominator_rule: str
    version: str
    source: str


FROZEN_METRICS: tuple[FrozenMetric, ...] = (
    # --- retrieval layer (aligned with stage 6 definitions) ---
    FrozenMetric(
        name="mrr_at_5",
        dimension="retrieval",
        minimum=None,
        target_exact=None,
        denominator_rule="answerable cases only; non-regression vs frozen baseline",
        version="knowledge.retrieval-eval.v1",
        source="retrieval-eval-v7 + eval-set-v1 observations",
    ),
    FrozenMetric(
        name="recall_at_3",
        dimension="retrieval",
        minimum=None,
        target_exact=None,
        denominator_rule="answerable cases only; non-regression vs frozen baseline",
        version="knowledge.retrieval-eval.v1",
        source="retrieval-eval-v7 + eval-set-v1 observations",
    ),
    FrozenMetric(
        name="citation_accuracy",
        dimension="retrieval",
        minimum=None,
        target_exact=None,
        denominator_rule="answerable cases only; non-regression vs frozen baseline",
        version="knowledge.retrieval-eval.v1",
        source="retrieval-eval-v7 + eval-set-v1 observations",
    ),
    FrozenMetric(
        name="citation_coverage",
        dimension="retrieval",
        minimum=0.8,
        target_exact=None,
        denominator_rule="cases with non-empty acceptable_citation_selectors",
        version="knowledge.retrieval-eval.v1",
        source="eval-set-v1",
    ),
    FrozenMetric(
        name="invalid_citation_rate",
        dimension="retrieval",
        minimum=None,
        target_exact=0.0,
        denominator_rule="all returned selectors/chunk ids",
        version="knowledge.retrieval-eval.v1",
        source="eval-set-v1",
    ),
    FrozenMetric(
        name="knowledge_insufficient_accuracy",
        dimension="retrieval",
        minimum=1.0,
        target_exact=None,
        denominator_rule="all cases incl. no-answer; strict abstention on negatives",
        version="knowledge.retrieval-eval.v1",
        source="eval-set-v1",
    ),
    # --- content layer ---
    FrozenMetric(
        name="schema_pass_rate",
        dimension="content",
        minimum=None,
        target_exact=1.0,
        denominator_rule="all evaluated content artifacts",
        version="eduagent.content-eval.v1",
        source="generation artifact schema checks",
    ),
    FrozenMetric(
        name="core_knowledge_point_coverage",
        dimension="content",
        minimum=0.8,
        target_exact=None,
        denominator_rule="cases with expected_answer_points",
        version="eduagent.content-eval.v1",
        source="eval-set-v1 vs content artifacts",
    ),
    FrozenMetric(
        name="difficulty_match_rate",
        dimension="content",
        minimum=0.8,
        target_exact=None,
        denominator_rule="all content cases",
        version="eduagent.content-eval.v1",
        source="persona x content artifacts",
    ),
    FrozenMetric(
        name="formal_completion_rate",
        dimension="content",
        minimum=None,
        target_exact=None,
        denominator_rule="formal chain tasks; UNMEASURED without formal provider",
        version="eduagent.content-eval.v1",
        source="formal chain",
    ),
    FrozenMetric(
        name="knowledge_insufficient_truth",
        dimension="content",
        minimum=None,
        target_exact=0.0,
        denominator_rule="unsourced conclusions count",
        version="eduagent.content-eval.v1",
        source="review reports",
    ),
    # --- learning state layer ---
    FrozenMetric(
        name="mastery_calibration_replay",
        dimension="learning",
        minimum=None,
        target_exact=1.0,
        denominator_rule="mastery snapshots that replay deterministically from LearningEvent",
        version="eduagent.learning-eval.v1",
        source="mastery_projection_service",
    ),
    FrozenMetric(
        name="review_due_completion_rate",
        dimension="learning",
        minimum=None,
        target_exact=None,
        denominator_rule="due review cards; UNMEASURED without human learners",
        version="eduagent.learning-eval.v1",
        source="ReviewLog",
    ),
    FrozenMetric(
        name="recommendation_acceptance_rate",
        dimension="learning",
        minimum=None,
        target_exact=None,
        denominator_rule="recommendation actions; UNMEASURED without human evidence",
        version="eduagent.learning-eval.v1",
        source="RecommendationActionRequest",
    ),
    FrozenMetric(
        name="path_completion_rate",
        dimension="learning",
        minimum=None,
        target_exact=None,
        denominator_rule="learning path completion; UNMEASURED without human evidence",
        version="eduagent.learning-eval.v1",
        source="LearningRecord",
    ),
    # --- multi-agent layer ---
    FrozenMetric(
        name="participant_independent_output",
        dimension="multi_agent",
        minimum=None,
        target_exact=1.0,
        denominator_rule="participants with independent output + call identity; rule mode must be labelled 0",
        version="eduagent.multi-agent-eval.v1",
        source="MultiAgentProposal/Critique/Vote",
    ),
    FrozenMetric(
        name="dispute_evidence_completeness",
        dimension="multi_agent",
        minimum=None,
        target_exact=1.0,
        denominator_rule="disputes with parseable evidence",
        version="eduagent.multi-agent-eval.v1",
        source="MultiAgentDispute",
    ),
    FrozenMetric(
        name="unresolved_retention",
        dimension="multi_agent",
        minimum=None,
        target_exact=1.0,
        denominator_rule="under-evidenced disputes kept unresolved",
        version="eduagent.multi-agent-eval.v1",
        source="MultiAgentDispute",
    ),
    FrozenMetric(
        name="arbitration_contract_pass_rate",
        dimension="multi_agent",
        minimum=None,
        target_exact=1.0,
        denominator_rule="arbitrations consuming only validated proposals/critiques/votes",
        version="eduagent.multi-agent-eval.v1",
        source="MultiAgentArbitration",
    ),
    # --- reliability layer ---
    FrozenMetric(
        name="task_recovery_after_restart",
        dimension="reliability",
        minimum=None,
        target_exact=1.0,
        denominator_rule="tasks recoverable or explicitly failed after restart",
        version="eduagent.reliability-eval.v1",
        source="generation_runtime",
    ),
    FrozenMetric(
        name="duplicate_artifact_rate",
        dimension="reliability",
        minimum=None,
        target_exact=0.0,
        denominator_rule="duplicate scenes/courses/learning events from idempotent recovery",
        version="eduagent.reliability-eval.v1",
        source="artifact tables",
    ),
    FrozenMetric(
        name="terminal_state_coverage",
        dimension="reliability",
        minimum=None,
        target_exact=1.0,
        denominator_rule="cancel/budget-exhausted/gate-rejected/provider-failed all terminal",
        version="eduagent.reliability-eval.v1",
        source="task state machine",
    ),
    FrozenMetric(
        name="cancellation_correctness",
        dimension="reliability",
        minimum=None,
        target_exact=1.0,
        denominator_rule="cancellations leave no half-successful formal artifacts",
        version="eduagent.reliability-eval.v1",
        source="atomicity tests",
    ),
    # --- cost layer ---
    FrozenMetric(
        name="external_call_count",
        dimension="cost",
        minimum=None,
        target_exact=0.0,
        denominator_rule="external calls during evaluation run (0 required offline)",
        version="eduagent.cost-eval.v1",
        source="harness telemetry",
    ),
    FrozenMetric(
        name="external_cost_usd",
        dimension="cost",
        minimum=None,
        target_exact=0.0,
        denominator_rule="external cost during evaluation run (0 required offline)",
        version="eduagent.cost-eval.v1",
        source="harness telemetry",
    ),
    FrozenMetric(
        name="latency_p95_ms",
        dimension="cost",
        minimum=None,
        target_exact=None,
        denominator_rule="retrieval observations; maximum 500",
        version="eduagent.cost-eval.v1",
        source="stage 6 observations",
    ),
    # --- experience layer ---
    FrozenMetric(
        name="fallback_visibility",
        dimension="experience",
        minimum=None,
        target_exact=1.0,
        denominator_rule="fallback/seed/mock explicitly labelled in UI+API",
        version="eduagent.ux-eval.v1",
        source="frontend/API contracts",
    ),
    FrozenMetric(
        name="unmeasured_display",
        dimension="experience",
        minimum=None,
        target_exact=1.0,
        denominator_rule="unmeasured metrics displayed as 'unmeasured'",
        version="eduagent.ux-eval.v1",
        source="reports",
    ),
    # --- deployment reproducibility layer ---
    FrozenMetric(
        name="startup_health_pass",
        dimension="deploy",
        minimum=None,
        target_exact=1.0,
        denominator_rule="/api/v1/health returns ok after runbook startup",
        version="eduagent.deploy-eval.v1",
        source="deploy check script",
    ),
    FrozenMetric(
        name="migration_roundtrip_pass",
        dimension="deploy",
        minimum=None,
        target_exact=1.0,
        denominator_rule="alembic upgrade head / downgrade / re-upgrade",
        version="eduagent.deploy-eval.v1",
        source="migration roundtrip",
    ),
    FrozenMetric(
        name="config_boundary_pass",
        dimension="deploy",
        minimum=None,
        target_exact=1.0,
        denominator_rule="settings boundary validation passes",
        version="eduagent.deploy-eval.v1",
        source="Settings validators",
    ),
)

FROZEN_METRICS_BY_NAME: dict[str, FrozenMetric] = {
    m.name: m for m in FROZEN_METRICS
}

# Metrics that MUST be reported as UNMEASURED until a real provider / human
# learner / formal chain exists. Keeping them in the report with explicit
# "unmeasured" prevents pretending they passed.
UNMEASURED_UNTIL_REAL: frozenset[str] = frozenset(
    {
        "formal_completion_rate",
        "review_due_completion_rate",
        "recommendation_acceptance_rate",
        "path_completion_rate",
    }
)


def validate_metric_names(reported: dict[str, Any]) -> None:
    """Fail closed: any reported metric name must be frozen."""
    unknown = set(reported) - set(FROZEN_METRICS_BY_NAME)
    if unknown:
        raise ValueError(f"unfrozen metric names reported: {sorted(unknown)}")
