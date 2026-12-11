import copy
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import retrieval_evaluation_adapter
from app.services.retrieval_evaluation_adapter import _derive_candidate_signature
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.knowledge_term_policy import point_supported_by_blob
from app.services.knowledge_retrieval_service import (
    EmbeddingError,
    HYBRID_RETRIEVAL_CONFIG,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
)
from app.services.retrieval_evaluation_service import EvaluationDataError
from app.services.retrieval_evaluation_service import EvaluationOrderError
from app.services.retrieval_evaluation_service import SearchObservation
from app.services.retrieval_evaluation_service import adapter_candidate_signature
from app.services.retrieval_evaluation_service import (
    build_development_calibration_receipt,
)
from app.services.retrieval_evaluation_service import build_keyword_baseline_bundle
from app.services.retrieval_evaluation_service import _candidate_gates
from app.services.retrieval_evaluation_service import evaluate_split
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from app.services.retrieval_evaluation_service import load_adapter
from app.services.retrieval_evaluation_service import load_keyword_baseline_bundle
from app.services.retrieval_evaluation_service import record_evaluation_state
from app.services.retrieval_evaluation_service import reserve_development
from app.services.retrieval_evaluation_service import reserve_holdout
from app.services.retrieval_evaluation_service import (
    write_development_calibration_receipt,
)


BACKEND_ROOT = Path(__file__).resolve().parents[1]
EVAL_ROOT = BACKEND_ROOT / "app" / "data" / "retrieval_eval"
DATASET_PATH = EVAL_ROOT / "retrieval-eval-v1.json"
FREEZE_PATH = EVAL_ROOT / "retrieval-eval-v1.freeze.json"
BASELINE_PATH = EVAL_ROOT / "retrieval-eval-v1-keyword-baseline.json"
SBOM_PATH = EVAL_ROOT / "retrieval-sbom-v1.json"
REQUIREMENTS_PATH = BACKEND_ROOT / "requirements-retrieval.txt"
STATE_PATH = EVAL_ROOT / "retrieval-eval-v1.state.json"
DEVELOPMENT_PASS_STATE_PATH = (
    EVAL_ROOT
    / "evidence"
    / "retrieval-eval-v1-development-pass-state.json"
)
PRE_HOLDOUT_BLOCKER_PATH = (
    EVAL_ROOT
    / "evidence"
    / "retrieval-eval-v1-pre-holdout-regression-blocker.json"
)


@pytest.fixture
def knowledge_base() -> MarkdownKnowledgeBase:
    return MarkdownKnowledgeBase()


@pytest.fixture
def dataset(knowledge_base):
    return load_evaluation_dataset(
        DATASET_PATH,
        freeze_path=FREEZE_PATH,
        knowledge_base=knowledge_base,
    )


@pytest.fixture
def baseline(dataset):
    return load_keyword_baseline_bundle(
        BASELINE_PATH,
        dataset=dataset,
        freeze_path=FREEZE_PATH,
    )


@pytest.fixture
def state_dataset(knowledge_base):
    return load_evaluation_dataset(
        DATASET_PATH,
        knowledge_base=knowledge_base,
    )


@pytest.fixture
def state_baseline(state_dataset, knowledge_base):
    return build_keyword_baseline_bundle(
        state_dataset,
        knowledge_base=knowledge_base,
    )


def _gate_test_metrics(
    *,
    case_count: int,
    answerable_count: int,
    answerable_not_insufficient_count: int,
    no_answer_count: int,
    no_answer_strict_abstention_count: int,
) -> dict[str, object]:
    group_metrics = {
        group: {
            "mrr_at_5": 1.0,
            "recall_at_3": 1.0,
            "citation_accuracy": 1.0,
        }
        for group in (
            "exact_term",
            "code_symbol",
            "semantic_paraphrase",
            "cross_chapter",
        )
    }
    return {
        "dataset_selector_resolution_rate": 1.0,
        "returned_selector_resolution_rate": 1.0,
        "global": {
            "mrr_at_5": 1.0,
            "recall_at_3": 1.0,
            "citation_accuracy": 1.0,
        },
        "groups": group_metrics,
        "case_count": case_count,
        "answerable_count": answerable_count,
        "answerable_not_insufficient_count": answerable_not_insufficient_count,
        "no_answer_count": no_answer_count,
        "no_answer_strict_abstention_count": no_answer_strict_abstention_count,
        "latency_p95_ms": 1.0,
        "index_build_seconds": 1.0,
        "telemetry_asserted_count": case_count,
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
    }


def _gate_by_name(gates: list[dict[str, object]], name: str) -> dict[str, object]:
    return next(gate for gate in gates if gate["name"] == name)


