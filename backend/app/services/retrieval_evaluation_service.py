from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.knowledge_term_policy import point_supported_by_blob


EVAL_CONTRACT_VERSION = "knowledge.retrieval-eval.v1"
BASELINE_CONTRACT_VERSION = "knowledge.retrieval-baseline.v1"
REPORT_CONTRACT_VERSION = "knowledge.retrieval-eval-report.v1"
CALIBRATION_RECEIPT_CONTRACT_VERSION = (
    "knowledge.retrieval-eval-development-calibration.v1"
)
LEGACY_STATE_CONTRACT_VERSION = "knowledge.retrieval-eval-state.v1"
STATE_CONTRACT_VERSION = "knowledge.retrieval-eval-state.v2"
DATASET_ID = "retrieval-eval-v1"
DATASET_ID_PATTERN = re.compile(r"^retrieval-eval-v([1-9][0-9]*)$")
SPLITS = ("development", "holdout")
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)
ANSWERABLE_GROUPS = GROUPS[:-1]
AUTHORITATIVE_OBSERVATION_FIELDS = frozenset(
    {
        "case_id",
        "knowledge_insufficient",
        "returned_chunk_ids",
        "fallback_used",
        "latency_ms",
        "strategy",
        "safety_reason_code",
        "runtime_network_dispatch_count",
        "external_call_count",
        "external_cost_usd",
        "telemetry_asserted",
    }
)
AUTHORITATIVE_CASE_RESULT_FIELDS = frozenset(
    AUTHORITATIVE_OBSERVATION_FIELDS
    | {
        "group",
        "expected_knowledge_insufficient",
        "excluded_from_hybrid_success_metrics",
        "mrr_at_5",
        "recall_at_3",
        "citation_accuracy",
        "strict_abstention",
        "returned_selector_resolution",
    }
)
KEYWORD_BASELINE_STRATEGY = "knowledge.keyword-baseline.v1"
FROZEN_CANDIDATE_ADAPTER_SPEC = (
    "app.services.retrieval_evaluation_adapter:"
    "create_local_hybrid_evaluation_adapter"
)
FROZEN_GATE_POLICY = {
    "canonical_selector_resolution": 1.0,
    "global_mrr_at_5_minimum_delta": 0.1,
    "global_recall_at_3_minimum_delta": 0.05,
    "semantic_mrr_at_5_minimum_delta": 0.2,
    "semantic_recall_at_3_minimum_delta": 0.15,
    "cross_chapter_recall_at_3_minimum_delta": 0.1,
    "exact_term_non_regression": True,
    "code_symbol_non_regression": True,
    "citation_accuracy_non_regression": True,
    "holdout_no_answer_strict_abstention": "6/6",
    "holdout_answerable_not_false_insufficient": "at least 23/24",
    "cpu_warm_latency_p95_ms_maximum": 500,
    "five_chunk_index_build_seconds_maximum": 60,
    "runtime_network_dispatch_count": 0,
    "external_call_count": 0,
    "external_cost": 0,
}
GATE_POLICY_V2_CONTRACT_VERSION = "knowledge.retrieval-eval-gate-policy.v2"
_DEVELOPMENT_GATE_POLICY_V2_KEYS = frozenset(
    {
        "strict_answerable_acceptance",
        "answerable_not_false_insufficient",
        "allowed_false_insufficient_count",
        "expected_case_count",
        "expected_answerable_case_count",
        "expected_no_answer_case_count",
        "groups",
        "v6_unconsumed_holdout_promoted",
        "policy_reason",
    }
)
_FREEZE_DEFINITION_KEYS = (
    "contract_version",
    "dataset_id",
    "dataset_version",
    "dataset_path",
    "dataset_bytes",
    "dataset_sha256",
    "source_path",
    "source_version",
    "source_sha256",
    "scope",
    "partition_policy",
    "metric_definitions",
    "candidate_parameters",
    "gates",
    "keyword_baseline",
)
_SAFE_DIAGNOSTIC_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,95}$")
_DECISION_SIGNAL_V2_CONTRACT_VERSION = "knowledge.retrieval-decision-signals.v2"
_DECISION_SIGNAL_V3_CONTRACT_VERSION = "knowledge.retrieval-decision-signals.v3"
_DECISION_SIGNAL_V2_SAFE_FIELDS = (
    "contract_version",
    "positive_keyword_candidate_count",
    "vector_candidate_count",
    "max_vector_cosine",
    "second_vector_cosine",
    "top1_top2_vector_margin",
    "vector_below_minimum",
    "trusted_lexical_support",
    "trusted_lexical_route",
    "top_candidate_keyword_rank",
    "top_candidate_vector_rank",
    "top_candidate_keyword_score",
    "top_candidate_vector_score",
    "top_candidate_ascii_leaf_heading_anchor",
    "semantic_only_ambiguous",
)
_DECISION_SIGNAL_V3_SAFE_FIELDS = (
    *_DECISION_SIGNAL_V2_SAFE_FIELDS,
    "meaningful_lexical_evidence",
    "lexical_evidence_strength",
    "weak_bigram_candidate_count",
    "strong_lexical_candidate_count",
    "query_strong_lexical_coverage",
    "top_keyword_margin",
    "keyword_vector_top1_agree",
    "top_candidate_complete_heading_match",
    "top_candidate_complete_materialized_technical_match",
    "top_candidate_rare_cjk_gram_match_count",
    "complete_technical_materialized_candidate_count",
    "unique_matching_weak_bigram_count",
    "generic_single_weak_lexical_ood",
    "lexical_top1_guard_applied",
    "lexical_top1_guard_policy_id",
    "query_aspect_count",
    "selected_aspect_ids",
    "aspect_coverage_selection_applied",
    "final_selection_policy_id",
    "semantic_dense_certified",
)


class EvaluationDataError(ValueError):
    pass


class EvaluationOrderError(RuntimeError):
    pass


@dataclass(frozen=True)
class RelevanceJudgment:
    canonical_selector_id: str
    chunk_id: str
    relevance_grade: int


@dataclass(frozen=True)
class EvaluationCase:
    case_id: str
    split: str
    group: str
    query: str
    query_tags: tuple[str, ...]
    required_points: tuple[str, ...]
    relevance_judgments: tuple[RelevanceJudgment, ...]
    expected_knowledge_insufficient: bool

    @property
    def relevant_chunk_ids(self) -> tuple[str, ...]:
        return tuple(
            judgment.chunk_id
            for judgment in self.relevance_judgments
            if judgment.relevance_grade > 0
        )


@dataclass(frozen=True)
class EvaluationQuery:
    """Label-free input visible to a candidate retrieval implementation."""

    case_id: str
    query: str
    query_tags: tuple[str, ...]


@dataclass(frozen=True)
class EvaluationDataset:
    path: Path
    sha256: str
    evaluation_definition_sha256: str | None
    dataset_id: str
    dataset_version: str
    cases: tuple[EvaluationCase, ...]
    canonical_selectors: Mapping[str, Mapping[str, Any]]
    dataset_selector_resolution_rate: float
    canonical_chunk_ids: frozenset[str]
    split_group_counts: Mapping[tuple[str, str], int]
    # v1-v6 intentionally retain the legacy development acceptance rule.  A
    # versioned policy is attached only after its frozen definition validates.
    development_gate_policy: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class SearchObservation:
    chunk_ids: tuple[str, ...]
    knowledge_insufficient: bool
    latency_ms: float
    strategy: str
    fallback_used: bool = False
    safety_reason_code: str = "ok"
    runtime_network_dispatch_count: int = 0
    external_call_count: int = 0
    external_cost_usd: float = 0.0
    telemetry_asserted: bool = False
    # This is evaluation-side only. It is never included in a candidate
    # report or supplied to the candidate; it can be copied into an explicit
    # development-only calibration receipt after a search returns.
    decision_signals: Mapping[str, Any] | None = None

    @classmethod
    def from_value(
        cls,
        value: SearchObservation | Mapping[str, Any] | Any,
        *,
        measured_latency_ms: float,
    ) -> SearchObservation:
        if isinstance(value, cls):
            return value

        trace = value
        result = _value(trace, "result", trace)
        raw_chunks = _value(result, "retrieved_chunks", ())
        chunk_ids = _value(result, "retrieved_chunk_ids", None)
        if chunk_ids is None:
            chunk_ids = [
                _value(chunk, "chunk_id", "")
                for chunk in raw_chunks
                if _value(chunk, "chunk_id", "")
            ]

        telemetry_fields = (
            "runtime_network_dispatch_count",
            "external_call_count",
            "external_cost_usd",
        )
        telemetry_asserted = all(_has_value(trace, field) for field in telemetry_fields)
        return cls(
            chunk_ids=tuple(str(item) for item in chunk_ids if str(item)),
            knowledge_insufficient=bool(
                _value(result, "knowledge_insufficient", True)
            ),
            latency_ms=float(_value(trace, "latency_ms", measured_latency_ms)),
            strategy=str(_value(trace, "strategy", "unknown")),
            fallback_used=bool(_value(trace, "fallback_used", False)),
            safety_reason_code=str(
                _value(trace, "safety_reason_code", "telemetry_unasserted")
            ),
            runtime_network_dispatch_count=int(
                _value(trace, "runtime_network_dispatch_count", 0)
            ),
            external_call_count=int(_value(trace, "external_call_count", 0)),
            external_cost_usd=float(_value(trace, "external_cost_usd", 0.0)),
            telemetry_asserted=telemetry_asserted,
            decision_signals=_privacy_safe_decision_signals_from_trace(trace),
        )


class EvaluationSearcher(Protocol):
    def search(
        self,
        query: EvaluationQuery,
    ) -> SearchObservation | Mapping[str, Any] | Any:
        ...