def test_v7_strict_development_gate_requires_all_answerable_but_holdout_keeps_23_of_24():
    strict_policy = {
        "expected_no_answer_case_count": 36,
        "expected_answerable_case_count": 144,
        "allowed_false_insufficient_count": 0,
    }
    development_metrics = _gate_test_metrics(
        case_count=180,
        answerable_count=144,
        answerable_not_insufficient_count=143,
        no_answer_count=36,
        no_answer_strict_abstention_count=36,
    )
    baseline_metrics = _gate_test_metrics(
        case_count=180,
        answerable_count=144,
        answerable_not_insufficient_count=144,
        no_answer_count=36,
        no_answer_strict_abstention_count=36,
    )

    failed = _candidate_gates(
        split="development",
        metrics=development_metrics,
        baseline_metrics=baseline_metrics,
        development_gate_policy=strict_policy,
    )
    answerable_gate = _gate_by_name(
        failed,
        "answerable_not_false_insufficient",
    )
    assert answerable_gate["passed"] is False
    assert answerable_gate["expected"] == "144 of 144"
    assert _gate_by_name(failed, "no_answer_strict_abstention")["passed"] is True

    development_metrics["answerable_not_insufficient_count"] = 144
    passed = _candidate_gates(
        split="development",
        metrics=development_metrics,
        baseline_metrics=baseline_metrics,
        development_gate_policy=strict_policy,
    )
    assert _gate_by_name(passed, "answerable_not_false_insufficient")["passed"] is True

    holdout_metrics = _gate_test_metrics(
        case_count=30,
        answerable_count=24,
        answerable_not_insufficient_count=23,
        no_answer_count=6,
        no_answer_strict_abstention_count=6,
    )
    holdout = _candidate_gates(
        split="holdout",
        metrics=holdout_metrics,
        baseline_metrics=holdout_metrics,
        development_gate_policy=strict_policy,
    )
    holdout_answerable_gate = _gate_by_name(
        holdout,
        "answerable_not_false_insufficient",
    )
    assert holdout_answerable_gate["passed"] is True
    assert holdout_answerable_gate["expected"] == "at least 23 of 24"


def test_retrieval_eval_v1_is_frozen_balanced_and_truth_scoped(dataset):
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))

    assert dataset.dataset_id == "retrieval-eval-v1"
    assert len(dataset.cases) == 60
    assert dataset.dataset_selector_resolution_rate == 1.0
    assert freeze["dataset_bytes"] == len(DATASET_PATH.read_bytes())
    assert freeze["dataset_sha256"] == hashlib.sha256(
        DATASET_PATH.read_bytes()
    ).hexdigest()
    assert raw["data_scope"] == "test"
    assert raw["synthetic"] is True
    assert raw["formal_knowledge_quality_evidence"] is False
    authorization = raw["source_authorizations"]["eduagent-rag-demo-derived"]
    assert authorization["authority"] == (
        "explicit user authorization in the Stage 6 implementation request"
    )
    assert "project-owned" not in json.dumps(raw, ensure_ascii=False)

    counts = {
        (split, group): sum(
            case.split == split and case.group == group for case in dataset.cases
        )
        for split in ("development", "holdout")
        for group in (
            "exact_term",
            "code_symbol",
            "semantic_paraphrase",
            "cross_chapter",
            "no_answer",
        )
    }
    assert set(counts.values()) == {6}


def test_required_points_are_strictly_supported_and_no_answer_points_are_not(
    dataset,
    knowledge_base,
):
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    chunks = {
        selector_id: knowledge_base.resolve_selector(selector)
        for selector_id, selector in raw["canonical_selectors"].items()
    }
    assert all(chunks.values())

    unsupported_answerable = []
    supported_no_answer = []
    for raw_case in raw["cases"]:
        if raw_case["expected_knowledge_insufficient"]:
            for point in raw_case["required_points"]:
                if any(
                    point_supported_by_blob(
                        point,
                        f"{chunk.content} {chunk.excerpt}",
                    )
                    for chunk in chunks.values()
                ):
                    supported_no_answer.append((raw_case["case_id"], point))
            continue
        relevant = [
            chunks[selector_id]
            for selector_id in raw_case["canonical_selector_ids"]
        ]
        for point in raw_case["required_points"]:
            if not any(
                point_supported_by_blob(
                    point,
                    f"{chunk.content} {chunk.excerpt}",
                )
                for chunk in relevant
            ):
                unsupported_answerable.append((raw_case["case_id"], point))

    assert unsupported_answerable == []
    assert supported_no_answer == []
    assert sum(case.group == "no_answer" for case in dataset.cases) == 12


def test_dataset_tampering_is_rejected_before_evaluation(tmp_path, knowledge_base):
    tampered = tmp_path / "retrieval-eval-v1.json"
    tampered.write_bytes(DATASET_PATH.read_bytes() + b"\n")

    with pytest.raises(EvaluationDataError, match="evaluation_dataset_hash_mismatch"):
        load_evaluation_dataset(
            tampered,
            freeze_path=FREEZE_PATH,
            knowledge_base=knowledge_base,
        )


def test_v2_requires_runtime_lineage_and_v1_gates_cannot_be_lowered(
    tmp_path,
    knowledge_base,
):
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    raw["dataset_id"] = "retrieval-eval-v2"
    raw["dataset_version"] = "2"
    development_cases = [
        item for item in raw["cases"] if item["split"] == "development"
    ]
    raw["cases"].extend(
        {
            **item,
            "case_id": f"{item['case_id']}-v2-regression",
        }
        for item in development_cases
    )
    dataset_path = tmp_path / "retrieval-eval-v2.json"
    dataset_bytes = (
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    dataset_path.write_bytes(dataset_bytes)
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v2",
            "dataset_version": "2",
            "dataset_path": dataset_path.name,
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        }
    )
    freeze["partition_policy"].pop("groups_per_split")
    freeze["partition_policy"].update(
        {
            "development_case_count": 60,
            "holdout_case_count": 30,
            "groups_by_split": {
                "development": {group: 12 for group in (
                    "exact_term",
                    "code_symbol",
                    "semantic_paraphrase",
                    "cross_chapter",
                    "no_answer",
                )},
                "holdout": {group: 6 for group in (
                    "exact_term",
                    "code_symbol",
                    "semantic_paraphrase",
                    "cross_chapter",
                    "no_answer",
                )},
            },
        }
    )
    freeze_path = tmp_path / "retrieval-eval-v2.freeze.json"
    freeze_path.write_text(
        json.dumps(freeze, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(
        EvaluationDataError,
        match="required_mapping_missing:version_history",
    ):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=knowledge_base,
        )

    v1_dataset_path = tmp_path / "retrieval-eval-v1.json"
    v1_dataset_path.write_bytes(DATASET_PATH.read_bytes())
    v1_freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    v1_freeze["gates"]["global_mrr_at_5_minimum_delta"] = 0.09
    v1_freeze_path = tmp_path / "retrieval-eval-v1.freeze.json"
    v1_freeze_path.write_bytes(
        (
            json.dumps(v1_freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    with pytest.raises(
        EvaluationDataError,
        match="evaluation_gate_policy_cannot_lower_v1",
    ):
        load_evaluation_dataset(
            v1_dataset_path,
            freeze_path=v1_freeze_path,
            knowledge_base=knowledge_base,
        )


def test_frozen_keyword_baseline_hash_and_identity_are_verified(dataset, baseline):
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))

    assert freeze["keyword_baseline"]["sha256"] == hashlib.sha256(
        BASELINE_PATH.read_bytes()
    ).hexdigest()
    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_sha256"] == dataset.sha256
    assert baseline["splits"]["development"]["metrics"]["global"] == {
        "case_count": 24,
        "mrr_at_5": 0.666667,
        "recall_at_3": 0.625,
        "citation_accuracy": 0.666667,
    }


def test_development_attempt_history_and_remediation_pass_are_frozen():
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    evidence_path = EVAL_ROOT / freeze["development_result"]["report_path"]
    attempts = freeze["development_attempts"]
    disposition = freeze["version_disposition"]

    assert freeze["candidate_parameters"]["low_confidence_calibration"] == {
        "allowed_split": "development",
        "holdout_labels_allowed": False,
        "metric": "max_vector_cosine",
        "candidate_minimum": 0.475,
        "status": "FROZEN_AFTER_DEVELOPMENT_CALIBRATION",
    }
    # The v1 evidence is immutable.  Reconstruct its historical config from
    # the explicit legacy snapshot rather than stripping fields from the
    # current v2 candidate configuration.
    historical_config = json.loads(
        json.dumps(LEGACY_HYBRID_RETRIEVAL_CONFIG_V1)
    )
    historical_config["vector"] = {
        "algorithm": "exact-cosine",
        "dimensions": 512,
    }
    historical_config["confidence"].pop("semantic_only_ambiguity")
    historical_config["confidence"].pop("trusted_lexical_support")
    assert historical_config["confidence"] == {
        "metric": "max_vector_cosine",
        "minimum": 0.475,
        "calibration_split": "development",
        "status": "FROZEN_AFTER_DEVELOPMENT_CALIBRATION",
    }
    config_canonical = json.dumps(
        historical_config,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert hashlib.sha256(config_canonical).hexdigest() == (
        freeze["candidate_parameters"]["config_canonical_sha256"]
    )
    assert freeze["development_result"]["status"] == "PASS"
    assert freeze["development_result"]["holdout_status"] == "NOT_RUN"
    assert freeze["development_result"]["calibration_decision"] == {
        "minimum_before": 0.45,
        "minimum_after": 0.475,
        "status": "FROZEN_AFTER_DEVELOPMENT_CALIBRATION",
        "ranking_parameters_changed": True,
    }
    assert [attempt["status"] for attempt in attempts] == ["FAIL", "PASS"]
    assert attempts[0]["candidate_signature"] == (
        "sha256:70f1b261c619e00154ff82c725cc026a69d25374c2e5edc1ccfd14f35fe7c855"
    )
    assert attempts[0]["failed_gates"] == [
        "code_symbol_mrr_at_5_non_regression",
        "code_symbol_citation_accuracy_non_regression",
        "no_answer_strict_abstention",
    ]
    legacy_evidence = EVAL_ROOT / attempts[0]["report_path"]
    assert hashlib.sha256(legacy_evidence.read_bytes()).hexdigest() == (
        attempts[0]["report_sha256"]
    )
    assert attempts[1]["candidate_signature"] == (
        freeze["development_result"]["candidate_signature_at_execution"]
    )
    assert attempts[1]["failed_gates"] == []
    assert hashlib.sha256(evidence_path.read_bytes()).hexdigest() == (
        freeze["development_result"]["report_sha256"]
    )
    assert freeze["development_result"]["state_path"] == STATE_PATH.name
    assert hashlib.sha256(DEVELOPMENT_PASS_STATE_PATH.read_bytes()).hexdigest() == (
        freeze["development_result"]["state_sha256"]
    )
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    assert state["contract_version"] == "knowledge.retrieval-eval-state.v2"
    assert state["development_status"] == "PASS"
    assert state["evaluation_version_status"] == "CLOSED_PRE_HOLDOUT"
    assert state["holdout_status"] == "BLOCKED_BEFORE_RESERVATION"
    assert state["candidate_signature"] == (
        freeze["development_result"]["candidate_signature_at_execution"]
    )
    assert state["evaluation_definition_sha256"] == (
        freeze["development_result"]["evaluation_definition_sha256"]
    )
    assert [
        attempt["report_sha256"]
        for attempt in state["development_attempts"]
    ] == [
        attempts[0]["report_canonical_json_sha256"],
        attempts[1]["report_canonical_json_sha256"],
    ]
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["candidate_signature"] == state["candidate_signature"]
    assert evidence["status"] == "PASS"
    assert all(gate["passed"] for gate in evidence["gates"])
    assert evidence["metrics"]["groups"]["code_symbol"] == {
        "case_count": 6,
        "mrr_at_5": 1.0,
        "recall_at_3": 1.0,
        "citation_accuracy": 1.0,
    }
    assert evidence["metrics"]["no_answer_strict_abstention_count"] == 6
    assert evidence["metrics"]["answerable_not_insufficient_count"] == 24
    canonical = json.dumps(
        evidence,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert hashlib.sha256(canonical).hexdigest() == (
        freeze["development_result"]["report_canonical_json_sha256"]
    )
    assert disposition["development"] == "PASS_AS_EXECUTED"
    assert disposition["candidate"] == "DISQUALIFIED_PRE_HOLDOUT"
    assert disposition["status"] == "CLOSED_PRE_HOLDOUT"
    assert disposition["next_dataset_id"] == "retrieval-eval-v2"
    assert disposition["holdout"] == {
        "status": "NOT_RUN",
        "reservation_created": False,
        "execution_started": False,
        "report_created": False,
        "consumed": False,
    }
    assert hashlib.sha256(STATE_PATH.read_bytes()).hexdigest() == (
        disposition["closed_state_sha256"]
    )
    assert hashlib.sha256(PRE_HOLDOUT_BLOCKER_PATH.read_bytes()).hexdigest() == (
        disposition["blocker_report_sha256"]
    )
    assert (
        state["pre_holdout_closure"]["blocker_report_sha256"]
        == disposition["blocker_report_sha256"]
    )
    assert "holdout_reservation" not in state
    assert "holdout_report_sha256" not in state
    assert "holdout" not in state


def test_pre_holdout_closure_is_append_only_and_v1_holdout_cannot_be_reserved(
    tmp_path,
    dataset,
):
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    blocker = json.loads(PRE_HOLDOUT_BLOCKER_PATH.read_text(encoding="utf-8"))
    state_copy = tmp_path / STATE_PATH.name
    state_copy.write_bytes(STATE_PATH.read_bytes())
    before = state_copy.read_bytes()

    assert dataset.evaluation_definition_sha256 == (
        freeze["development_result"]["evaluation_definition_sha256"]
    )
    assert blocker["development_attempt"]["status"] == "PASS_AS_EXECUTED"
    assert blocker["version_disposition"] == {
        "development": "PASS_AS_EXECUTED",
        "candidate": "DISQUALIFIED_PRE_HOLDOUT",
        "status": "CLOSED_PRE_HOLDOUT",
        "next_dataset_id": "retrieval-eval-v2",
    }
    assert blocker["holdout"] == {
        "status": "NOT_RUN",
        "reservation_created": False,
        "execution_started": False,
        "report_created": False,
        "consumed": False,
    }

    with pytest.raises(
        EvaluationOrderError,
        match="holdout_already_consumed_requires_next_dataset_version",
    ):
        reserve_holdout(
            state_copy,
            dataset=dataset,
            candidate_signature=blocker["candidate_signature"],
            baseline_sha256=freeze["keyword_baseline"]["sha256"],
        )
    assert state_copy.read_bytes() == before


def test_perfect_development_candidate_passes_all_frozen_gates(dataset, baseline):
    report = evaluate_split(
        dataset,
        split="development",
        searcher=_PerfectSearcher(dataset),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=12.5,
    )

    assert report["status"] == "PASS"
    assert all(gate["passed"] for gate in report["gates"])
    assert report["metrics"]["no_answer_strict_abstention_count"] == 6
    assert report["metrics"]["answerable_not_insufficient_count"] == 24
    assert report["metrics"]["runtime_network_dispatch_count"] == 0
    assert report["metrics"]["external_call_count"] == 0
    assert report["metrics"]["external_cost_usd"] == 0


def test_keyword_fallback_is_excluded_from_hybrid_success_metrics(
    dataset,
    baseline,
):
    report = evaluate_split(
        dataset,
        split="development",
        searcher=_FallbackSearcher(dataset),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=1.0,
    )

    assert report["status"] == "FAIL"
    assert report["metrics"]["fallback_count"] == 24
    assert report["metrics"]["global"]["mrr_at_5"] == 0.0
    assert report["metrics"]["global"]["recall_at_3"] == 0.0


def test_holdout_is_single_use_and_requires_same_candidate_development_pass(
    tmp_path,
    state_dataset,
    state_baseline,
):
    dataset = state_dataset
    baseline = state_baseline
    state_path = tmp_path / "state.json"
    signature = "sha256:" + "1" * 64
    with pytest.raises(
        EvaluationOrderError,
        match="development_must_pass_before_holdout",
    ):
        reserve_holdout(
            state_path,
            dataset=dataset,
            candidate_signature=signature,
        )

    development = evaluate_split(
        dataset,
        split="development",
        searcher=_PerfectSearcher(dataset),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=2.0,
    )
    development["candidate_signature"] = signature
    reserved = reserve_development(
        state_path,
        dataset=dataset,
        candidate_signature=signature,
    )
    record_evaluation_state(
        state_path,
        dataset=dataset,
        candidate_signature=signature,
        report=development,
        reservation_id=reserved["development_reservation"],
    )
    with pytest.raises(
        EvaluationOrderError,
        match="development_pass_freezes_candidate",
    ):
        reserve_development(
            state_path,
            dataset=dataset,
            candidate_signature="sha256:" + "2" * 64,
        )
    state = reserve_holdout(
        state_path,
        dataset=dataset,
        candidate_signature=signature,
    )
    assert state["holdout_status"] == "RESERVED"

    with pytest.raises(
        EvaluationOrderError,
        match="holdout_already_consumed_requires_next_dataset_version",
    ):
        reserve_holdout(
            state_path,
            dataset=dataset,
            candidate_signature=signature,
        )
    with pytest.raises(
        EvaluationOrderError,
        match="candidate_changed_after_development_pass",
    ):
        reserve_holdout(
            state_path,
            dataset=dataset,
            candidate_signature="sha256:" + "2" * 64,
        )

    with pytest.raises(
        EvaluationOrderError,
        match="development_locked_after_holdout_reservation",
    ):
        reserve_development(
            state_path,
            dataset=dataset,
            candidate_signature="sha256:" + "2" * 64,
        )

    holdout_report = {
        "contract_version": "knowledge.retrieval-eval-report.v1",
        "evaluation_kind": "candidate",
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "candidate_signature": signature,
        "split": "holdout",
        "status": "PASS",
        "gates": [{"name": "state-machine-only", "passed": True}],
    }
    completed = record_evaluation_state(
        state_path,
        dataset=dataset,
        candidate_signature=signature,
        report=holdout_report,
        reservation_id=state["holdout_reservation"],
    )
    assert completed["holdout_status"] == "PASS"
    with pytest.raises(
        EvaluationOrderError,
        match="holdout_must_be_reserved_before_recording",
    ):
        record_evaluation_state(
            state_path,
            dataset=dataset,
            candidate_signature=signature,
            report=holdout_report,
            reservation_id=state["holdout_reservation"],
        )


def test_failed_development_is_append_only_and_allows_only_new_candidate(
    tmp_path,
    state_dataset,
    state_baseline,
):
    dataset = state_dataset
    baseline = state_baseline
    state_path = tmp_path / "state.json"
    first_signature = "sha256:" + "1" * 64
    second_signature = "sha256:" + "2" * 64
    failed = evaluate_split(
        dataset,
        split="development",
        searcher=_FallbackSearcher(dataset),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=1.0,
    )
    failed["candidate_signature"] = first_signature
    first = reserve_development(
        state_path,
        dataset=dataset,
        candidate_signature=first_signature,
    )
    recorded = record_evaluation_state(
        state_path,
        dataset=dataset,
        candidate_signature=first_signature,
        report=failed,
        reservation_id=first["development_reservation"],
    )
    first_report_sha256 = recorded["development_attempts"][0]["report_sha256"]

    with pytest.raises(
        EvaluationOrderError,
        match="development_candidate_already_consumed",
    ):
        reserve_development(
            state_path,
            dataset=dataset,
            candidate_signature=first_signature,
        )

    second = reserve_development(
        state_path,
        dataset=dataset,
        candidate_signature=second_signature,
    )
    assert second["contract_version"] == "knowledge.retrieval-eval-state.v2"
    assert second["active_development_attempt"] == 2
    assert second["development_attempts"][0] == {
        "attempt_number": 1,
        "candidate_signature": first_signature,
        "status": "FAIL",
        "reservation_id": first["development_reservation"],
        "prior_state_sha256": first["development_attempts"][0][
            "prior_state_sha256"
        ],
        "report_sha256": first_report_sha256,
    }
    assert second["development_attempts"][1]["status"] == "RESERVED"


def test_legacy_v1_fail_migrates_to_attempt_one_without_overwriting_evidence(
    tmp_path,
    state_dataset,
):
    state_path = tmp_path / STATE_PATH.name
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    legacy_attempt = freeze["development_attempts"][0]
    legacy = {
        "contract_version": "knowledge.retrieval-eval-state.v1",
        "dataset_id": state_dataset.dataset_id,
        "dataset_version": state_dataset.dataset_version,
        "dataset_sha256": state_dataset.sha256,
        "candidate_signature": legacy_attempt["candidate_signature"],
        "development_status": legacy_attempt["status"],
        "development_report_sha256": (
            legacy_attempt["report_canonical_json_sha256"]
        ),
    }
    dataset = replace(
        state_dataset,
        sha256=legacy["dataset_sha256"],
    )
    state_path.write_text(
        json.dumps(legacy, ensure_ascii=False),
        encoding="utf-8",
    )
    new_signature = "sha256:" + "2" * 64

    migrated = reserve_development(
        state_path,
        dataset=dataset,
        candidate_signature=new_signature,
    )

    first = migrated["development_attempts"][0]
    assert migrated["contract_version"] == "knowledge.retrieval-eval-state.v2"
    assert migrated["migration"]["from_contract_version"] == (
        "knowledge.retrieval-eval-state.v1"
    )
    assert first == {
        "attempt_number": 1,
        "candidate_signature": legacy["candidate_signature"],
        "status": "FAIL",
        "origin": "migrated_v1",
        "report_sha256": legacy["development_report_sha256"],
    }
    assert migrated["development_attempts"][1]["attempt_number"] == 2
    assert migrated["development_attempts"][1]["candidate_signature"] == (
        new_signature
    )
    assert migrated["development_attempts"][1]["status"] == "RESERVED"


def test_state_lock_blocks_concurrent_or_unclean_holdout_reservation(
    tmp_path,
    state_dataset,
):
    state_path = tmp_path / "state.json"
    lock_path = state_path.with_suffix(".json.lock")
    lock_path.write_text("unclean", encoding="utf-8")

    with pytest.raises(
        EvaluationOrderError,
        match="evaluation_state_locked_or_unclean_requires_review",
    ):
        reserve_holdout(
            state_path,
            dataset=state_dataset,
            candidate_signature="sha256:" + "1" * 64,
        )


def test_candidate_signature_is_adapter_derived_and_implementation_bound(
    monkeypatch,
):
    with pytest.raises(
        EvaluationDataError,
        match="adapter_candidate_signature_invalid",
    ):
        adapter_candidate_signature(
            SimpleNamespace(candidate_signature="caller-controlled")
        )

    provider_signature = {
        "contract_version": "knowledge.embedding-signature.v1",
        "provider_role": "embedding",
        "mode": "local",
        "provider": "test",
        "model": "test",
        "revision": "test",
        "dimensions": 512,
        "document_serialization_version": "eduagent-bge-document-v2",
    }
    original_file_sha256 = retrieval_evaluation_adapter.file_sha256
    semantic_support_revision = {"value": "initial"}

    def implementation_sha256(path):
        digest = original_file_sha256(path)
        if path.name == "markdown_knowledge_service.py":
            return hashlib.sha256(
                (
                    digest
                    + semantic_support_revision["value"]
                ).encode("utf-8")
            ).hexdigest()
        return digest

    monkeypatch.setattr(
        retrieval_evaluation_adapter,
        "file_sha256",
        implementation_sha256,
    )
    first = _derive_candidate_signature(
        provider_signature=provider_signature,
        retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
        index_signature_sha256="a" * 64,
    )
    provider_drift = _derive_candidate_signature(
        provider_signature={
            **provider_signature,
            "document_serialization_version": "eduagent-bge-document-v1",
        },
        retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
        index_signature_sha256="a" * 64,
    )
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    config["query_rewrite"]["reason"] = "different-frozen-reason"
    # Candidate configuration is an exact frozen contract.  A partial drift
    # is rejected rather than producing a signature for an unsupported index
    # representation.
    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        _derive_candidate_signature(
            provider_signature=provider_signature,
            retrieval_config=config,
            index_signature_sha256="a" * 64,
        )
    semantic_support_revision["value"] = "changed"
    markdown_support_drift = _derive_candidate_signature(
        provider_signature=provider_signature,
        retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
        index_signature_sha256="a" * 64,
    )
    second = _derive_candidate_signature(
        provider_signature=provider_signature,
        retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
        index_signature_sha256="b" * 64,
    )
    assert adapter_candidate_signature(
        SimpleNamespace(candidate_signature=first)
    ) == first
    assert first.startswith("sha256:")
    assert first != second
    assert first != provider_drift
    assert first != markdown_support_drift


def test_candidate_search_input_has_no_relevance_or_expected_outcome(
    dataset,
    baseline,
):
    observed_fields = set()

    class LabelBlindSearcher:
        def search(self, query):
            observed_fields.update(vars(query))
            return SearchObservation(
                chunk_ids=(),
                knowledge_insufficient=True,
                latency_ms=1.0,
                strategy="label-blind-test",
                telemetry_asserted=True,
            )

    evaluate_split(
        dataset,
        split="development",
        searcher=LabelBlindSearcher(),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=1.0,
    )

    assert observed_fields == {
        "case_id",
        "query",
        "query_tags",
    }
    with pytest.raises(
        EvaluationDataError,
        match="candidate_adapter_not_frozen",
    ):
        load_adapter("malicious.module:label_leaking_factory")


def test_development_calibration_receipt_is_no_leak_and_state_independent(
    dataset,
    baseline,
    tmp_path,
):
    signature = "sha256:" + "a" * 64
    diagnostics: list[dict[str, object]] = []
    cases = {case.case_id: case for case in dataset.cases}
    observed_input_fields: set[str] = set()
    signals = {
        "contract_version": "knowledge.retrieval-decision-signals.v3",
        "positive_keyword_candidate_count": 1,
        "vector_candidate_count": 2,
        "max_vector_cosine": 0.49,
        "second_vector_cosine": 0.489,
        "top1_top2_vector_margin": 0.001,
        "vector_below_minimum": False,
        "trusted_lexical_support": True,
        "trusted_lexical_route": "dual_route_near_floor",
        "top_candidate_keyword_rank": 1,
        "top_candidate_vector_rank": 1,
        "top_candidate_keyword_score": 1.0,
        "top_candidate_vector_score": 0.49,
        "top_candidate_ascii_leaf_heading_anchor": False,
        "semantic_only_ambiguous": False,
        "meaningful_lexical_evidence": True,
        "lexical_evidence_strength": "strong",
        "weak_bigram_candidate_count": 0,
        "strong_lexical_candidate_count": 1,
        "query_strong_lexical_coverage": 1.0,
        "top_keyword_margin": 0.2,
        "keyword_vector_top1_agree": True,
        "top_candidate_complete_heading_match": False,
        "top_candidate_complete_materialized_technical_match": True,
        "top_candidate_rare_cjk_gram_match_count": 0,
        "complete_technical_materialized_candidate_count": 1,
        "unique_matching_weak_bigram_count": 0,
        "generic_single_weak_lexical_ood": False,
        "lexical_top1_guard_applied": False,
        "lexical_top1_guard_policy_id": None,
        "query_aspect_count": 1,
        "selected_aspect_ids": ["main"],
        "aspect_coverage_selection_applied": False,
        "final_selection_policy_id": "rrf-v1",
        "semantic_dense_certified": True,
        # The whitelist must discard arbitrary trace additions.
        "query": "never-export-this-query",
        "required_points": ["never-export-this-label"],
    }

    class SignalSearcher:
        def search(self, query):
            observed_input_fields.update(vars(query))
            case = cases[query.case_id]
            return SimpleNamespace(
                result=SimpleNamespace(
                    retrieved_chunk_ids=case.relevant_chunk_ids,
                    knowledge_insufficient=case.expected_knowledge_insufficient,
                ),
                latency_ms=2.5,
                strategy="bm25-exact-cosine-rrf",
                safety_reason_code="retrieval_supported",
                telemetry_asserted=True,
                runtime_network_dispatch_count=0,
                external_call_count=0,
                external_cost_usd=0.0,
                truth_dimensions={"retrieval_decision_signals": signals},
            )

    report = evaluate_split(
        dataset,
        split="development",
        searcher=SignalSearcher(),
        evaluation_kind="candidate",
        baseline_split=baseline["splits"]["development"],
        index_build_seconds=1.0,
        calibration_diagnostics=diagnostics,
    )
    report.update(
        {
            "candidate_signature": signature,
            "state_contract_version": "knowledge.retrieval-eval-state.v2",
            "evaluation_definition_sha256": dataset.evaluation_definition_sha256,
            "development_attempt_number": 1,
            "evaluation_reservation": "test-reservation",
            "baseline_sha256": "b" * 64,
        }
    )
    state_before = STATE_PATH.read_bytes()
    receipt = build_development_calibration_receipt(
        dataset=dataset,
        report=report,
        candidate_signature=signature,
        source_report_raw_sha256="c" * 64,
        diagnostics=diagnostics,
    )

    assert observed_input_fields == {"case_id", "query", "query_tags"}
    assert all("decision_signals" not in item for item in report["cases"])
    assert receipt["scope"] == {
        "split": "development",
        "development_truth_may_be_aggregated": True,
        "holdout_truth_accessed": False,
        "holdout_state_mutated": False,
        "candidate_parameter_mutated": False,
    }
    assert receipt["decision_signal_summary"][
        "decision_signals_available_count"
    ] == len(diagnostics)
    assert receipt["decision_signal_summary"][
        "semantic_only_ambiguous_count"
    ] == 0
    first_signals = receipt["cases"][0]["decision_signals"]
    assert first_signals["contract_version"] == (
        "knowledge.retrieval-decision-signals.v3"
    )
    assert first_signals["lexical_evidence_strength"] == "strong"
    assert first_signals["selected_aspect_ids"] == ["main"]
    serialized = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
    assert "never-export-this-query" not in serialized
    assert "never-export-this-label" not in serialized
    assert dataset.cases[0].query not in serialized
    assert dataset.cases[0].required_points[0] not in serialized
    assert STATE_PATH.read_bytes() == state_before

    receipt_path = tmp_path / "development-calibration.json"
    write_development_calibration_receipt(receipt_path, receipt)
    assert json.loads(receipt_path.read_text(encoding="utf-8")) == receipt
    with pytest.raises(
        EvaluationOrderError,
        match="development_calibration_receipt_already_exists",
    ):
        write_development_calibration_receipt(receipt_path, receipt)


def test_calibration_diagnostics_are_development_candidate_only(
    dataset,
    baseline,
):
    with pytest.raises(
        EvaluationDataError,
        match="calibration_diagnostics_development_candidate_only",
    ):
        evaluate_split(
            dataset,
            split="holdout",
            searcher=_PerfectSearcher(dataset),
            evaluation_kind="candidate",
            baseline_split=baseline["splits"]["holdout"],
            calibration_diagnostics=[],
        )


def test_optional_retrieval_lock_and_sbom_match_pinned_local_snapshot():
    locked = {
        line
        for line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    }
    assert locked == {
        "torch==2.9.1",
        "transformers==4.57.3",
        "numpy==2.3.3",
        "huggingface-hub==0.36.0",
        "safetensors==0.7.0",
        "tokenizers==0.22.1",
    }

    sbom = json.loads(SBOM_PATH.read_text(encoding="utf-8"))
    components = {item["name"]: item for item in sbom["components"]}
    assert components["bge-small-zh-v1.5"]["version"] == (
        "7999e1d3359715c523056ef9478215996d62a620"
    )
    assert components["bge-small-zh-v1.5"]["licenses"] == [
        {"license": {"id": "MIT"}}
    ]
    assert {
        name: components[name]["version"]
        for name in (
            "torch",
            "transformers",
            "numpy",
            "huggingface-hub",
            "safetensors",
            "tokenizers",
        )
    } == {
        "torch": "2.9.1",
        "transformers": "4.57.3",
        "numpy": "2.3.3",
        "huggingface-hub": "0.36.0",
        "safetensors": "0.7.0",
        "tokenizers": "0.22.1",
    }
    assert components["torch"]["properties"] == [
        {
            "name": "eduagent:observed-local-version",
            "value": "2.9.1+cu126",
        },
        {"name": "eduagent:acceptance-device", "value": "cpu"},
    ]
    model_files = {
        item["name"]: item for item in sbom["formulation"][0]["components"]
    }
    weights = model_files["model.safetensors"]
    assert weights["version"] == "95827648-bytes"
    assert weights["hashes"] == [
        {
            "alg": "SHA-256",
            "content": (
                "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
            ),
        }
    ]


class _PerfectSearcher:
    def __init__(self, dataset):
        self._cases = {case.case_id: case for case in dataset.cases}

    def search(self, query):
        case = self._cases[query.case_id]
        return SearchObservation(
            chunk_ids=case.relevant_chunk_ids,
            knowledge_insufficient=case.expected_knowledge_insufficient,
            latency_ms=10.0,
            strategy="bm25-exact-cosine-rrf",
            runtime_network_dispatch_count=0,
            external_call_count=0,
            external_cost_usd=0.0,
            telemetry_asserted=True,
        )


class _FallbackSearcher:
    def __init__(self, dataset):
        self._perfect = _PerfectSearcher(dataset)
        self._cases = {case.case_id: case for case in dataset.cases}

    def search(self, query):
        case = self._cases[query.case_id]
        if case.expected_knowledge_insufficient:
            return self._perfect.search(query)
        return SearchObservation(
            chunk_ids=case.relevant_chunk_ids,
            knowledge_insufficient=False,
            latency_ms=10.0,
            strategy="bm25-keyword-fallback",
            fallback_used=True,
            safety_reason_code="keyword_fallback_used",
            runtime_network_dispatch_count=0,
            external_call_count=0,
            external_cost_usd=0.0,
            telemetry_asserted=True,
        )