class KeywordBaselineSearcher:
    """Frozen Stage 5 behavior, without leaking relevance labels into the query."""

    def __init__(self, knowledge_base: MarkdownKnowledgeBase) -> None:
        self._knowledge_base = knowledge_base

    def search(self, query: EvaluationQuery) -> SearchObservation:
        started = time.perf_counter()
        result = self._knowledge_base.search(
            query=query.query,
            tags=list(query.query_tags),
            top_k=5,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        return SearchObservation(
            chunk_ids=tuple(chunk.chunk_id for chunk in result.retrieved_chunks),
            knowledge_insufficient=result.knowledge_insufficient,
            latency_ms=latency_ms,
            strategy=KEYWORD_BASELINE_STRATEGY,
            runtime_network_dispatch_count=0,
            external_call_count=0,
            external_cost_usd=0.0,
            telemetry_asserted=True,
        )


def load_evaluation_dataset(
    dataset_path: str | Path,
    *,
    knowledge_base: MarkdownKnowledgeBase,
    freeze_path: str | Path | None = None,
) -> EvaluationDataset:
    path = Path(dataset_path).resolve()
    raw_bytes = path.read_bytes()
    dataset_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("evaluation_dataset_invalid_json") from exc
    if not isinstance(raw, dict):
        raise EvaluationDataError("evaluation_dataset_not_object")
    if raw.get("contract_version") != EVAL_CONTRACT_VERSION:
        raise EvaluationDataError("evaluation_contract_version_mismatch")
    dataset_id = _required_string(raw, "dataset_id")
    dataset_version = _required_string(raw, "dataset_version")
    dataset_match = DATASET_ID_PATTERN.fullmatch(dataset_id)
    if (
        dataset_match is None
        or dataset_match.group(1) != dataset_version
    ):
        raise EvaluationDataError("evaluation_dataset_id_mismatch")
    if raw.get("data_scope") != "test" or raw.get("synthetic") is not True:
        raise EvaluationDataError("evaluation_dataset_scope_must_be_synthetic_test")
    if raw.get("formal_knowledge_quality_evidence") is not False:
        raise EvaluationDataError("evaluation_dataset_formal_claim_must_be_false")

    freeze: Mapping[str, Any] | None = None
    evaluation_definition_sha256: str | None = None
    development_gate_policy: Mapping[str, Any] | None = None
    if freeze_path is not None:
        freeze, evaluation_definition_sha256 = _verify_freeze(
            raw_bytes=raw_bytes,
            raw_dataset=raw,
            freeze_path=Path(freeze_path),
            dataset_sha256=dataset_sha256,
            knowledge_base=knowledge_base,
        )
        development_gate_policy = _validate_development_gate_policy(freeze)

    raw_authorizations = raw.get("source_authorizations")
    raw_selectors = raw.get("canonical_selectors")
    raw_cases = raw.get("cases")
    if not isinstance(raw_authorizations, dict) or not raw_authorizations:
        raise EvaluationDataError("source_authorizations_missing")
    if not isinstance(raw_selectors, dict) or not raw_selectors:
        raise EvaluationDataError("canonical_selectors_missing")
    if not isinstance(raw_cases, list):
        raise EvaluationDataError("evaluation_cases_missing")
    if int(dataset_version) >= 2:
        _validate_vn_lineage_and_query_audit(
            dataset_path=path,
            raw_dataset=raw,
        )

    resolved_selector_count = 0
    selectors: dict[str, Mapping[str, Any]] = {}
    resolved_chunks: dict[str, Any] = {}
    canonical_chunk_ids: set[str] = set()
    for selector_id, selector in raw_selectors.items():
        if not isinstance(selector_id, str) or not isinstance(selector, dict):
            raise EvaluationDataError("canonical_selector_invalid")
        resolved = knowledge_base.resolve_selector(selector)
        if resolved is not None:
            resolved_selector_count += 1
            canonical_chunk_ids.add(resolved.chunk_id)
            resolved_chunks[selector_id] = resolved
        selectors[selector_id] = selector
    if resolved_selector_count != len(selectors):
        raise EvaluationDataError("canonical_selector_unresolved")

    cases: list[EvaluationCase] = []
    case_ids: set[str] = set()
    split_group_counts: Counter[tuple[str, str]] = Counter()
    for raw_case in raw_cases:
        if not isinstance(raw_case, dict):
            raise EvaluationDataError("evaluation_case_invalid")
        case_id = _required_string(raw_case, "case_id")
        if case_id in case_ids:
            raise EvaluationDataError(f"evaluation_case_duplicate:{case_id}")
        case_ids.add(case_id)
        split = _required_string(raw_case, "split")
        group = _required_string(raw_case, "group")
        if split not in SPLITS or group not in GROUPS:
            raise EvaluationDataError(f"evaluation_case_partition_invalid:{case_id}")
        if (
            raw_case.get("data_scope") != "test"
            or raw_case.get("synthetic") is not True
        ):
            raise EvaluationDataError(f"evaluation_case_scope_invalid:{case_id}")
        authorization_id = _required_string(
            raw_case,
            "source_authorization_id",
        )
        if authorization_id not in raw_authorizations:
            raise EvaluationDataError(
                f"evaluation_case_authorization_unresolved:{case_id}"
            )

        selector_ids = _string_tuple(raw_case.get("canonical_selector_ids"))
        raw_judgments = raw_case.get("relevance_judgments")
        if not isinstance(raw_judgments, list):
            raise EvaluationDataError(f"relevance_judgments_invalid:{case_id}")
        judgments: list[RelevanceJudgment] = []
        judgment_selector_ids: list[str] = []
        for item in raw_judgments:
            if not isinstance(item, dict):
                raise EvaluationDataError(f"relevance_judgment_invalid:{case_id}")
            selector_id = _required_string(item, "canonical_selector_id")
            selector = selectors.get(selector_id)
            if selector is None:
                raise EvaluationDataError(
                    f"relevance_selector_unresolved:{case_id}:{selector_id}"
                )
            grade = item.get("relevance_grade")
            if type(grade) is not int or grade not in {1, 2, 3}:
                raise EvaluationDataError(
                    f"relevance_grade_invalid:{case_id}:{selector_id}"
                )
            judgments.append(
                RelevanceJudgment(
                    canonical_selector_id=selector_id,
                    chunk_id=_required_string(selector, "chunk_id"),
                    relevance_grade=grade,
                )
            )
            judgment_selector_ids.append(selector_id)
        if tuple(judgment_selector_ids) != selector_ids:
            raise EvaluationDataError(
                f"canonical_selector_judgment_mismatch:{case_id}"
            )

        expected_insufficient = raw_case.get("expected_knowledge_insufficient")
        if type(expected_insufficient) is not bool:
            raise EvaluationDataError(
                f"expected_knowledge_insufficient_invalid:{case_id}"
            )
        if group == "no_answer":
            if not expected_insufficient or selector_ids:
                raise EvaluationDataError(f"no_answer_truth_invalid:{case_id}")
            for point in _nonempty_string_tuple(
                raw_case.get("required_points"),
                field=f"required_points:{case_id}",
            ):
                if any(
                    point_supported_by_blob(
                        point,
                        f"{chunk.content} {chunk.excerpt}",
                    )
                    for chunk in resolved_chunks.values()
                ):
                    raise EvaluationDataError(
                        f"no_answer_point_has_canonical_support:{case_id}:{point}"
                    )
        elif expected_insufficient or not selector_ids:
            raise EvaluationDataError(f"answerable_truth_invalid:{case_id}")
        else:
            relevant_chunks = [
                resolved_chunks[selector_id] for selector_id in selector_ids
            ]
            for point in _nonempty_string_tuple(
                raw_case.get("required_points"),
                field=f"required_points:{case_id}",
            ):
                if not any(
                    point_supported_by_blob(
                        point,
                        f"{chunk.content} {chunk.excerpt}",
                    )
                    for chunk in relevant_chunks
                ):
                    raise EvaluationDataError(
                        f"answerable_point_not_supported:{case_id}:{point}"
                    )

        cases.append(
            EvaluationCase(
                case_id=case_id,
                split=split,
                group=group,
                query=_required_string(raw_case, "query"),
                query_tags=_string_tuple(raw_case.get("query_tags")),
                required_points=_nonempty_string_tuple(
                    raw_case.get("required_points"),
                    field=f"required_points:{case_id}",
                ),
                relevance_judgments=tuple(judgments),
                expected_knowledge_insufficient=expected_insufficient,
            )
        )
        split_group_counts[(split, group)] += 1

    expected_counts = _expected_partition_counts(freeze)
    if dict(split_group_counts) != expected_counts:
        raise EvaluationDataError("evaluation_partition_count_mismatch")

    return EvaluationDataset(
        path=path,
        sha256=dataset_sha256,
        evaluation_definition_sha256=evaluation_definition_sha256,
        dataset_id=dataset_id,
        dataset_version=dataset_version,
        cases=tuple(cases),
        canonical_selectors=selectors,
        dataset_selector_resolution_rate=(
            resolved_selector_count / len(selectors) if selectors else 0.0
        ),
        canonical_chunk_ids=frozenset(canonical_chunk_ids),
        split_group_counts=dict(split_group_counts),
        development_gate_policy=development_gate_policy,
    )


def build_keyword_baseline_bundle(
    dataset: EvaluationDataset,
    *,
    knowledge_base: MarkdownKnowledgeBase,
) -> dict[str, Any]:
    searcher = KeywordBaselineSearcher(knowledge_base)
    return {
        "contract_version": BASELINE_CONTRACT_VERSION,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "strategy": KEYWORD_BASELINE_STRATEGY,
        "label_policy": (
            "required_points and relevance judgments are evaluation truth only; "
            "only query and query_tags are supplied to retrieval"
        ),
        "splits": {
            split: evaluate_split(
                dataset,
                split=split,
                searcher=searcher,
                evaluation_kind="baseline",
            )
            for split in SPLITS
        },
    }


def load_keyword_baseline_bundle(
    baseline_path: str | Path,
    *,
    dataset: EvaluationDataset,
    freeze_path: str | Path,
) -> dict[str, Any]:
    path = Path(baseline_path)
    raw_bytes = path.read_bytes()
    try:
        baseline = json.loads(raw_bytes.decode("utf-8"))
        freeze = json.loads(Path(freeze_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("keyword_baseline_invalid") from exc
    expected_sha256 = _required_mapping(freeze, "keyword_baseline").get("sha256")
    if hashlib.sha256(raw_bytes).hexdigest() != expected_sha256:
        raise EvaluationDataError("keyword_baseline_hash_mismatch")
    if (
        baseline.get("contract_version") != BASELINE_CONTRACT_VERSION
        or baseline.get("dataset_id") != dataset.dataset_id
        or baseline.get("dataset_version") != dataset.dataset_version
        or baseline.get("dataset_sha256") != dataset.sha256
        or baseline.get("strategy") != KEYWORD_BASELINE_STRATEGY
    ):
        raise EvaluationDataError("keyword_baseline_identity_mismatch")
    splits = _required_mapping(baseline, "splits")
    for split in SPLITS:
        split_report = _required_mapping(splits, split)
        if (
            split_report.get("split") != split
            or split_report.get("dataset_sha256") != dataset.sha256
        ):
            raise EvaluationDataError("keyword_baseline_split_mismatch")
        _required_mapping(split_report, "metrics")
    return dict(baseline)


def evaluate_split(
    dataset: EvaluationDataset,
    *,
    split: str,
    searcher: EvaluationSearcher | Callable[[EvaluationQuery], Any],
    evaluation_kind: str,
    baseline_split: Mapping[str, Any] | None = None,
    index_build_seconds: float = 0.0,
    calibration_diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if split not in SPLITS:
        raise EvaluationDataError("evaluation_split_invalid")
    if evaluation_kind not in {"baseline", "candidate"}:
        raise EvaluationDataError("evaluation_kind_invalid")
    if evaluation_kind == "candidate" and baseline_split is None:
        raise EvaluationDataError("candidate_requires_baseline")
    if calibration_diagnostics is not None and (
        evaluation_kind != "candidate" or split != "development"
    ):
        raise EvaluationDataError(
            "calibration_diagnostics_development_candidate_only"
        )

    case_results: list[dict[str, Any]] = []
    for case in dataset.cases:
        if case.split != split:
            continue
        started = time.perf_counter()
        candidate_query = EvaluationQuery(
            case_id=case.case_id,
            query=case.query,
            query_tags=case.query_tags,
        )
        raw_observation = _invoke_searcher(searcher, candidate_query)
        measured_latency_ms = (time.perf_counter() - started) * 1000
        observation = SearchObservation.from_value(
            raw_observation,
            measured_latency_ms=measured_latency_ms,
        )
        if calibration_diagnostics is not None:
            calibration_diagnostics.append(
                _development_calibration_case_diagnostic(
                    query=candidate_query,
                    observation=observation,
                )
            )
        case_results.append(
            _score_case_observation(
                case,
                observation=observation,
                canonical_chunk_ids=dataset.canonical_chunk_ids,
            )
        )

    metrics = _aggregate_metrics(
        case_results,
        dataset_selector_resolution_rate=dataset.dataset_selector_resolution_rate,
        index_build_seconds=index_build_seconds,
    )
    report: dict[str, Any] = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "evaluation_kind": evaluation_kind,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "split": split,
        "metrics": metrics,
        "cases": case_results,
    }
    if evaluation_kind == "candidate":
        assert baseline_split is not None
        gates = _candidate_gates(
            split=split,
            metrics=metrics,
            baseline_metrics=_required_mapping(baseline_split, "metrics"),
            development_gate_policy=dataset.development_gate_policy,
        )
        report["baseline_contract_version"] = baseline_split.get(
            "contract_version",
            REPORT_CONTRACT_VERSION,
        )
        report["gates"] = gates
        report["status"] = "PASS" if all(gate["passed"] for gate in gates) else "FAIL"
    else:
        report["status"] = "BASELINE_RECORDED"
    return report


def build_development_calibration_receipt(
    *,
    dataset: EvaluationDataset,
    report: Mapping[str, Any],
    candidate_signature: str,
    source_report_raw_sha256: str,
    diagnostics: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Create a development-only, no-label calibration audit artifact.

    The candidate report remains the authoritative, strictly recomputed
    evidence artifact. This receipt is deliberately separate: it binds to the
    development report but carries only candidate-visible case identities and
    post-search, privacy-safe decision signals. It neither reads nor mutates
    holdout state, and it cannot be generated for a holdout split.
    """

    signature = _validated_candidate_signature(candidate_signature)
    report_sha256 = _validated_required_sha256(
        source_report_raw_sha256,
        field="calibration_source_report_raw_sha256",
    )
    if (
        report.get("contract_version") != REPORT_CONTRACT_VERSION
        or report.get("evaluation_kind") != "candidate"
        or report.get("split") != "development"
        or report.get("dataset_id") != dataset.dataset_id
        or report.get("dataset_version") != dataset.dataset_version
        or report.get("dataset_sha256") != dataset.sha256
        or report.get("candidate_signature") != signature
        or report.get("evaluation_definition_sha256")
        != dataset.evaluation_definition_sha256
    ):
        raise EvaluationDataError("calibration_receipt_report_identity_invalid")

    expected_case_ids = [
        case.case_id for case in dataset.cases if case.split == "development"
    ]
    normalized_cases = [
        _normalize_development_calibration_diagnostic(item)
        for item in diagnostics
    ]
    case_ids = [item["case_id"] for item in normalized_cases]
    if case_ids != expected_case_ids or len(case_ids) != len(set(case_ids)):
        raise EvaluationDataError("calibration_receipt_case_population_invalid")

    metrics = _required_mapping(report, "metrics")
    outcome = {
        "case_count": _required_nonnegative_int(
            metrics,
            "case_count",
            error="calibration_receipt_metrics_invalid",
        ),
        "answerable_not_false_insufficient_count": _required_nonnegative_int(
            metrics,
            "answerable_not_insufficient_count",
            error="calibration_receipt_metrics_invalid",
        ),
        "no_answer_strict_abstention_count": _required_nonnegative_int(
            metrics,
            "no_answer_strict_abstention_count",
            error="calibration_receipt_metrics_invalid",
        ),
    }
    if outcome["case_count"] != len(normalized_cases):
        raise EvaluationDataError("calibration_receipt_metrics_invalid")

    return {
        "contract_version": CALIBRATION_RECEIPT_CONTRACT_VERSION,
        "scope": {
            "split": "development",
            "development_truth_may_be_aggregated": True,
            "holdout_truth_accessed": False,
            "holdout_state_mutated": False,
            "candidate_parameter_mutated": False,
        },
        "dataset": {
            "dataset_id": dataset.dataset_id,
            "dataset_version": dataset.dataset_version,
            "dataset_sha256": dataset.sha256,
            "evaluation_definition_sha256": (
                dataset.evaluation_definition_sha256
            ),
        },
        "candidate_signature": signature,
        "candidate_input_contract": {
            "visible_fields": ["case_id", "query", "query_tags"],
            "receipt_excludes": [
                "query",
                "query_tags",
                "required_points",
                "canonical_selector_ids",
                "relevance_judgments",
                "expected_knowledge_insufficient",
                "returned_chunk_ids",
                "retrieval_run_id",
                "model_path",
            ],
        },
        "source_report": {
            "raw_sha256": report_sha256,
            "canonical_json_sha256": _json_sha256(report),
        },
        "development_outcome_summary": outcome,
        "decision_signal_summary": _development_calibration_summary(
            normalized_cases
        ),
        "cases": normalized_cases,
    }


def write_development_calibration_receipt(
    path: str | Path,
    receipt: Mapping[str, Any],
) -> None:
    """Persist a calibration receipt once without changing evaluation state."""

    target = Path(path)
    if target.exists():
        raise EvaluationOrderError(
            "development_calibration_receipt_already_exists"
        )
    encoded = (
        json.dumps(
            receipt,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            stream.write(encoded)
    except FileExistsError as exc:
        raise EvaluationOrderError(
            "development_calibration_receipt_already_exists"
        ) from exc


def reserve_development(
    state_path: str | Path,
    *,
    dataset: EvaluationDataset,
    candidate_signature: str,
    baseline_sha256: str | None = None,
    baseline_split: Mapping[str, Any] | None = None,
    index_build_seconds: float | None = None,
    freeze_path: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(state_path)
    with _exclusive_state_lock(path):
        state = _load_state(path)
        _validate_dataset_state_identity(state, dataset=dataset)
        signature = _validated_state_candidate_signature(candidate_signature)
        baseline_digest = _validated_optional_sha256(
            baseline_sha256,
            field="baseline_sha256",
        )
        frozen_index_build_seconds = _validated_index_build_seconds(
            index_build_seconds,
            required=_is_governed_v2(dataset),
        )
        if _is_governed_v2(dataset) and baseline_digest is None:
            raise EvaluationOrderError("baseline_sha256_required")
        if _is_governed_v2(dataset):
            if freeze_path is None:
                raise EvaluationOrderError(
                    "development_freeze_path_required"
                )
            assert baseline_digest is not None
            baseline_split_digest = _frozen_baseline_split_digest(
                freeze_path=Path(freeze_path),
                dataset=dataset,
                split="development",
                baseline_sha256=baseline_digest,
                supplied_split=baseline_split,
            )
        else:
            baseline_split_digest = _validated_baseline_split_digest(
                baseline_split,
                dataset=dataset,
                split="development",
                required=False,
            )
        attempts = _development_attempts(state)
        if state.get("holdout_status") is not None:
            raise EvaluationOrderError(
                "development_locked_after_holdout_reservation"
            )
        if any(attempt["status"] == "PASS" for attempt in attempts):
            raise EvaluationOrderError("development_pass_freezes_candidate")
        if any(
            attempt["candidate_signature"] == signature
            for attempt in attempts
        ):
            raise EvaluationOrderError(
                "development_candidate_already_consumed"
            )
        if attempts and attempts[-1]["status"] != "FAIL":
            raise EvaluationOrderError(
                "development_attempt_incomplete_requires_review"
            )

        attempt_number = len(attempts) + 1
        prior_state_sha256 = _json_sha256(state)
        reservation_id = _reservation_id(
            split="development",
            dataset=dataset,
            candidate_signature=signature,
            attempt_number=attempt_number,
            prior_state_sha256=prior_state_sha256,
        )
        attempt: dict[str, Any] = {
            "attempt_number": attempt_number,
            "candidate_signature": signature,
            "status": "RESERVED",
            "reservation_id": reservation_id,
            "prior_state_sha256": prior_state_sha256,
        }
        if baseline_digest is not None:
            attempt["baseline_sha256"] = baseline_digest
        if baseline_split_digest is not None:
            attempt["baseline_split_canonical_sha256"] = baseline_split_digest
        if frozen_index_build_seconds is not None:
            attempt["index_build_seconds"] = frozen_index_build_seconds
        attempts.append(attempt)
        state["development_attempts"] = attempts
        state["active_development_attempt"] = attempt_number
        state["candidate_signature"] = signature
        state["development_status"] = "RESERVED"
        state["development_reservation"] = reservation_id
        _write_json(path, state)
        return state


def reserve_holdout(
    state_path: str | Path,
    *,
    dataset: EvaluationDataset,
    candidate_signature: str,
    baseline_sha256: str | None = None,
    baseline_split: Mapping[str, Any] | None = None,
    index_build_seconds: float | None = None,
    freeze_path: str | Path | None = None,
    expected_state_sha256: str | None = None,
) -> dict[str, Any]:
    path = Path(state_path)
    with _exclusive_state_lock(path):
        governed_v2 = _is_governed_v2(dataset)
        state_raw_bytes = path.read_bytes() if path.exists() else b""
        state_raw_sha256 = hashlib.sha256(state_raw_bytes).hexdigest()
        if governed_v2:
            supplied_state_sha256 = _validated_required_sha256(
                expected_state_sha256,
                field="expected_state_sha256",
            )
            if not state_raw_bytes or state_raw_sha256 != supplied_state_sha256:
                raise EvaluationOrderError("evaluation_state_cas_mismatch")
        state = (
            _load_state_bytes(state_raw_bytes)
            if governed_v2
            else _load_state(path)
        )
        _validate_dataset_state_identity(state, dataset=dataset)
        signature = _validated_state_candidate_signature(candidate_signature)
        attempts = _development_attempts(state)
        if not attempts or attempts[-1]["status"] != "PASS":
            raise EvaluationOrderError("development_must_pass_before_holdout")
        if attempts[-1]["candidate_signature"] != signature:
            raise EvaluationOrderError("candidate_changed_after_development_pass")
        if state.get("candidate_signature") != signature:
            raise EvaluationOrderError("candidate_changed_after_development_pass")
        if state.get("holdout_status") is not None:
            raise EvaluationOrderError(
                "holdout_already_consumed_requires_next_dataset_version"
            )

        baseline_digest = _validated_optional_sha256(
            baseline_sha256,
            field="baseline_sha256",
        )
        frozen_index_build_seconds = _validated_index_build_seconds(
            index_build_seconds,
            required=governed_v2,
        )
        if governed_v2:
            if baseline_digest is None:
                raise EvaluationOrderError("baseline_sha256_required")
            if freeze_path is None:
                raise EvaluationOrderError("holdout_freeze_path_required")
            baseline_split_digest = _frozen_baseline_split_digest(
                freeze_path=Path(freeze_path),
                dataset=dataset,
                split="holdout",
                baseline_sha256=baseline_digest,
                supplied_split=baseline_split,
            )
            _verify_v2_holdout_preflight(
                freeze_path=Path(freeze_path),
                state_path=path,
                state_raw_bytes=state_raw_bytes,
                state=state,
                dataset=dataset,
                candidate_signature=signature,
                baseline_sha256=baseline_digest,
            )
        else:
            baseline_split_digest = _validated_baseline_split_digest(
                baseline_split,
                dataset=dataset,
                split="holdout",
                required=False,
            )
        prior_state_sha256 = _json_sha256(state)
        reservation_id = _reservation_id(
            split="holdout",
            dataset=dataset,
            candidate_signature=signature,
            attempt_number=int(attempts[-1]["attempt_number"]),
            prior_state_sha256=prior_state_sha256,
        )
        holdout: dict[str, Any] = {
            "candidate_signature": signature,
            "development_attempt_number": attempts[-1]["attempt_number"],
            "status": "RESERVED",
            "reservation_id": reservation_id,
            "prior_state_sha256": prior_state_sha256,
        }
        if baseline_digest is not None:
            holdout["baseline_sha256"] = baseline_digest
        if baseline_split_digest is not None:
            holdout["baseline_split_canonical_sha256"] = baseline_split_digest
        if frozen_index_build_seconds is not None:
            holdout["index_build_seconds"] = frozen_index_build_seconds
        state["holdout"] = holdout
        state["holdout_status"] = "RESERVED"
        state["holdout_reservation"] = reservation_id
        _write_json(path, state)
        return state


def record_evaluation_state(
    state_path: str | Path,
    *,
    dataset: EvaluationDataset,
    candidate_signature: str,
    report: Mapping[str, Any],
    reservation_id: str | None = None,
    baseline_split: Mapping[str, Any] | None = None,
    baseline_sha256: str | None = None,
    index_build_seconds: float | None = None,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(state_path)
    with _exclusive_state_lock(path):
        state = _load_state(path)
        _validate_dataset_state_identity(state, dataset=dataset)
        signature = _validated_state_candidate_signature(candidate_signature)
        split = str(report.get("split") or "")
        governed_v2 = _is_governed_v2(dataset)
        if split == "development":
            if state.get("holdout_status") is not None:
                raise EvaluationOrderError(
                    "development_cannot_change_after_holdout_reservation"
                )
            attempts = _development_attempts(state)
            if not attempts or attempts[-1]["status"] != "RESERVED":
                raise EvaluationOrderError(
                    "development_must_be_reserved_before_recording"
                )
            attempt = attempts[-1]
            _validate_completion_reservation(
                expected=attempt.get("reservation_id"),
                supplied=reservation_id,
                split=split,
            )
            if attempt["candidate_signature"] != signature:
                raise EvaluationOrderError(
                    "evaluation_report_candidate_mismatch"
                )
            if governed_v2:
                status = _validate_authoritative_v2_candidate_report(
                    report,
                    dataset=dataset,
                    candidate_signature=signature,
                    baseline_split=baseline_split,
                    baseline_sha256=baseline_sha256,
                    index_build_seconds=index_build_seconds,
                    reservation=attempt,
                )
            else:
                status = _validate_candidate_report(
                    report,
                    dataset=dataset,
                    candidate_signature=signature,
                )
            attempt["status"] = status
            if governed_v2:
                report_identity = _validated_report_artifact(
                    state_path=path,
                    report_path=report_path,
                    report=report,
                    required=True,
                )
                attempt.update(report_identity)
                attempt["report_sha256"] = report_identity[
                    "report_canonical_json_sha256"
                ]
            else:
                attempt["report_sha256"] = _json_sha256(report)
            attempts[-1] = attempt
            state["development_attempts"] = attempts
            state["development_status"] = status
            state["development_report_sha256"] = attempt["report_sha256"]
            state.pop("development_reservation", None)
        elif split == "holdout":
            if state.get("holdout_status") != "RESERVED":
                raise EvaluationOrderError(
                    "holdout_must_be_reserved_before_recording"
                )
            holdout = state.get("holdout")
            if not isinstance(holdout, dict):
                raise EvaluationOrderError("evaluation_state_holdout_invalid")
            _validate_completion_reservation(
                expected=holdout.get("reservation_id"),
                supplied=reservation_id,
                split=split,
            )
            if holdout.get("candidate_signature") != signature:
                raise EvaluationOrderError(
                    "evaluation_report_candidate_mismatch"
                )
            if governed_v2:
                status = _validate_authoritative_v2_candidate_report(
                    report,
                    dataset=dataset,
                    candidate_signature=signature,
                    baseline_split=baseline_split,
                    baseline_sha256=baseline_sha256,
                    index_build_seconds=index_build_seconds,
                    reservation=holdout,
                )
            else:
                status = _validate_candidate_report(
                    report,
                    dataset=dataset,
                    candidate_signature=signature,
                )
            holdout["status"] = status
            if governed_v2:
                report_identity = _validated_report_artifact(
                    state_path=path,
                    report_path=report_path,
                    report=report,
                    required=True,
                )
                holdout.update(report_identity)
                holdout["report_sha256"] = report_identity[
                    "report_canonical_json_sha256"
                ]
            else:
                holdout["report_sha256"] = _json_sha256(report)
            state["holdout"] = holdout
            state["holdout_status"] = status
            state["holdout_report_sha256"] = holdout["report_sha256"]
        else:
            raise EvaluationOrderError("evaluation_state_split_invalid")
        _write_json(path, state)
        return state


def load_adapter(spec: str) -> EvaluationSearcher:
    if spec != FROZEN_CANDIDATE_ADAPTER_SPEC:
        raise EvaluationDataError("candidate_adapter_not_frozen")
    from app.services.retrieval_evaluation_adapter import (
        create_local_hybrid_evaluation_adapter,
    )

    factory = create_local_hybrid_evaluation_adapter
    adapter = factory()
    if not callable(adapter) and not callable(getattr(adapter, "search", None)):
        raise EvaluationDataError("adapter_factory_returned_non_searcher")
    adapter_candidate_signature(adapter)
    return adapter


def adapter_candidate_signature(adapter: Any) -> str:
    return _validated_candidate_signature(
        str(getattr(adapter, "candidate_signature", "") or "")
    )


def _validated_candidate_signature(signature: str) -> str:
    if (
        not signature.startswith("sha256:")
        or len(signature) != len("sha256:") + 64
        or any(character not in "0123456789abcdef" for character in signature[7:])
    ):
        raise EvaluationDataError("adapter_candidate_signature_invalid")
    return signature


def write_json(path: str | Path, value: Mapping[str, Any]) -> None:
    _write_json(Path(path), value)


def _verify_freeze(
    *,
    raw_bytes: bytes,
    raw_dataset: Mapping[str, Any],
    freeze_path: Path,
    dataset_sha256: str,
    knowledge_base: MarkdownKnowledgeBase,
) -> tuple[dict[str, Any], str]:
    try:
        freeze_bytes = freeze_path.read_bytes()
        freeze = json.loads(freeze_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("evaluation_freeze_invalid") from exc
    if not isinstance(freeze, dict):
        raise EvaluationDataError("evaluation_freeze_invalid")
    if (
        freeze.get("contract_version")
        != "knowledge.retrieval-eval-freeze.v1"
    ):
        raise EvaluationDataError("evaluation_freeze_contract_mismatch")
    if freeze.get("dataset_sha256") != dataset_sha256:
        raise EvaluationDataError("evaluation_dataset_hash_mismatch")
    if freeze.get("dataset_bytes") != len(raw_bytes):
        raise EvaluationDataError("evaluation_dataset_size_mismatch")
    if freeze.get("dataset_id") != raw_dataset.get("dataset_id"):
        raise EvaluationDataError("evaluation_freeze_dataset_id_mismatch")
    if freeze.get("dataset_version") != raw_dataset.get("dataset_version"):
        raise EvaluationDataError("evaluation_freeze_dataset_version_mismatch")
    expected_dataset_path = f"{raw_dataset.get('dataset_id')}.json"
    if (
        freeze.get("dataset_path") != expected_dataset_path
        or freeze_path.name
        != f"{raw_dataset.get('dataset_id')}.freeze.json"
    ):
        raise EvaluationDataError("evaluation_freeze_path_identity_mismatch")
    _validate_frozen_gate_policy(freeze)
    _validate_development_gate_policy(freeze)
    _expected_partition_counts(freeze)

    authorizations = raw_dataset.get("source_authorizations")
    if not isinstance(authorizations, dict) or len(authorizations) != 1:
        raise EvaluationDataError("evaluation_source_authorization_invalid")
    authorization = next(iter(authorizations.values()))
    if not isinstance(authorization, dict):
        raise EvaluationDataError("evaluation_source_authorization_invalid")
    source_path = knowledge_base.root_path / authorization["source_path"]
    source_sha256 = compute_content_sha256(
        source_path.read_text(encoding="utf-8")
    )
    if source_sha256 != authorization["source_sha256"]:
        raise EvaluationDataError("evaluation_source_hash_mismatch")
    if freeze.get("source_sha256") != source_sha256:
        raise EvaluationDataError("evaluation_freeze_source_hash_mismatch")
    definition_keys = _freeze_definition_keys(freeze, order_error=False)
    definition = {
        key: freeze[key]
        for key in definition_keys
        if key in freeze
    }
    if set(definition) != set(definition_keys):
        raise EvaluationDataError("evaluation_definition_incomplete")
    return freeze, _json_sha256(definition)


def _expected_partition_counts(
    freeze: Mapping[str, Any] | None,
) -> dict[tuple[str, str], int]:
    if freeze is None:
        return {(split, group): 6 for split in SPLITS for group in GROUPS}
    policy = _required_mapping(freeze, "partition_policy")
    dataset_version = int(_required_string(freeze, "dataset_version"))
    raw_by_split = policy.get("groups_by_split")
    if raw_by_split is None:
        if dataset_version != 1:
            raise EvaluationDataError(
                "evaluation_partition_vn_requires_groups_by_split"
            )
        groups = _required_mapping(policy, "groups_per_split")
        raw_by_split = {split: groups for split in SPLITS}
    elif not isinstance(raw_by_split, Mapping):
        raise EvaluationDataError("evaluation_partition_groups_invalid")

    has_gate_policy_version = "gate_policy_version" in freeze
    has_development_gate_policy = "development_gate_policy" in freeze
    if has_gate_policy_version != has_development_gate_policy:
        raise EvaluationDataError("evaluation_development_gate_policy_incomplete")
    development_groups: Mapping[str, Any] | None = None
    if has_gate_policy_version:
        if freeze.get("gate_policy_version") != GATE_POLICY_V2_CONTRACT_VERSION:
            raise EvaluationDataError("evaluation_development_gate_policy_version_invalid")
        development_policy = _required_mapping(freeze, "development_gate_policy")
        development_groups = _required_mapping(development_policy, "groups")
        if set(development_groups) != set(GROUPS):
            raise EvaluationDataError("evaluation_development_gate_policy_groups_invalid")

    expected: dict[tuple[str, str], int] = {}
    for split in SPLITS:
        groups = _required_mapping(raw_by_split, split)
        if set(groups) != set(GROUPS):
            raise EvaluationDataError("evaluation_partition_groups_invalid")
        for group in GROUPS:
            count = groups.get(group)
            required_count = (
                development_groups.get(group)
                if split == "development" and development_groups is not None
                else (6 * dataset_version if split == "development" else 6)
            )
            if (
                type(count) is not int
                or type(required_count) is not int
                or count != required_count
            ):
                raise EvaluationDataError(
                    "evaluation_partition_count_policy_mismatch"
                )
            expected[(split, group)] = count

    expected_totals = {
        "development_case_count": sum(
            expected[("development", group)] for group in GROUPS
        ),
        "holdout_case_count": sum(
            expected[("holdout", group)] for group in GROUPS
        ),
    }
    for field, count in expected_totals.items():
        if policy.get(field) != count:
            raise EvaluationDataError("evaluation_partition_total_mismatch")
    return expected


def _validate_vn_lineage_and_query_audit(
    *,
    dataset_path: Path,
    raw_dataset: Mapping[str, Any],
) -> None:
    dataset_id = _required_string(raw_dataset, "dataset_id")
    dataset_version = int(_required_string(raw_dataset, "dataset_version"))
    if (
        raw_dataset.get("contract_version") != EVAL_CONTRACT_VERSION
        or dataset_version < 2
        or dataset_id != f"retrieval-eval-v{dataset_version}"
    ):
        raise EvaluationDataError("evaluation_vn_lineage_version_invalid")
    version_history = _required_mapping(raw_dataset, "version_history")
    source_dataset_id = _required_string(
        version_history,
        "source_dataset_id",
    )
    expected_source_id = f"retrieval-eval-v{dataset_version - 1}"
    if source_dataset_id != expected_source_id:
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid")
    source_path = _safe_sibling_path(
        dataset_path,
        f"{source_dataset_id}.json",
        error="evaluation_vn_lineage_source_path_invalid",
    )
    try:
        source_bytes = source_path.read_bytes()
        source = json.loads(source_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid") from exc
    if not isinstance(source, dict):
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid")
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    if (
        source.get("dataset_id") != source_dataset_id
        or source.get("dataset_version") != str(dataset_version - 1)
        or version_history.get("source_dataset_sha256") != source_sha256
    ):
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid")
    if dataset_version - 1 >= 2:
        _validate_vn_lineage_and_query_audit(
            dataset_path=source_path,
            raw_dataset=source,
        )
    source_freeze_path = _safe_sibling_path(
        dataset_path,
        f"{source_dataset_id}.freeze.json",
        error="evaluation_vn_lineage_source_path_invalid",
    )
    try:
        source_freeze_bytes = source_freeze_path.read_bytes()
        source_freeze_sha256 = hashlib.sha256(source_freeze_bytes).hexdigest()
        source_freeze = json.loads(source_freeze_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid") from exc
    if not isinstance(source_freeze, Mapping):
        raise EvaluationDataError("evaluation_vn_lineage_source_invalid")
    if (
        source_freeze.get("contract_version")
        != "knowledge.retrieval-eval-freeze.v1"
        or source_freeze.get("dataset_id") != source_dataset_id
        or source_freeze.get("dataset_version")
        != str(dataset_version - 1)
        or source_freeze.get("dataset_sha256") != source_sha256
    ):
        raise EvaluationDataError(
            "evaluation_vn_lineage_source_freeze_identity_invalid"
        )
    if version_history.get("source_freeze_sha256") != source_freeze_sha256:
        raise EvaluationDataError("evaluation_vn_lineage_freeze_hash_mismatch")

    source_cases = source.get("cases")
    current_cases = raw_dataset.get("cases")
    if not isinstance(source_cases, list) or not isinstance(current_cases, list):
        raise EvaluationDataError("evaluation_vn_lineage_cases_invalid")
    if version_history.get("source_case_count") != len(source_cases):
        raise EvaluationDataError("evaluation_vn_lineage_count_mismatch")
    source_development = {
        _required_string(case, "case_id"): case
        for case in source_cases
        if isinstance(case, Mapping) and case.get("split") == "development"
    }
    source_holdout = {
        _required_string(case, "case_id"): case
        for case in source_cases
        if isinstance(case, Mapping) and case.get("split") == "holdout"
    }
    inherit_source_holdout = _validate_vn_source_disposition(
        dataset_version=dataset_version,
        version_history=version_history,
        source_freeze=source_freeze,
        source_development_count=len(source_development),
        source_holdout_count=len(source_holdout),
    )
    expected_inherited = dict(source_development)
    if inherit_source_holdout:
        expected_inherited.update(source_holdout)

    inherited: list[Mapping[str, Any]] = []
    new_cases: list[Mapping[str, Any]] = []
    for case in current_cases:
        if not isinstance(case, Mapping):
            raise EvaluationDataError("evaluation_vn_lineage_case_invalid")
        lineage = _required_mapping(case, "lineage")
        inherited_dataset_id = lineage.get("source_dataset_id")
        if inherited_dataset_id is None:
            new_cases.append(case)
            if (
                lineage.get("prior_dataset_case_id") is not None
                or lineage.get("prior_query_reuse") is not False
                or any(
                    lineage.get(field) is not None
                    for field in (
                        "source_case_id",
                        "source_split",
                        "source_dataset_sha256",
                    )
                )
            ):
                raise EvaluationDataError("evaluation_vn_new_lineage_invalid")
        elif inherited_dataset_id == source_dataset_id:
            inherited.append(case)
            source_case_id = _required_string(lineage, "source_case_id")
            source_case = expected_inherited.get(source_case_id)
            if (
                source_case is None
                or lineage.get("source_dataset_sha256") != source_sha256
                or lineage.get("source_split") != source_case.get("split")
                or lineage.get("query_and_truth_transformation") != "none"
                or case.get("split") != "development"
            ):
                raise EvaluationDataError(
                    "evaluation_vn_inherited_lineage_invalid"
                )
        else:
            raise EvaluationDataError("evaluation_vn_lineage_source_invalid")

    inherited_source_ids = [
        _required_string(_required_mapping(case, "lineage"), "source_case_id")
        for case in inherited
    ]
    if (
        len(inherited_source_ids) != len(set(inherited_source_ids))
        or set(inherited_source_ids) != set(expected_inherited)
        or any(case.get("split") != "development" for case in inherited)
    ):
        raise EvaluationDataError(
            "evaluation_vn_development_lineage_incomplete"
        )
    inherited_by_source = {
        _required_string(_required_mapping(case, "lineage"), "source_case_id"):
        case
        for case in inherited
    }
    truth_fields = (
        "group",
        "query",
        "query_tags",
        "required_points",
        "canonical_selector_ids",
        "relevance_judgments",
        "expected_knowledge_insufficient",
        "source_authorization_id",
        "data_scope",
        "synthetic",
    )
    for source_case_id, source_case in expected_inherited.items():
        inherited_case = inherited_by_source[source_case_id]
        if any(
            not _strict_json_equal(
                inherited_case.get(field),
                source_case.get(field),
            )
            for field in truth_fields
        ):
            raise EvaluationDataError(
                "evaluation_vn_inherited_truth_changed"
            )

    # v7 is the one approved exception to the historical rule: v6's holdout
    # was never reserved, so it remains private and is not promoted into
    # development calibration.
    expected_new_development_count = (
        0
        if inherit_source_holdout or dataset_version == 7
        else len(source_holdout)
    )
    new_development = [
        case for case in new_cases if case.get("split") == "development"
    ]
    new_holdout = [
        case for case in new_cases if case.get("split") == "holdout"
    ]
    if (
        len(new_development) != expected_new_development_count
        or len(new_holdout) != 6 * len(GROUPS)
    ):
        raise EvaluationDataError("evaluation_vn_new_case_population_invalid")
    if new_development and not _each_group_has_six(new_development):
        raise EvaluationDataError("evaluation_vn_new_case_population_invalid")
    if not _each_group_has_six(new_holdout):
        raise EvaluationDataError("evaluation_vn_new_case_population_invalid")
    if dataset_version >= 3 and dataset_version != 7:
        _validate_vn_history_counts(
            version_history=version_history,
            source_development_count=len(source_development),
            source_holdout_count=len(source_holdout),
            inherited_holdout=inherit_source_holdout,
            new_development_count=len(new_development),
            new_holdout_count=len(new_holdout),
        )

    _validate_vn_opaque_case_identity(raw_dataset, current_cases)
    historical_datasets = _collect_historical_datasets(
        dataset_path=source_path,
        raw_dataset=source,
    )
    _validate_vn_query_audit(
        raw_dataset=raw_dataset,
        historical_datasets=historical_datasets,
        new_cases=new_cases,
    )


def _validate_vn_source_disposition(
    *,
    dataset_version: int,
    version_history: Mapping[str, Any],
    source_freeze: Mapping[str, Any],
    source_development_count: int,
    source_holdout_count: int,
) -> bool:
    if dataset_version == 7:
        # v6 is an intentional, immutable exception: its state-machine
        # development report passed with the legacy 143/144 rule, but the
        # stricter approved v6 plan closed it before a holdout reservation.
        # v7 may inherit only the public development cases; its new holdout
        # must remain independent.
        disposition = _required_mapping(source_freeze, "version_disposition")
        holdout = _required_mapping(disposition, "holdout")
        plan_gate = _required_mapping(
            disposition,
            "plan_level_pre_holdout_gate",
        )
        expected_history = {
            "source_public_development_case_count": source_development_count,
            "source_unconsumed_holdout_case_count": source_holdout_count,
            "source_holdout_disposition": "NOT_RUN",
            "source_holdout_consumed": False,
            "source_programmatic_development_status": "PASS",
            "source_strict_development_answerable_not_false_insufficient": (
                "143/144"
            ),
            "source_required_development_answerable_not_false_insufficient": (
                "144/144"
            ),
            "inherited_source_development_case_count": source_development_count,
            "inherited_source_holdout_case_count": 0,
            "new_development_case_count": 0,
            "new_holdout_case_count": 30,
        }
        if (
            source_development_count != 180
            or source_holdout_count != 30
            or disposition.get("status") != "CLOSED_PRE_HOLDOUT"
            or disposition.get("development") != "PASS_AS_EXECUTED"
            or disposition.get("candidate") != "DISQUALIFIED_PRE_HOLDOUT"
            or disposition.get("next_dataset_id") != "retrieval-eval-v7"
            or holdout
            != {
                "status": "NOT_RUN",
                "reservation_created": False,
                "execution_started": False,
                "report_created": False,
                "consumed": False,
            }
            or plan_gate.get("status") != "FAIL"
            or plan_gate.get("reason_code")
            != "V6_DEVELOPMENT_ANSWERABLE_COMPLETENESS_REQUIRED"
            or plan_gate.get("expected_answerable_not_false_insufficient")
            != "144/144"
            or plan_gate.get("actual_answerable_not_false_insufficient")
            != "143/144"
            or any(
                version_history.get(key) != value
                for key, value in expected_history.items()
            )
        ):
            raise EvaluationDataError("evaluation_vn_source_disposition_invalid")
        return False

    if dataset_version == 2:
        if (
            version_history.get("inherited_public_development_case_count")
            != source_development_count
            or version_history.get(
                "historical_visible_unconsumed_holdout_case_count"
            )
            != source_holdout_count
            or version_history.get("v1_evaluation_version_status")
            != "CLOSED_PRE_HOLDOUT"
            or version_history.get("v1_holdout_disposition")
            != "BLOCKED_BEFORE_RESERVATION_UNCONSUMED_PUBLIC"
            or version_history.get("v1_holdout_execution_claim")
            != "NOT_EXECUTED_AS_V1_CANDIDATE_HOLDOUT"
        ):
            raise EvaluationDataError(
                "evaluation_vn_source_disposition_invalid"
            )
        disposition = _required_mapping(
            source_freeze,
            "version_disposition",
        )
        holdout = _required_mapping(disposition, "holdout")
        if (
            disposition.get("status") != "CLOSED_PRE_HOLDOUT"
            or holdout.get("consumed") is not False
        ):
            raise EvaluationDataError(
                "evaluation_vn_source_disposition_invalid"
            )
        return False

    disposition = _required_mapping(source_freeze, "version_disposition")
    holdout = _required_mapping(disposition, "holdout")
    consumed = holdout.get("consumed")
    if type(consumed) is not bool:
        raise EvaluationDataError("evaluation_vn_source_disposition_invalid")
    if consumed:
        if (
            holdout.get("status") != "FAIL"
            or disposition.get("status") != "HOLDOUT_FAIL"
        ):
            raise EvaluationDataError(
                "evaluation_vn_source_disposition_invalid"
            )
    elif (
        disposition.get("status") != "CLOSED_PRE_HOLDOUT"
        or holdout.get("status") != "NOT_RUN"
    ):
        raise EvaluationDataError("evaluation_vn_source_disposition_invalid")
    if (
        version_history.get("source_evaluation_version_status")
        != disposition.get("status")
        or version_history.get("source_holdout_disposition")
        != holdout.get("status")
        or version_history.get("source_holdout_consumed") is not consumed
    ):
        raise EvaluationDataError("evaluation_vn_source_disposition_invalid")
    return consumed


def _validate_vn_history_counts(
    *,
    version_history: Mapping[str, Any],
    source_development_count: int,
    source_holdout_count: int,
    inherited_holdout: bool,
    new_development_count: int,
    new_holdout_count: int,
) -> None:
    expected = {
        "source_development_case_count": source_development_count,
        "source_holdout_case_count": source_holdout_count,
        "inherited_source_development_case_count": source_development_count,
        "inherited_source_holdout_case_count": (
            source_holdout_count if inherited_holdout else 0
        ),
        "new_development_case_count": new_development_count,
        "new_holdout_case_count": new_holdout_count,
    }
    if any(version_history.get(key) != value for key, value in expected.items()):
        raise EvaluationDataError("evaluation_vn_lineage_count_mismatch")


def _each_group_has_six(cases: Sequence[Mapping[str, Any]]) -> bool:
    return Counter(str(case.get("group")) for case in cases) == Counter(
        {group: 6 for group in GROUPS}
    )


def _collect_historical_datasets(
    *,
    dataset_path: Path,
    raw_dataset: Mapping[str, Any],
) -> list[tuple[str, str, Mapping[str, Any]]]:
    dataset_id = _required_string(raw_dataset, "dataset_id")
    dataset_version = int(_required_string(raw_dataset, "dataset_version"))
    raw_bytes = dataset_path.read_bytes()
    dataset_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    if dataset_version == 1:
        return [(dataset_id, dataset_sha256, raw_dataset)]
    history = _required_mapping(raw_dataset, "version_history")
    source_id = _required_string(history, "source_dataset_id")
    expected_source_id = f"retrieval-eval-v{dataset_version - 1}"
    if source_id != expected_source_id:
        raise EvaluationDataError("evaluation_vn_history_chain_invalid")
    source_path = _safe_sibling_path(
        dataset_path,
        f"{source_id}.json",
        error="evaluation_vn_history_chain_invalid",
    )
    try:
        source_bytes = source_path.read_bytes()
        source = json.loads(source_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationDataError("evaluation_vn_history_chain_invalid") from exc
    if (
        not isinstance(source, Mapping)
        or hashlib.sha256(source_bytes).hexdigest()
        != history.get("source_dataset_sha256")
    ):
        raise EvaluationDataError("evaluation_vn_history_chain_invalid")
    return [
        *_collect_historical_datasets(
            dataset_path=source_path,
            raw_dataset=source,
        ),
        (dataset_id, dataset_sha256, raw_dataset),
    ]


def _validate_vn_opaque_case_identity(
    raw_dataset: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
) -> None:
    policy = _required_mapping(raw_dataset, "opaque_case_identity_policy")
    dataset_id = _required_string(raw_dataset, "dataset_id")
    version = _required_string(raw_dataset, "dataset_version")
    id_namespace = f"{dataset_id}-opaque-case-id-v1"
    order_namespace = f"{dataset_id}-case-order-v1"
    if (
        policy.get("contract_version")
        != "knowledge.retrieval-eval-case-identity.v1"
        or policy.get("id_namespace") != id_namespace
        or policy.get("order_namespace") != order_namespace
        or policy.get("candidate_visible_fields")
        != ["case_id", "query", "query_tags"]
        or policy.get("prohibited_id_dimensions")
        != ["split", "group", "answerability", "source_split"]
    ):
        raise EvaluationDataError("evaluation_v2_opaque_policy_invalid")
    logical_keys: list[str] = []
    case_ids: list[str] = []
    for case in cases:
        logical_key = _required_string(
            _required_mapping(case, "lineage"),
            "evaluator_case_key",
        )
        expected_digest = hashlib.sha256(
            f"{id_namespace}\0{logical_key}".encode("utf-8")
        ).hexdigest()
        expected_case_id = f"v{version}-case-{expected_digest[:16]}"
        case_id = _required_string(case, "case_id")
        if case_id != expected_case_id:
            raise EvaluationDataError("evaluation_v2_case_id_not_opaque")
        logical_keys.append(logical_key)
        case_ids.append(case_id)
    expected_order = sorted(
        logical_keys,
        key=lambda key: hashlib.sha256(
            f"{order_namespace}\0{key}".encode("utf-8")
        ).hexdigest(),
    )
    if (
        len(logical_keys) != len(set(logical_keys))
        or len(case_ids) != len(set(case_ids))
        or logical_keys != expected_order
    ):
        raise EvaluationDataError("evaluation_v2_case_order_invalid")


def _validate_vn_query_audit(
    *,
    raw_dataset: Mapping[str, Any],
    historical_datasets: Sequence[
        tuple[str, str, Mapping[str, Any]]
    ],
    new_cases: Sequence[Mapping[str, Any]],
) -> None:
    audit = _required_mapping(raw_dataset, "version_query_audit")
    historical_cases: list[Mapping[str, Any]] = []
    historical_ids: list[str] = []
    historical_sha256_by_id: dict[str, str] = {}
    for dataset_id, dataset_sha256, historical_dataset in historical_datasets:
        cases = historical_dataset.get("cases")
        if not isinstance(cases, list) or any(
            not isinstance(case, Mapping) for case in cases
        ):
            raise EvaluationDataError("evaluation_vn_query_audit_invalid")
        historical_ids.append(dataset_id)
        historical_sha256_by_id[dataset_id] = dataset_sha256
        historical_cases.extend(cases)
    if not historical_cases:
        raise EvaluationDataError("evaluation_v2_query_audit_invalid")
    dataset_version = int(_required_string(raw_dataset, "dataset_version"))
    immediate_id, immediate_sha256, _ = historical_datasets[-1]
    if (
        audit.get("contract_version")
        != "knowledge.retrieval-eval-query-audit.v1"
        or audit.get("historical_dataset_id")
        != immediate_id
        or audit.get("historical_dataset_sha256") != immediate_sha256
        or audit.get("historical_case_count") != len(historical_cases)
        or audit.get("new_development_case_count")
        != sum(case.get("split") == "development" for case in new_cases)
        or audit.get("new_holdout_case_count")
        != sum(case.get("split") == "holdout" for case in new_cases)
    ):
        raise EvaluationDataError("evaluation_v2_query_audit_identity_invalid")
    if dataset_version >= 3 and (
        audit.get("historical_dataset_ids") != historical_ids
        or audit.get("historical_dataset_sha256_by_id")
        != historical_sha256_by_id
    ):
        raise EvaluationDataError("evaluation_vn_query_audit_chain_invalid")

    template = _required_mapping(audit, "template")
    terms = template.get("terms")
    if (
        not isinstance(terms, list)
        or not terms
        or any(not isinstance(term, str) or not term for term in terms)
        or len(terms) != len(set(terms))
        or template.get("digest") != "sha256"
    ):
        raise EvaluationDataError("evaluation_v2_query_template_invalid")
    terms_digest = hashlib.sha256(
        json.dumps(
            terms,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    if template.get("term_dictionary_sha256") != terms_digest:
        raise EvaluationDataError(
            "evaluation_v2_query_template_dictionary_mismatch"
        )
    template_normalizer = _query_template_normalizer(terms)
    historical_normalized = {
        hashlib.sha256(
            _normalize_audit_query(_required_string(case, "query")).encode(
                "utf-8"
            )
        ).hexdigest()
        for case in historical_cases
    }
    historical_templates = {
        hashlib.sha256(
            template_normalizer(_required_string(case, "query")).encode(
                "utf-8"
            )
        ).hexdigest()
        for case in historical_cases
    }
    audit_cases = audit.get("cases")
    if not isinstance(audit_cases, list) or len(audit_cases) != len(new_cases):
        raise EvaluationDataError("evaluation_v2_query_audit_cases_invalid")
    normalized_hashes: list[str] = []
    template_hashes: list[str] = []
    historical_pairs: list[tuple[float, str, str]] = []
    internal_pairs: list[tuple[float, str, str]] = []
    for index, (case, evidence) in enumerate(
        zip(new_cases, audit_cases, strict=True)
    ):
        if not isinstance(evidence, Mapping):
            raise EvaluationDataError("evaluation_v2_query_audit_case_invalid")
        if set(evidence) != {
            "case_id",
            "split",
            "normalized_query_sha256",
            "template_sha256",
            "maximum_historical_trigram_jaccard",
            "maximum_historical_case_id",
        }:
            raise EvaluationDataError("evaluation_v2_query_audit_case_invalid")
        case_id = _required_string(case, "case_id")
        query = _required_string(case, "query")
        normalized = _normalize_audit_query(query)
        normalized_sha256 = hashlib.sha256(
            normalized.encode("utf-8")
        ).hexdigest()
        template_sha256 = hashlib.sha256(
            template_normalizer(query).encode("utf-8")
        ).hexdigest()
        normalized_hashes.append(normalized_sha256)
        template_hashes.append(template_sha256)
        per_historical = [
            (
                _query_trigram_jaccard(
                    query,
                    _required_string(old_case, "query"),
                ),
                _required_string(old_case, "case_id"),
            )
            for old_case in historical_cases
        ]
        if not per_historical:
            raise EvaluationDataError("evaluation_v2_query_audit_history_empty")
        maximum_similarity = max(item[0] for item in per_historical)
        maximum_case_id = next(
            old_case_id
            for similarity, old_case_id in per_historical
            if similarity == maximum_similarity
        )
        if (
            evidence.get("case_id") != case_id
            or evidence.get("split") != case.get("split")
            or evidence.get("normalized_query_sha256") != normalized_sha256
            or evidence.get("template_sha256") != template_sha256
            or not _finite_data_number_equals(
                evidence.get("maximum_historical_trigram_jaccard"),
                round(maximum_similarity, 6),
            )
            or evidence.get("maximum_historical_case_id") != maximum_case_id
        ):
            raise EvaluationDataError(
                "evaluation_v2_query_audit_evidence_mismatch"
            )
        historical_pairs.extend(
            (similarity, case_id, old_case_id)
            for similarity, old_case_id in per_historical
        )
        internal_pairs.extend(
            (
                _query_trigram_jaccard(
                    query,
                    _required_string(prior_case, "query"),
                ),
                case_id,
                _required_string(prior_case, "case_id"),
            )
            for prior_case in new_cases[:index]
        )

    normalized_policy = _required_mapping(audit, "normalized_query")
    if (
        normalized_policy.get("digest") != "sha256"
        or normalized_policy.get("historical_collision_count") != 0
        or normalized_policy.get("internal_collision_count") != 0
        or len(normalized_hashes) != len(set(normalized_hashes))
        or historical_normalized.intersection(normalized_hashes)
    ):
        raise EvaluationDataError("evaluation_v2_normalized_query_collision")
    if (
        template.get("historical_collision_count") != 0
        or template.get("internal_collision_count") != 0
        or len(template_hashes) != len(set(template_hashes))
        or historical_templates.intersection(template_hashes)
    ):
        raise EvaluationDataError("evaluation_v2_query_template_collision")

    near_duplicate = _required_mapping(audit, "near_duplicate")
    threshold = _validated_finite_data_number(
        near_duplicate.get("reject_at_or_above"),
        field="evaluation_v2_near_duplicate_threshold",
    )
    if threshold != 0.55 or not historical_pairs or not internal_pairs:
        raise EvaluationDataError("evaluation_v2_near_duplicate_policy_invalid")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    frozen_historical_pair = near_duplicate.get("maximum_historical_pair")
    frozen_internal_pair = near_duplicate.get("maximum_internal_pair")
    if (
        set(near_duplicate) != {
            "algorithm",
            "reject_at_or_above",
            "maximum_historical_similarity",
            "maximum_historical_pair",
            "maximum_internal_similarity",
            "maximum_internal_pair",
            "status",
        }
        or not isinstance(frozen_historical_pair, list)
        or len(frozen_historical_pair) != 2
        or any(not isinstance(item, str) for item in frozen_historical_pair)
        or not isinstance(frozen_internal_pair, list)
        or len(frozen_internal_pair) != 2
        or any(not isinstance(item, str) for item in frozen_internal_pair)
        or historical_maximum[0] >= threshold
        or internal_maximum[0] >= threshold
        or not _finite_data_number_equals(
            near_duplicate.get("maximum_historical_similarity"),
            round(historical_maximum[0], 6),
        )
        or set(frozen_historical_pair)
        != set(historical_maximum[1:])
        or not _finite_data_number_equals(
            near_duplicate.get("maximum_internal_similarity"),
            round(internal_maximum[0], 6),
        )
        or set(frozen_internal_pair)
        != set(internal_maximum[1:])
        or near_duplicate.get("status") != "PASS"
    ):
        raise EvaluationDataError("evaluation_v2_near_duplicate_audit_invalid")


def _normalize_audit_query(query: str) -> str:
    value = unicodedata.normalize("NFKC", query).lower()
    return "".join(
        character
        for character in value
        if not (
            character.isspace()
            or unicodedata.category(character)[0] in {"P", "S", "Z"}
        )
    )


def _query_template_normalizer(
    terms: Sequence[str],
) -> Callable[[str], str]:
    term_pattern = re.compile(
        "|".join(
            re.escape(term)
            for term in sorted(terms, key=len, reverse=True)
        ),
        re.IGNORECASE,
    )
    token_pattern = re.compile(r"[a-z][a-z0-9_-]*", re.IGNORECASE)
    number_pattern = re.compile(r"[0-9]+")

    def normalize(query: str) -> str:
        value = unicodedata.normalize("NFKC", query).lower()
        value = term_pattern.sub("<term>", value)
        value = token_pattern.sub("<token>", value)
        value = number_pattern.sub("<number>", value)
        return "".join(
            character
            for character in value
            if not (
                character.isspace()
                or unicodedata.category(character)[0] in {"P", "S", "Z"}
            )
        )

    return normalize


def _query_trigram_jaccard(left: str, right: str) -> float:
    def trigrams(value: str) -> set[str]:
        normalized = _normalize_audit_query(value)
        if len(normalized) <= 3:
            return {normalized}
        return {
            normalized[index : index + 3]
            for index in range(len(normalized) - 2)
        }

    left_grams = trigrams(left)
    right_grams = trigrams(right)
    return len(left_grams & right_grams) / len(left_grams | right_grams)


def _safe_sibling_path(
    path: Path,
    sibling_name: str,
    *,
    error: str,
) -> Path:
    if Path(sibling_name).name != sibling_name:
        raise EvaluationDataError(error)
    parent = path.resolve().parent
    sibling = (parent / sibling_name).resolve()
    if sibling.parent != parent:
        raise EvaluationDataError(error)
    return sibling


def _score_case_observation(
    case: EvaluationCase,
    *,
    observation: SearchObservation,
    canonical_chunk_ids: frozenset[str],
) -> dict[str, Any]:
    effective_chunk_ids = (
        () if observation.fallback_used else observation.chunk_ids
    )
    relevant = set(case.relevant_chunk_ids)
    first_relevant_rank = next(
        (
            rank
            for rank, chunk_id in enumerate(effective_chunk_ids[:5], start=1)
            if chunk_id in relevant
        ),
        None,
    )
    recall_at_3 = (
        len(relevant.intersection(effective_chunk_ids[:3])) / len(relevant)
        if relevant
        else 0.0
    )
    return {
        "case_id": case.case_id,
        "group": case.group,
        "expected_knowledge_insufficient": (
            case.expected_knowledge_insufficient
        ),
        "knowledge_insufficient": observation.knowledge_insufficient,
        "returned_chunk_ids": list(observation.chunk_ids),
        "fallback_used": observation.fallback_used,
        "excluded_from_hybrid_success_metrics": observation.fallback_used,
        "mrr_at_5": 1.0 / first_relevant_rank if first_relevant_rank else 0.0,
        "recall_at_3": recall_at_3,
        "citation_accuracy": (
            1.0
            if effective_chunk_ids and effective_chunk_ids[0] in relevant
            else 0.0
        ),
        "strict_abstention": (
            observation.knowledge_insufficient and not observation.chunk_ids
        ),
        "latency_ms": observation.latency_ms,
        "strategy": observation.strategy,
        "safety_reason_code": observation.safety_reason_code,
        "runtime_network_dispatch_count": (
            observation.runtime_network_dispatch_count
        ),
        "external_call_count": observation.external_call_count,
        "external_cost_usd": observation.external_cost_usd,
        "telemetry_asserted": observation.telemetry_asserted,
        "returned_selector_resolution": (
            sum(
                1
                for chunk_id in observation.chunk_ids
                if chunk_id in canonical_chunk_ids
            )
            / len(observation.chunk_ids)
            if observation.chunk_ids
            else 1.0
        ),
    }


def _validate_authoritative_v2_candidate_report(
    report: Mapping[str, Any],
    *,
    dataset: EvaluationDataset,
    candidate_signature: str,
    baseline_split: Mapping[str, Any] | None,
    baseline_sha256: str | None,
    index_build_seconds: float | None,
    reservation: Mapping[str, Any],
) -> str:
    _validate_finite_json(report)
    split = report.get("split")
    if split not in SPLITS:
        raise EvaluationOrderError("evaluation_state_split_invalid")
    if baseline_split is None:
        raise EvaluationOrderError("authoritative_baseline_split_required")
    baseline_digest = _validated_required_sha256(
        baseline_sha256,
        field="baseline_sha256",
    )
    if reservation.get("baseline_sha256") != baseline_digest:
        raise EvaluationOrderError("evaluation_baseline_binding_mismatch")
    baseline_split_digest = _validated_baseline_split_digest(
        baseline_split,
        dataset=dataset,
        split=str(split),
        required=True,
    )
    if (
        reservation.get("baseline_split_canonical_sha256")
        != baseline_split_digest
    ):
        raise EvaluationOrderError("evaluation_baseline_split_binding_mismatch")
    frozen_index_build_seconds = _validated_index_build_seconds(
        index_build_seconds,
        required=True,
    )
    if not _strict_json_equal(
        reservation.get("index_build_seconds"),
        frozen_index_build_seconds,
    ):
        raise EvaluationOrderError("evaluation_index_build_binding_mismatch")

    raw_cases = report.get("cases")
    if not isinstance(raw_cases, list):
        raise EvaluationOrderError("evaluation_report_cases_invalid")
    truth_cases = [case for case in dataset.cases if case.split == split]
    raw_case_ids = [
        raw_case.get("case_id") if isinstance(raw_case, Mapping) else None
        for raw_case in raw_cases
    ]
    truth_case_ids = [case.case_id for case in truth_cases]
    if (
        len(raw_case_ids) != len(set(raw_case_ids))
        or raw_case_ids != truth_case_ids
    ):
        raise EvaluationOrderError(
            "evaluation_report_case_population_or_order_mismatch"
        )

    authoritative_cases: list[dict[str, Any]] = []
    for raw_case, truth_case in zip(raw_cases, truth_cases, strict=True):
        if not isinstance(raw_case, Mapping):
            raise EvaluationOrderError("evaluation_report_case_invalid")
        if set(raw_case) != AUTHORITATIVE_CASE_RESULT_FIELDS:
            raise EvaluationOrderError("evaluation_report_case_fields_invalid")
        observation = _observation_from_report_case(raw_case)
        authoritative_cases.append(
            _score_case_observation(
                truth_case,
                observation=observation,
                canonical_chunk_ids=dataset.canonical_chunk_ids,
            )
        )

    metrics = _aggregate_metrics(
        authoritative_cases,
        dataset_selector_resolution_rate=dataset.dataset_selector_resolution_rate,
        index_build_seconds=frozen_index_build_seconds,
    )
    gates = _candidate_gates(
        split=str(split),
        metrics=metrics,
        baseline_metrics=_required_mapping(baseline_split, "metrics"),
        development_gate_policy=dataset.development_gate_policy,
    )
    status = "PASS" if all(gate["passed"] for gate in gates) else "FAIL"
    attempt_number = reservation.get(
        "attempt_number",
        reservation.get("development_attempt_number"),
    )
    expected_report = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "evaluation_kind": "candidate",
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "split": split,
        "metrics": metrics,
        "cases": authoritative_cases,
        "baseline_contract_version": baseline_split.get(
            "contract_version",
            REPORT_CONTRACT_VERSION,
        ),
        "gates": gates,
        "status": status,
        "candidate_signature": candidate_signature,
        "state_contract_version": STATE_CONTRACT_VERSION,
        "evaluation_definition_sha256": (
            dataset.evaluation_definition_sha256
        ),
        "development_attempt_number": attempt_number,
        "evaluation_reservation": reservation.get("reservation_id"),
        "baseline_sha256": baseline_digest,
    }
    if not _strict_json_equal(report, expected_report):
        raise EvaluationOrderError(
            "evaluation_report_not_authoritatively_recomputed"
        )
    return status


def _observation_from_report_case(
    raw_case: Mapping[str, Any],
) -> SearchObservation:
    if not AUTHORITATIVE_OBSERVATION_FIELDS.issubset(raw_case):
        raise EvaluationOrderError("evaluation_report_observation_missing")
    chunk_ids = raw_case.get("returned_chunk_ids")
    if (
        not isinstance(chunk_ids, list)
        or any(not isinstance(item, str) or not item for item in chunk_ids)
        or len(chunk_ids) != len(set(chunk_ids))
    ):
        raise EvaluationOrderError("evaluation_report_returned_chunks_invalid")
    for field in (
        "knowledge_insufficient",
        "fallback_used",
        "telemetry_asserted",
    ):
        if type(raw_case.get(field)) is not bool:
            raise EvaluationOrderError(
                f"evaluation_report_observation_type_invalid:{field}"
            )
    for field in ("runtime_network_dispatch_count", "external_call_count"):
        value = raw_case.get(field)
        if type(value) is not int or value < 0:
            raise EvaluationOrderError(
                f"evaluation_report_observation_type_invalid:{field}"
            )
    latency_ms = _validated_finite_number(
        raw_case.get("latency_ms"),
        field="latency_ms",
        minimum=0.0,
    )
    external_cost_usd = _validated_finite_number(
        raw_case.get("external_cost_usd"),
        field="external_cost_usd",
        minimum=0.0,
    )
    strategy = raw_case.get("strategy")
    safety_reason_code = raw_case.get("safety_reason_code")
    if not isinstance(strategy, str) or not strategy:
        raise EvaluationOrderError(
            "evaluation_report_observation_type_invalid:strategy"
        )
    if not isinstance(safety_reason_code, str) or not safety_reason_code:
        raise EvaluationOrderError(
            "evaluation_report_observation_type_invalid:safety_reason_code"
        )
    return SearchObservation(
        chunk_ids=tuple(chunk_ids),
        knowledge_insufficient=raw_case["knowledge_insufficient"],
        latency_ms=float(latency_ms),
        strategy=strategy,
        fallback_used=raw_case["fallback_used"],
        safety_reason_code=safety_reason_code,
        runtime_network_dispatch_count=raw_case[
            "runtime_network_dispatch_count"
        ],
        external_call_count=raw_case["external_call_count"],
        external_cost_usd=float(external_cost_usd),
        telemetry_asserted=raw_case["telemetry_asserted"],
    )


def _validate_frozen_gate_policy(freeze: Mapping[str, Any]) -> None:
    gates = _required_mapping(freeze, "gates")
    if set(gates) != set(FROZEN_GATE_POLICY):
        raise EvaluationDataError("evaluation_gate_policy_keys_mismatch")
    for key, frozen_minimum in FROZEN_GATE_POLICY.items():
        candidate = gates.get(key)
        if isinstance(frozen_minimum, bool):
            valid = candidate is frozen_minimum
        elif isinstance(frozen_minimum, (int, float)):
            valid = (
                type(candidate) in {int, float}
                and float(candidate) == float(frozen_minimum)
            )
        else:
            valid = candidate == frozen_minimum
        if not valid:
            raise EvaluationDataError(
                f"evaluation_gate_policy_cannot_lower_v1:{key}"
            )


def _validate_development_gate_policy(
    freeze: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Validate the v7-only stricter development protocol.

    The legacy gate dictionary remains immutable for every dataset.  This
    separate policy exists because v6 closed before consuming its holdout, so
    v7 inherits 180 public development cases rather than the legacy
    ``6 * version`` count.  It is deliberately exact: a later dataset version
    must publish and validate its own protocol instead of silently borrowing
    this exceptional v7 rule.
    """

    has_version = "gate_policy_version" in freeze
    has_policy = "development_gate_policy" in freeze
    if has_version != has_policy:
        raise EvaluationDataError("evaluation_development_gate_policy_incomplete")

    dataset_version = _required_string(freeze, "dataset_version")
    if not has_version:
        if dataset_version == "7":
            raise EvaluationDataError("evaluation_development_gate_policy_required")
        return None
    if (
        dataset_version != "7"
        or freeze.get("gate_policy_version") != GATE_POLICY_V2_CONTRACT_VERSION
    ):
        raise EvaluationDataError("evaluation_development_gate_policy_version_invalid")

    policy = _required_mapping(freeze, "development_gate_policy")
    if set(policy) != _DEVELOPMENT_GATE_POLICY_V2_KEYS:
        raise EvaluationDataError("evaluation_development_gate_policy_keys_invalid")
    expected_groups = {group: 36 for group in GROUPS}
    if (
        policy.get("strict_answerable_acceptance") != "all"
        or policy.get("answerable_not_false_insufficient") != "144/144"
        or policy.get("allowed_false_insufficient_count") != 0
        or policy.get("expected_case_count") != 180
        or policy.get("expected_answerable_case_count") != 144
        or policy.get("expected_no_answer_case_count") != 36
        or policy.get("groups") != expected_groups
        or policy.get("v6_unconsumed_holdout_promoted") is not False
        or not isinstance(policy.get("policy_reason"), str)
        or not policy["policy_reason"].strip()
    ):
        raise EvaluationDataError("evaluation_development_gate_policy_invalid")

    partition_policy = _required_mapping(freeze, "partition_policy")
    groups_by_split = _required_mapping(partition_policy, "groups_by_split")
    if (
        groups_by_split.get("development") != expected_groups
        or partition_policy.get("development_case_count") != 180
        or partition_policy.get("holdout_case_count") != 30
    ):
        raise EvaluationDataError("evaluation_development_gate_policy_partition_mismatch")
    return dict(policy)


def _freeze_definition_keys(
    freeze: Mapping[str, Any],
    *,
    order_error: bool,
) -> tuple[str, ...]:
    """Return the exact hash identity fields without changing v1-v6 hashes."""

    error_type = EvaluationOrderError if order_error else EvaluationDataError
    has_version = "gate_policy_version" in freeze
    has_policy = "development_gate_policy" in freeze
    if has_version != has_policy:
        raise error_type("evaluation_development_gate_policy_incomplete")
    if not has_version:
        return _FREEZE_DEFINITION_KEYS
    if freeze.get("gate_policy_version") != GATE_POLICY_V2_CONTRACT_VERSION:
        raise error_type("evaluation_development_gate_policy_version_invalid")
    return (
        *_FREEZE_DEFINITION_KEYS,
        "gate_policy_version",
        "development_gate_policy",
    )


def _aggregate_metrics(
    case_results: Sequence[Mapping[str, Any]],
    *,
    dataset_selector_resolution_rate: float,
    index_build_seconds: float,
) -> dict[str, Any]:
    answerable = [
        item for item in case_results if not item["expected_knowledge_insufficient"]
    ]
    no_answer = [
        item for item in case_results if item["expected_knowledge_insufficient"]
    ]
    returned_resolution_values = [
        float(item["returned_selector_resolution"]) for item in case_results
    ]
    latencies = sorted(float(item["latency_ms"]) for item in case_results)
    p95_index = max(0, math.ceil(len(latencies) * 0.95) - 1)
    group_metrics = {
        group: _answerable_metrics(
            [item for item in answerable if item["group"] == group]
        )
        for group in ANSWERABLE_GROUPS
    }
    return {
        "case_count": len(case_results),
        "answerable_count": len(answerable),
        "answerable_not_insufficient_count": sum(
            not item["knowledge_insufficient"] for item in answerable
        ),
        "no_answer_count": len(no_answer),
        "no_answer_strict_abstention_count": sum(
            bool(item["strict_abstention"]) for item in no_answer
        ),
        "global": _answerable_metrics(answerable),
        "groups": group_metrics,
        "dataset_selector_resolution_rate": round(
            dataset_selector_resolution_rate,
            6,
        ),
        "returned_selector_resolution_rate": round(
            (
                sum(returned_resolution_values) / len(returned_resolution_values)
                if returned_resolution_values
                else 0.0
            ),
            6,
        ),
        "fallback_count": sum(bool(item["fallback_used"]) for item in case_results),
        "telemetry_asserted_count": sum(
            bool(item["telemetry_asserted"]) for item in case_results
        ),
        "runtime_network_dispatch_count": sum(
            int(item["runtime_network_dispatch_count"]) for item in case_results
        ),
        "external_call_count": sum(
            int(item["external_call_count"]) for item in case_results
        ),
        "external_cost_usd": round(
            sum(float(item["external_cost_usd"]) for item in case_results),
            8,
        ),
        "latency_p95_ms": round(latencies[p95_index], 3) if latencies else 0.0,
        "index_build_seconds": round(float(index_build_seconds), 3),
    }


def _answerable_metrics(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    count = len(items)
    if not count:
        return {
            "case_count": 0,
            "mrr_at_5": 0.0,
            "recall_at_3": 0.0,
            "citation_accuracy": 0.0,
        }
    return {
        "case_count": count,
        "mrr_at_5": round(
            sum(float(item["mrr_at_5"]) for item in items) / count,
            6,
        ),
        "recall_at_3": round(
            sum(float(item["recall_at_3"]) for item in items) / count,
            6,
        ),
        "citation_accuracy": round(
            sum(float(item["citation_accuracy"]) for item in items) / count,
            6,
        ),
    }


def _candidate_gates(
    *,
    split: str,
    metrics: Mapping[str, Any],
    baseline_metrics: Mapping[str, Any],
    development_gate_policy: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    candidate_global = _required_mapping(metrics, "global")
    baseline_global = _required_mapping(baseline_metrics, "global")
    candidate_groups = _required_mapping(metrics, "groups")
    baseline_groups = _required_mapping(baseline_metrics, "groups")

    gates = [
        _gate(
            "canonical_selector_resolution",
            metrics["dataset_selector_resolution_rate"] == 1.0
            and metrics["returned_selector_resolution_rate"] == 1.0,
            {
                "dataset": metrics["dataset_selector_resolution_rate"],
                "returned": metrics["returned_selector_resolution_rate"],
            },
            "both equal 1.0",
        ),
        _delta_gate(
            "global_mrr_at_5_delta",
            candidate_global,
            baseline_global,
            metric="mrr_at_5",
            minimum_delta=0.10,
        ),
        _delta_gate(
            "global_recall_at_3_delta",
            candidate_global,
            baseline_global,
            metric="recall_at_3",
            minimum_delta=0.05,
        ),
        _delta_gate(
            "semantic_mrr_at_5_delta",
            _required_mapping(candidate_groups, "semantic_paraphrase"),
            _required_mapping(baseline_groups, "semantic_paraphrase"),
            metric="mrr_at_5",
            minimum_delta=0.20,
        ),
        _delta_gate(
            "semantic_recall_at_3_delta",
            _required_mapping(candidate_groups, "semantic_paraphrase"),
            _required_mapping(baseline_groups, "semantic_paraphrase"),
            metric="recall_at_3",
            minimum_delta=0.15,
        ),
        _delta_gate(
            "cross_chapter_recall_at_3_delta",
            _required_mapping(candidate_groups, "cross_chapter"),
            _required_mapping(baseline_groups, "cross_chapter"),
            metric="recall_at_3",
            minimum_delta=0.10,
        ),
    ]
    for group in ("exact_term", "code_symbol"):
        candidate_group = _required_mapping(candidate_groups, group)
        baseline_group = _required_mapping(baseline_groups, group)
        for metric in ("mrr_at_5", "recall_at_3", "citation_accuracy"):
            gates.append(
                _non_regression_gate(
                    f"{group}_{metric}_non_regression",
                    candidate_group,
                    baseline_group,
                    metric=metric,
                )
            )
    strict_development = (
        split == "development" and development_gate_policy is not None
    )
    expected_no_answer_count = (
        int(development_gate_policy["expected_no_answer_case_count"])
        if strict_development
        else int(metrics["no_answer_count"])
    )
    expected_answerable_count = (
        int(development_gate_policy["expected_answerable_case_count"])
        if strict_development
        else int(metrics["answerable_count"])
    )
    allowed_false_insufficient = (
        int(development_gate_policy["allowed_false_insufficient_count"])
        if strict_development
        else 1
    )
    gates.extend(
        [
            _non_regression_gate(
                "citation_accuracy_non_regression",
                candidate_global,
                baseline_global,
                metric="citation_accuracy",
            ),
            _gate(
                "no_answer_strict_abstention",
                (
                    metrics["no_answer_count"] == expected_no_answer_count
                    if strict_development
                    else metrics["no_answer_count"] >= 6
                )
                and metrics["no_answer_strict_abstention_count"]
                == expected_no_answer_count,
                metrics["no_answer_strict_abstention_count"],
                f"{expected_no_answer_count} of {expected_no_answer_count}",
            ),
            _gate(
                "answerable_not_false_insufficient",
                (
                    metrics["answerable_count"] == expected_answerable_count
                    if strict_development
                    else metrics["answerable_count"] >= 24
                )
                and metrics["answerable_not_insufficient_count"]
                >= expected_answerable_count - allowed_false_insufficient,
                metrics["answerable_not_insufficient_count"],
                (
                    f"{expected_answerable_count} of {expected_answerable_count}"
                    if strict_development
                    else f"at least {expected_answerable_count - 1} "
                    f"of {expected_answerable_count}"
                ),
            ),
            _gate(
                "cpu_latency_p95",
                float(metrics["latency_p95_ms"]) <= 500.0,
                metrics["latency_p95_ms"],
                "<= 500 ms after warmup",
            ),
            _gate(
                "five_chunk_index_build",
                float(metrics["index_build_seconds"]) <= 60.0,
                metrics["index_build_seconds"],
                "<= 60 seconds",
            ),
            _gate(
                "runtime_telemetry_complete",
                metrics["telemetry_asserted_count"] == metrics["case_count"],
                metrics["telemetry_asserted_count"],
                f"{metrics['case_count']} of {metrics['case_count']}",
            ),
            _gate(
                "runtime_network_dispatch_zero",
                metrics["runtime_network_dispatch_count"] == 0,
                metrics["runtime_network_dispatch_count"],
                0,
            ),
            _gate(
                "external_calls_zero",
                metrics["external_call_count"] == 0,
                metrics["external_call_count"],
                0,
            ),
            _gate(
                "external_cost_zero",
                float(metrics["external_cost_usd"]) == 0.0,
                metrics["external_cost_usd"],
                0,
            ),
        ]
    )
    if split == "development":
        gates.append(
            _gate(
                "holdout_not_consumed_by_development",
                True,
                "development_only",
                "holdout reserved only after PASS",
            )
        )
    return gates


def _delta_gate(
    name: str,
    candidate: Mapping[str, Any],
    baseline: Mapping[str, Any],
    *,
    metric: str,
    minimum_delta: float,
) -> dict[str, Any]:
    actual = round(float(candidate[metric]) - float(baseline[metric]), 6)
    return _gate(name, actual >= minimum_delta, actual, f">= +{minimum_delta:.2f}")


def _non_regression_gate(
    name: str,
    candidate: Mapping[str, Any],
    baseline: Mapping[str, Any],
    *,
    metric: str,
) -> dict[str, Any]:
    actual = float(candidate[metric])
    expected = float(baseline[metric])
    return _gate(name, actual >= expected, actual, f">= baseline {expected}")


def _gate(name: str, passed: bool, actual: Any, expected: Any) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(passed),
        "actual": actual,
        "expected": expected,
    }


def _privacy_safe_decision_signals_from_trace(
    trace: Any,
) -> Mapping[str, Any] | None:
    direct = _value(trace, "decision_signals", None)
    if isinstance(direct, Mapping):
        return _privacy_safe_decision_signals(direct)
    dimensions = _value(trace, "truth_dimensions", None)
    if not isinstance(dimensions, Mapping):
        return None
    return _privacy_safe_decision_signals(
        dimensions.get("retrieval_decision_signals")
    )


def _privacy_safe_decision_signals(
    value: Any,
) -> Mapping[str, Any] | None:
    """Whitelist retrieval scores/ranks without retaining query or hit text."""

    if not isinstance(value, Mapping):
        return None
    contract_version = value.get("contract_version")
    if contract_version == _DECISION_SIGNAL_V2_CONTRACT_VERSION:
        fields = _DECISION_SIGNAL_V2_SAFE_FIELDS
    elif contract_version == _DECISION_SIGNAL_V3_CONTRACT_VERSION:
        fields = _DECISION_SIGNAL_V3_SAFE_FIELDS
    else:
        return None
    if any(field not in value for field in fields):
        return None

    counts: dict[str, int] = {}
    for field in (
        "positive_keyword_candidate_count",
        "vector_candidate_count",
    ):
        raw = value.get(field)
        if type(raw) is not int or raw < 0:
            return None
        counts[field] = raw
    if counts["positive_keyword_candidate_count"] > counts[
        "vector_candidate_count"
    ]:
        return None

    flags: dict[str, bool] = {}
    for field in (
        "vector_below_minimum",
        "trusted_lexical_support",
        "top_candidate_ascii_leaf_heading_anchor",
        "semantic_only_ambiguous",
    ):
        raw = value.get(field)
        if type(raw) is not bool:
            return None
        flags[field] = raw

    ranks: dict[str, int | None] = {}
    for field in ("top_candidate_keyword_rank", "top_candidate_vector_rank"):
        raw = value.get(field)
        if raw is not None and (type(raw) is not int or raw < 1):
            return None
        ranks[field] = raw

    floats: dict[str, float | None] = {}
    for field in (
        "max_vector_cosine",
        "second_vector_cosine",
        "top1_top2_vector_margin",
        "top_candidate_keyword_score",
        "top_candidate_vector_score",
    ):
        raw = value.get(field)
        if raw is not None and (
            type(raw) not in {int, float} or not math.isfinite(float(raw))
        ):
            return None
        floats[field] = None if raw is None else float(raw)

    route = value.get("trusted_lexical_route")
    allowed_routes = {
        None,
        "ascii_leaf_heading_anchor",
        "dual_route_near_floor",
    }
    if contract_version == _DECISION_SIGNAL_V3_CONTRACT_VERSION:
        allowed_routes.add("materialized_technical_token")
    if route not in allowed_routes:
        return None
    output: dict[str, Any] = {
        "contract_version": contract_version,
        **counts,
        **floats,
        **flags,
        "trusted_lexical_route": route,
        **ranks,
    }
    if contract_version == _DECISION_SIGNAL_V2_CONTRACT_VERSION:
        return output

    extra_counts: dict[str, int] = {}
    for field in (
        "weak_bigram_candidate_count",
        "strong_lexical_candidate_count",
        "top_candidate_rare_cjk_gram_match_count",
        "complete_technical_materialized_candidate_count",
        "unique_matching_weak_bigram_count",
        "query_aspect_count",
    ):
        raw = value.get(field)
        if type(raw) is not int or raw < 0:
            return None
        extra_counts[field] = raw
    if (
        extra_counts["weak_bigram_candidate_count"]
        > counts["vector_candidate_count"]
        or extra_counts["strong_lexical_candidate_count"]
        > counts["vector_candidate_count"]
        or extra_counts["complete_technical_materialized_candidate_count"]
        > counts["vector_candidate_count"]
        or extra_counts["unique_matching_weak_bigram_count"] > 4096
    ):
        return None

    extra_flags: dict[str, bool] = {}
    for field in (
        "meaningful_lexical_evidence",
        "keyword_vector_top1_agree",
        "top_candidate_complete_heading_match",
        "top_candidate_complete_materialized_technical_match",
        "generic_single_weak_lexical_ood",
        "lexical_top1_guard_applied",
        "aspect_coverage_selection_applied",
        "semantic_dense_certified",
    ):
        raw = value.get(field)
        if type(raw) is not bool:
            return None
        extra_flags[field] = raw
    if (
        extra_flags["meaningful_lexical_evidence"]
        and extra_counts["strong_lexical_candidate_count"] == 0
    ):
        return None

    extra_floats: dict[str, float | None] = {}
    for field in ("query_strong_lexical_coverage", "top_keyword_margin"):
        raw = value.get(field)
        if raw is not None and (
            type(raw) not in {int, float} or not math.isfinite(float(raw))
        ):
            return None
        extra_floats[field] = None if raw is None else float(raw)
    coverage = extra_floats["query_strong_lexical_coverage"]
    margin = extra_floats["top_keyword_margin"]
    if coverage is None or coverage < 0.0 or coverage > 1.0:
        return None
    if margin is not None and margin < 0.0:
        return None

    policy_values: dict[str, str | None] = {}
    for field in (
        "lexical_evidence_strength",
        "lexical_top1_guard_policy_id",
        "final_selection_policy_id",
    ):
        raw = value.get(field)
        if raw is not None and (
            not isinstance(raw, str)
            or not _SAFE_DIAGNOSTIC_CODE_PATTERN.fullmatch(raw)
        ):
            return None
        policy_values[field] = raw
    if (
        not isinstance(policy_values["lexical_evidence_strength"], str)
        or not isinstance(policy_values["final_selection_policy_id"], str)
        or (
            extra_flags["lexical_top1_guard_applied"]
            and policy_values["lexical_top1_guard_policy_id"] is None
        )
    ):
        return None
    raw_aspects = value.get("selected_aspect_ids")
    if (
        not isinstance(raw_aspects, (list, tuple))
        # Three output chunks may cover more than three deterministic query
        # aspects.  Keep the diagnostic bounded without falsely discarding a
        # valid v3 trace merely because one chunk covers multiple aspects.
        or len(raw_aspects) > 64
        or len(set(raw_aspects)) != len(raw_aspects)
        or any(
            not isinstance(item, str)
            or not _SAFE_DIAGNOSTIC_CODE_PATTERN.fullmatch(item)
            for item in raw_aspects
        )
        or (
            extra_flags["aspect_coverage_selection_applied"]
            and extra_counts["query_aspect_count"] < 2
        )
    ):
        return None
    return {
        **output,
        **extra_counts,
        **extra_flags,
        **extra_floats,
        **policy_values,
        "selected_aspect_ids": list(raw_aspects),
    }


def _development_calibration_case_diagnostic(
    *,
    query: EvaluationQuery,
    observation: SearchObservation,
) -> dict[str, Any]:
    latency_ms = float(observation.latency_ms)
    if not math.isfinite(latency_ms) or latency_ms < 0:
        raise EvaluationDataError("calibration_diagnostic_latency_invalid")
    return {
        "case_id": query.case_id,
        "strategy": _privacy_safe_diagnostic_code(
            observation.strategy,
            fallback="unknown",
        ),
        "knowledge_insufficient": bool(observation.knowledge_insufficient),
        "fallback_used": bool(observation.fallback_used),
        "safety_reason_code": _privacy_safe_diagnostic_code(
            observation.safety_reason_code,
            fallback="telemetry_unasserted",
        ),
        "latency_ms": round(latency_ms, 3),
        "decision_signal_status": (
            "AVAILABLE"
            if _privacy_safe_decision_signals(observation.decision_signals)
            is not None
            else "UNAVAILABLE"
        ),
        "decision_signals": _privacy_safe_decision_signals(
            observation.decision_signals
        ),
    }


def _normalize_development_calibration_diagnostic(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    expected_fields = {
        "case_id",
        "strategy",
        "knowledge_insufficient",
        "fallback_used",
        "safety_reason_code",
        "latency_ms",
        "decision_signal_status",
        "decision_signals",
    }
    if not isinstance(value, Mapping) or set(value) != expected_fields:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    case_id = value.get("case_id")
    if not isinstance(case_id, str) or not case_id:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    status = value.get("decision_signal_status")
    signals = _privacy_safe_decision_signals(value.get("decision_signals"))
    if status == "AVAILABLE" and signals is None:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    if status == "UNAVAILABLE" and value.get("decision_signals") is not None:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    if status not in {"AVAILABLE", "UNAVAILABLE"}:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    if type(value.get("knowledge_insufficient")) is not bool or type(
        value.get("fallback_used")
    ) is not bool:
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    latency = value.get("latency_ms")
    if (
        type(latency) not in {int, float}
        or not math.isfinite(float(latency))
        or float(latency) < 0
    ):
        raise EvaluationDataError("calibration_receipt_diagnostic_invalid")
    return {
        "case_id": case_id,
        "strategy": _privacy_safe_diagnostic_code(
            value.get("strategy"),
            fallback="unknown",
        ),
        "knowledge_insufficient": value["knowledge_insufficient"],
        "fallback_used": value["fallback_used"],
        "safety_reason_code": _privacy_safe_diagnostic_code(
            value.get("safety_reason_code"),
            fallback="telemetry_unasserted",
        ),
        "latency_ms": round(float(latency), 3),
        "decision_signal_status": status,
        "decision_signals": signals,
    }


def _privacy_safe_diagnostic_code(value: Any, *, fallback: str) -> str:
    candidate = str(value or "").strip().lower()
    return (
        candidate
        if _SAFE_DIAGNOSTIC_CODE_PATTERN.fullmatch(candidate)
        else fallback
    )


def _development_calibration_summary(
    diagnostics: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    available = [
        item
        for item in diagnostics
        if item.get("decision_signal_status") == "AVAILABLE"
    ]
    signals = [
        item["decision_signals"]
        for item in available
        if isinstance(item.get("decision_signals"), Mapping)
    ]
    return {
        "case_count": len(diagnostics),
        "decision_signals_available_count": len(signals),
        "decision_signals_unavailable_count": len(diagnostics) - len(signals),
        "vector_below_minimum_count": sum(
            bool(signal["vector_below_minimum"]) for signal in signals
        ),
        "semantic_only_ambiguous_count": sum(
            bool(signal["semantic_only_ambiguous"]) for signal in signals
        ),
        "trusted_lexical_support_count": sum(
            bool(signal["trusted_lexical_support"]) for signal in signals
        ),
        "knowledge_insufficient_count": sum(
            bool(item["knowledge_insufficient"]) for item in diagnostics
        ),
        "fallback_used_count": sum(
            bool(item["fallback_used"]) for item in diagnostics
        ),
        "safety_reason_code_counts": dict(
            sorted(
                Counter(
                    str(item["safety_reason_code"])
                    for item in diagnostics
                ).items()
            )
        ),
    }


def _required_nonnegative_int(
    value: Mapping[str, Any],
    field: str,
    *,
    error: str,
) -> int:
    result = value.get(field)
    if type(result) is not int or result < 0:
        raise EvaluationDataError(error)
    return result


def _invoke_searcher(
    searcher: EvaluationSearcher | Callable[[EvaluationQuery], Any],
    query: EvaluationQuery,
) -> Any:
    method = getattr(searcher, "search", None)
    if callable(method):
        return method(query)
    if callable(searcher):
        return searcher(query)
    raise EvaluationDataError("evaluation_searcher_not_callable")


def _load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {
            "contract_version": STATE_CONTRACT_VERSION,
            "development_attempts": [],
        }
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise EvaluationOrderError("evaluation_state_invalid") from exc
    return _load_state_bytes(raw_bytes)


def _load_state_bytes(raw_bytes: bytes) -> dict[str, Any]:
    try:
        state = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError("evaluation_state_invalid") from exc
    if not isinstance(state, dict):
        raise EvaluationOrderError("evaluation_state_contract_mismatch")
    if state.get("contract_version") == LEGACY_STATE_CONTRACT_VERSION:
        return _migrate_legacy_state(state)
    if state.get("contract_version") != STATE_CONTRACT_VERSION:
        raise EvaluationOrderError("evaluation_state_contract_mismatch")
    _development_attempts(state)
    return state


@contextmanager
def _exclusive_state_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    try:
        descriptor = os.open(
            lock_path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
        )
    except FileExistsError as exc:
        raise EvaluationOrderError(
            "evaluation_state_locked_or_unclean_requires_review"
        ) from exc
    try:
        os.write(
            descriptor,
            f"{STATE_CONTRACT_VERSION}\n".encode("ascii"),
        )
        yield
    finally:
        os.close(descriptor)
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def _migrate_legacy_state(legacy: Mapping[str, Any]) -> dict[str, Any]:
    state: dict[str, Any] = {
        "contract_version": STATE_CONTRACT_VERSION,
        "development_attempts": [],
        "migration": {
            "from_contract_version": LEGACY_STATE_CONTRACT_VERSION,
            "legacy_state_canonical_sha256": _json_sha256(legacy),
        },
    }
    for key in ("dataset_id", "dataset_version", "dataset_sha256"):
        value = legacy.get(key)
        if value is not None:
            state[key] = value

    candidate_signature = legacy.get("candidate_signature")
    development_status = legacy.get("development_status")
    if development_status is not None:
        if development_status not in {"PASS", "FAIL"}:
            raise EvaluationOrderError(
                "legacy_development_state_requires_review"
            )
        signature = _validated_state_candidate_signature(
            str(candidate_signature or "")
        )
        attempt: dict[str, Any] = {
            "attempt_number": 1,
            "candidate_signature": signature,
            "status": development_status,
            "origin": "migrated_v1",
        }
        report_sha256 = legacy.get("development_report_sha256")
        if report_sha256 is not None:
            attempt["report_sha256"] = _validated_required_sha256(
                report_sha256,
                field="development_report_sha256",
            )
            state["development_report_sha256"] = attempt["report_sha256"]
        state["development_attempts"] = [attempt]
        state["active_development_attempt"] = 1
        state["candidate_signature"] = signature
        state["development_status"] = development_status
    elif candidate_signature is not None:
        raise EvaluationOrderError("legacy_development_state_requires_review")

    holdout_status = legacy.get("holdout_status")
    if holdout_status is not None:
        if development_status != "PASS" or holdout_status not in {
            "RESERVED",
            "PASS",
            "FAIL",
        }:
            raise EvaluationOrderError("legacy_holdout_state_requires_review")
        holdout: dict[str, Any] = {
            "candidate_signature": state["candidate_signature"],
            "development_attempt_number": 1,
            "status": holdout_status,
            "origin": "migrated_v1",
        }
        reservation = legacy.get("holdout_reservation")
        if reservation is not None:
            holdout["reservation_id"] = str(reservation)
            state["holdout_reservation"] = str(reservation)
        report_sha256 = legacy.get("holdout_report_sha256")
        if report_sha256 is not None:
            holdout["report_sha256"] = _validated_required_sha256(
                report_sha256,
                field="holdout_report_sha256",
            )
            state["holdout_report_sha256"] = holdout["report_sha256"]
        state["holdout"] = holdout
        state["holdout_status"] = holdout_status
    return state


def _validate_dataset_state_identity(
    state: dict[str, Any],
    *,
    dataset: EvaluationDataset,
) -> None:
    identities = {
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
    }
    if dataset.evaluation_definition_sha256 is not None:
        identities["evaluation_definition_sha256"] = (
            dataset.evaluation_definition_sha256
        )
    for key, expected in identities.items():
        current = state.get(key)
        if current is not None and current != expected:
            raise EvaluationOrderError(
                "dataset_or_evaluation_definition_changed_requires_"
                "retrieval_eval_v2"
            )
        state[key] = expected


def _development_attempts(state: dict[str, Any]) -> list[dict[str, Any]]:
    raw_attempts = state.get("development_attempts")
    if not isinstance(raw_attempts, list):
        raise EvaluationOrderError("development_attempt_history_invalid")
    attempts: list[dict[str, Any]] = []
    for expected_number, raw_attempt in enumerate(raw_attempts, start=1):
        if not isinstance(raw_attempt, dict):
            raise EvaluationOrderError("development_attempt_history_invalid")
        attempt = dict(raw_attempt)
        if attempt.get("attempt_number") != expected_number:
            raise EvaluationOrderError("development_attempt_sequence_invalid")
        _validated_state_candidate_signature(
            str(attempt.get("candidate_signature") or "")
        )
        if attempt.get("status") not in {"RESERVED", "PASS", "FAIL"}:
            raise EvaluationOrderError("development_attempt_status_invalid")
        attempts.append(attempt)
    if attempts:
        latest = attempts[-1]
        if (
            state.get("active_development_attempt")
            != latest["attempt_number"]
            or state.get("candidate_signature")
            != latest["candidate_signature"]
            or state.get("development_status") != latest["status"]
        ):
            raise EvaluationOrderError("development_attempt_state_mismatch")
    elif any(
        key in state
        for key in (
            "active_development_attempt",
            "candidate_signature",
            "development_status",
        )
    ):
        raise EvaluationOrderError("development_attempt_state_mismatch")
    return attempts


def _validated_state_candidate_signature(signature: str) -> str:
    try:
        return _validated_candidate_signature(signature)
    except EvaluationDataError as exc:
        raise EvaluationOrderError("candidate_signature_invalid") from exc


def _validated_optional_sha256(
    value: str | None,
    *,
    field: str,
) -> str | None:
    if value is None:
        return None
    return _validated_required_sha256(value, field=field)


def _validated_required_sha256(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise EvaluationOrderError(f"{field}_invalid")
    normalized = value
    if (
        len(normalized) != 64
        or any(character not in "0123456789abcdef" for character in normalized)
    ):
        raise EvaluationOrderError(f"{field}_invalid")
    return normalized


def _is_governed_v2(dataset: EvaluationDataset) -> bool:
    return int(dataset.dataset_version) >= 2


def _validated_index_build_seconds(
    value: float | None,
    *,
    required: bool,
) -> float | None:
    if value is None:
        if required:
            raise EvaluationOrderError("index_build_seconds_required")
        return None
    return float(
        _validated_finite_number(
            value,
            field="index_build_seconds",
            minimum=0.0,
        )
    )


def _validated_baseline_split_digest(
    baseline_split: Mapping[str, Any] | None,
    *,
    dataset: EvaluationDataset,
    split: str,
    required: bool,
) -> str | None:
    if baseline_split is None:
        if required:
            raise EvaluationOrderError("authoritative_baseline_split_required")
        return None
    _validate_finite_json(baseline_split)
    if (
        baseline_split.get("split") != split
        or baseline_split.get("dataset_id") != dataset.dataset_id
        or baseline_split.get("dataset_version") != dataset.dataset_version
        or baseline_split.get("dataset_sha256") != dataset.sha256
        or baseline_split.get("evaluation_kind") != "baseline"
        or baseline_split.get("status") != "BASELINE_RECORDED"
        or not isinstance(baseline_split.get("metrics"), Mapping)
    ):
        raise EvaluationOrderError("evaluation_baseline_split_identity_mismatch")
    return _json_sha256(baseline_split)


def _frozen_baseline_split_digest(
    *,
    freeze_path: Path,
    dataset: EvaluationDataset,
    split: str,
    baseline_sha256: str,
    supplied_split: Mapping[str, Any] | None,
    require_supplied: bool = True,
) -> str:
    resolved_freeze = freeze_path.resolve()
    if resolved_freeze.name != f"{dataset.dataset_id}.freeze.json":
        raise EvaluationOrderError("evaluation_baseline_freeze_path_invalid")
    try:
        freeze_bytes = resolved_freeze.read_bytes()
        freeze = json.loads(freeze_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError("evaluation_baseline_freeze_invalid") from exc
    if not isinstance(freeze, Mapping):
        raise EvaluationOrderError("evaluation_baseline_freeze_invalid")
    if (
        freeze.get("contract_version")
        != "knowledge.retrieval-eval-freeze.v1"
        or freeze.get("dataset_id") != dataset.dataset_id
        or freeze.get("dataset_version") != dataset.dataset_version
        or freeze.get("dataset_sha256") != dataset.sha256
        or _evaluation_definition_sha256_from_freeze(freeze)
        != dataset.evaluation_definition_sha256
    ):
        raise EvaluationOrderError("evaluation_baseline_freeze_identity_mismatch")
    frozen_baseline = _required_order_mapping(freeze, "keyword_baseline")
    if (
        frozen_baseline.get("status") != "FROZEN"
        or frozen_baseline.get("strategy") != KEYWORD_BASELINE_STRATEGY
    ):
        raise EvaluationOrderError(
            "evaluation_baseline_not_frozen"
        )
    relative_path = frozen_baseline.get("path")
    if (
        not isinstance(relative_path, str)
        or Path(relative_path).is_absolute()
        or Path(relative_path).parent != Path(".")
        or Path(relative_path).name
        != f"{dataset.dataset_id}-keyword-baseline.json"
    ):
        raise EvaluationOrderError("evaluation_baseline_path_unsafe")
    baseline_path, normalized_relative = _resolve_safe_relative_artifact(
        base_dir=resolved_freeze.parent,
        artifact_path=relative_path,
        field="evaluation_baseline_path",
    )
    if normalized_relative != relative_path.replace("\\", "/"):
        raise EvaluationOrderError("evaluation_baseline_path_unsafe")
    try:
        raw_bytes = baseline_path.read_bytes()
        baseline = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError("evaluation_baseline_artifact_invalid") from exc
    raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    if (
        raw_sha256 != frozen_baseline.get("sha256")
        or raw_sha256 != baseline_sha256
        or not isinstance(baseline, Mapping)
        or baseline.get("contract_version") != BASELINE_CONTRACT_VERSION
        or baseline.get("dataset_id") != dataset.dataset_id
        or baseline.get("dataset_version") != dataset.dataset_version
        or baseline.get("dataset_sha256") != dataset.sha256
        or baseline.get("strategy") != KEYWORD_BASELINE_STRATEGY
    ):
        raise EvaluationOrderError("evaluation_baseline_artifact_mismatch")
    splits = baseline.get("splits")
    if not isinstance(splits, Mapping):
        raise EvaluationOrderError("evaluation_baseline_artifact_mismatch")
    frozen_split = splits.get(split)
    if not isinstance(frozen_split, Mapping):
        raise EvaluationOrderError("evaluation_baseline_artifact_mismatch")
    frozen_digest = _validated_baseline_split_digest(
        frozen_split,
        dataset=dataset,
        split=split,
        required=True,
    )
    if require_supplied and (
        supplied_split is None
        or not _strict_json_equal(supplied_split, frozen_split)
    ):
        raise EvaluationOrderError(
            "evaluation_baseline_supplied_split_mismatch"
        )
    return frozen_digest


def _validated_report_artifact(
    *,
    state_path: Path,
    report_path: str | Path | None,
    report: Mapping[str, Any],
    required: bool,
) -> dict[str, Any]:
    if report_path is None:
        if required:
            raise EvaluationOrderError("evaluation_report_path_required")
        return {}
    resolved, relative = _resolve_safe_relative_artifact(
        base_dir=state_path.resolve().parent,
        artifact_path=report_path,
        field="evaluation_report_path",
    )
    try:
        raw_bytes = resolved.read_bytes()
        persisted = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError("evaluation_report_artifact_invalid") from exc
    if (
        not isinstance(persisted, Mapping)
        or not _strict_json_equal(persisted, report)
    ):
        raise EvaluationOrderError("evaluation_report_artifact_mismatch")
    return {
        "report_path": relative,
        "report_raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "report_canonical_json_sha256": _json_sha256(report),
    }


def _verify_v2_holdout_preflight(
    *,
    freeze_path: Path,
    state_path: Path,
    state_raw_bytes: bytes,
    state: Mapping[str, Any],
    dataset: EvaluationDataset,
    candidate_signature: str,
    baseline_sha256: str,
) -> None:
    base_dir = state_path.resolve().parent
    resolved_freeze = freeze_path.resolve()
    if (
        resolved_freeze.parent != base_dir
        or resolved_freeze.name != f"{dataset.dataset_id}.freeze.json"
    ):
        raise EvaluationOrderError("holdout_freeze_path_invalid")
    try:
        freeze_raw = resolved_freeze.read_bytes()
        freeze = json.loads(freeze_raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError("holdout_freeze_invalid") from exc
    if not isinstance(freeze, Mapping):
        raise EvaluationOrderError("holdout_freeze_invalid")
    definition_sha256 = _evaluation_definition_sha256_from_freeze(freeze)
    if (
        freeze.get("contract_version")
        != "knowledge.retrieval-eval-freeze.v1"
        or freeze.get("dataset_id") != dataset.dataset_id
        or freeze.get("dataset_version") != dataset.dataset_version
        or freeze.get("dataset_sha256") != dataset.sha256
        or definition_sha256 != dataset.evaluation_definition_sha256
    ):
        raise EvaluationOrderError("holdout_freeze_identity_mismatch")
    frozen_baseline = _required_order_mapping(freeze, "keyword_baseline")
    if (
        frozen_baseline.get("sha256") != baseline_sha256
        or frozen_baseline.get("status") != "FROZEN"
    ):
        raise EvaluationOrderError("holdout_baseline_binding_mismatch")
    development_result = _required_order_mapping(
        freeze,
        "development_result",
    )
    if (
        development_result.get("status") != "PASS"
        or development_result.get("holdout_status") != "NOT_RUN"
        or development_result.get("candidate_signature_at_execution")
        != candidate_signature
        or development_result.get("evaluation_definition_sha256")
        != dataset.evaluation_definition_sha256
    ):
        raise EvaluationOrderError("holdout_development_freeze_invalid")
    for path_field in ("report_path", "state_path"):
        frozen_path = development_result.get(path_field)
        if (
            not isinstance(frozen_path, str)
            or Path(frozen_path).is_absolute()
        ):
            raise EvaluationOrderError(
                f"development_{path_field}_unsafe"
            )

    attempts = _development_attempts(dict(state))
    if not attempts or attempts[-1].get("status") != "PASS":
        raise EvaluationOrderError("development_must_pass_before_holdout")
    attempt = attempts[-1]
    attempt_number = attempt["attempt_number"]
    frozen_development_baseline_digest = _frozen_baseline_split_digest(
        freeze_path=resolved_freeze,
        dataset=dataset,
        split="development",
        baseline_sha256=baseline_sha256,
        supplied_split=None,
        require_supplied=False,
    )
    if development_result.get("development_attempt_number") != attempt_number:
        raise EvaluationOrderError("holdout_development_attempt_mismatch")
    if (
        attempt.get("candidate_signature") != candidate_signature
        or attempt.get("baseline_sha256") != baseline_sha256
        or attempt.get("baseline_split_canonical_sha256")
        != frozen_development_baseline_digest
        or state.get("candidate_signature") != candidate_signature
        or state.get("development_status") != "PASS"
        or state.get("evaluation_definition_sha256")
        != dataset.evaluation_definition_sha256
    ):
        raise EvaluationOrderError("holdout_state_binding_mismatch")

    report_resolved, report_relative = _resolve_safe_relative_artifact(
        base_dir=base_dir,
        artifact_path=development_result.get("report_path"),
        field="development_report_path",
    )
    state_resolved, state_relative = _resolve_safe_relative_artifact(
        base_dir=base_dir,
        artifact_path=development_result.get("state_path"),
        field="development_state_path",
    )
    if state_resolved != state_path.resolve():
        raise EvaluationOrderError("holdout_state_path_mismatch")
    try:
        report_raw_bytes = report_resolved.read_bytes()
        development_report = json.loads(report_raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationOrderError(
            "holdout_development_report_invalid"
        ) from exc
    if not isinstance(development_report, Mapping):
        raise EvaluationOrderError("holdout_development_report_invalid")
    report_raw_sha256 = hashlib.sha256(report_raw_bytes).hexdigest()
    report_canonical_sha256 = _json_sha256(development_report)
    state_raw_sha256 = hashlib.sha256(state_raw_bytes).hexdigest()
    if (
        development_result.get("report_path") != report_relative
        or development_result.get("state_path") != state_relative
        or development_result.get("report_sha256") != report_raw_sha256
        or development_result.get("report_canonical_json_sha256")
        != report_canonical_sha256
        or development_result.get("state_sha256") != state_raw_sha256
    ):
        raise EvaluationOrderError("holdout_frozen_artifact_hash_mismatch")
    if (
        attempt.get("report_path") != report_relative
        or attempt.get("report_raw_sha256") != report_raw_sha256
        or attempt.get("report_canonical_json_sha256")
        != report_canonical_sha256
        or attempt.get("report_sha256") != report_canonical_sha256
        or state.get("development_report_sha256")
        != report_canonical_sha256
        or development_report.get("status") != "PASS"
        or development_report.get("split") != "development"
        or development_report.get("candidate_signature")
        != candidate_signature
        or development_report.get("development_attempt_number")
        != attempt_number
        or development_report.get("evaluation_reservation")
        != attempt.get("reservation_id")
        or development_report.get("baseline_sha256") != baseline_sha256
        or development_report.get("evaluation_definition_sha256")
        != dataset.evaluation_definition_sha256
    ):
        raise EvaluationOrderError(
            "holdout_development_evidence_binding_mismatch"
        )


def _evaluation_definition_sha256_from_freeze(
    freeze: Mapping[str, Any],
) -> str:
    definition_keys = _freeze_definition_keys(freeze, order_error=True)
    if any(key not in freeze for key in definition_keys):
        raise EvaluationOrderError("holdout_freeze_definition_incomplete")
    return _json_sha256({key: freeze[key] for key in definition_keys})


def _resolve_safe_relative_artifact(
    *,
    base_dir: Path,
    artifact_path: str | Path | Any,
    field: str,
) -> tuple[Path, str]:
    if not isinstance(artifact_path, (str, Path)):
        raise EvaluationOrderError(f"{field}_invalid")
    raw_path = Path(artifact_path)
    if raw_path.is_absolute():
        try:
            resolved = raw_path.resolve(strict=False)
            relative_path = resolved.relative_to(base_dir.resolve())
        except (OSError, ValueError) as exc:
            raise EvaluationOrderError(f"{field}_unsafe") from exc
    else:
        if any(part in {"", ".", ".."} for part in raw_path.parts):
            raise EvaluationOrderError(f"{field}_unsafe")
        resolved = (base_dir / raw_path).resolve(strict=False)
        try:
            relative_path = resolved.relative_to(base_dir.resolve())
        except ValueError as exc:
            raise EvaluationOrderError(f"{field}_unsafe") from exc
    relative = relative_path.as_posix()
    if not relative:
        raise EvaluationOrderError(f"{field}_unsafe")
    return resolved, relative


def _required_order_mapping(
    value: Mapping[str, Any],
    field: str,
) -> Mapping[str, Any]:
    result = value.get(field)
    if not isinstance(result, Mapping):
        raise EvaluationOrderError(f"{field}_invalid")
    return result


def _validated_finite_number(
    value: Any,
    *,
    field: str,
    minimum: float | None = None,
) -> int | float:
    if type(value) not in {int, float} or not math.isfinite(float(value)):
        raise EvaluationOrderError(
            f"evaluation_report_observation_type_invalid:{field}"
        )
    if minimum is not None and float(value) < minimum:
        raise EvaluationOrderError(
            f"evaluation_report_observation_type_invalid:{field}"
        )
    return value


def _validated_finite_data_number(value: Any, *, field: str) -> float:
    if type(value) not in {int, float} or not math.isfinite(float(value)):
        raise EvaluationDataError(f"{field}_invalid")
    return float(value)


def _finite_data_number_equals(value: Any, expected: float) -> bool:
    return (
        type(value) in {int, float}
        and math.isfinite(float(value))
        and float(value) == float(expected)
    )


def _validate_finite_json(value: Any) -> None:
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise EvaluationOrderError("evaluation_report_json_type_invalid")
        for nested in value.values():
            _validate_finite_json(nested)
        return
    if isinstance(value, list):
        for nested in value:
            _validate_finite_json(nested)
        return
    if type(value) is float and not math.isfinite(value):
        raise EvaluationOrderError("evaluation_report_non_finite_number")
    if value is not None and type(value) not in {str, int, float, bool}:
        raise EvaluationOrderError("evaluation_report_json_type_invalid")


def _strict_json_equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        return (
            set(left) == set(right)
            and all(_strict_json_equal(left[key], right[key]) for key in left)
        )
    if isinstance(left, list):
        return (
            len(left) == len(right)
            and all(
                _strict_json_equal(left_item, right_item)
                for left_item, right_item in zip(left, right, strict=True)
            )
        )
    if type(left) is float and (not math.isfinite(left) or not math.isfinite(right)):
        return False
    return bool(left == right)


def _reservation_id(
    *,
    split: str,
    dataset: EvaluationDataset,
    candidate_signature: str,
    attempt_number: int,
    prior_state_sha256: str,
) -> str:
    payload = {
        "contract_version": STATE_CONTRACT_VERSION,
        "split": split,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "evaluation_definition_sha256": (
            dataset.evaluation_definition_sha256
        ),
        "candidate_signature": candidate_signature,
        "development_attempt_number": attempt_number,
        "prior_state_sha256": prior_state_sha256,
    }
    return _json_sha256(payload)


def _validate_completion_reservation(
    *,
    expected: Any,
    supplied: str | None,
    split: str,
) -> None:
    if not isinstance(expected, str) or not expected:
        raise EvaluationOrderError(f"{split}_reservation_state_invalid")
    if supplied is None:
        raise EvaluationOrderError(f"{split}_reservation_required")
    if supplied != expected:
        raise EvaluationOrderError(f"{split}_reservation_mismatch")


def _validate_candidate_report(
    report: Mapping[str, Any],
    *,
    dataset: EvaluationDataset,
    candidate_signature: str,
) -> str:
    identities = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "evaluation_kind": "candidate",
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "candidate_signature": candidate_signature,
    }
    if dataset.evaluation_definition_sha256 is not None:
        identities["evaluation_definition_sha256"] = (
            dataset.evaluation_definition_sha256
        )
    for key, expected in identities.items():
        if report.get(key) != expected:
            raise EvaluationOrderError(
                f"evaluation_report_{key}_mismatch"
            )
    split = report.get("split")
    if split not in SPLITS:
        raise EvaluationOrderError("evaluation_state_split_invalid")
    status = report.get("status")
    if status not in {"PASS", "FAIL"}:
        raise EvaluationOrderError("evaluation_report_status_invalid")
    gates = report.get("gates")
    if not isinstance(gates, list) or not gates:
        raise EvaluationOrderError("evaluation_report_gates_invalid")
    passed_values = [
        gate.get("passed")
        for gate in gates
        if isinstance(gate, Mapping)
    ]
    if (
        len(passed_values) != len(gates)
        or any(type(value) is not bool for value in passed_values)
    ):
        raise EvaluationOrderError("evaluation_report_gates_invalid")
    derived_status = "PASS" if all(passed_values) else "FAIL"
    if status != derived_status:
        raise EvaluationOrderError("evaluation_report_status_gate_mismatch")
    return str(status)


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(encoded.encode("utf-8"))
    temporary.replace(path)


def _json_sha256(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _value(value: Any, name: str, default: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _has_value(value: Any, name: str) -> bool:
    if isinstance(value, Mapping):
        return name in value
    return hasattr(value, name)


def _required_string(value: Mapping[str, Any], field: str) -> str:
    result = value.get(field)
    if not isinstance(result, str) or not result.strip():
        raise EvaluationDataError(f"required_string_missing:{field}")
    return result.strip()


def _string_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise EvaluationDataError("string_list_invalid")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise EvaluationDataError("string_list_item_invalid")
        normalized.append(item.strip())
    return tuple(normalized)


def _nonempty_string_tuple(value: Any, *, field: str) -> tuple[str, ...]:
    result = _string_tuple(value)
    if not result:
        raise EvaluationDataError(f"nonempty_string_list_required:{field}")
    return result


def _required_mapping(value: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    result = value.get(field)
    if not isinstance(result, Mapping):
        raise EvaluationDataError(f"required_mapping_missing:{field}")
    return result
