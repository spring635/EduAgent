from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from app.services.retrieval_evaluation_service import (
    load_keyword_baseline_bundle,
)
from scripts import generate_retrieval_eval_v3


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V2_FREEZE_PATH = DATA_DIR / "retrieval-eval-v2.freeze.json"
V2_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v2-holdout-once.json"
)
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V3_FREEZE_PATH = DATA_DIR / "retrieval-eval-v3.freeze.json"
V3_BASELINE_PATH = DATA_DIR / "retrieval-eval-v3-keyword-baseline.json"
V3_DEVELOPMENT_REPORT_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v3-development-attempt-01.json"
)
V3_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v3-holdout-once.json"
)
V3_STATE_PATH = DATA_DIR / "retrieval-eval-v3.state.json"
GENERATOR_PATH = BACKEND_DIR / "scripts" / "generate_retrieval_eval_v3.py"
V3_INITIAL_DATA_FREEZE_SHA256 = (
    "0405585d54b19b9ecbd6bf98a703ced81d6cbe6958a00032bc4a91f6804b7a04"
)
V3_DATASET_SHA256 = (
    "53a35bad532fdf12bdf3fc9f3d215612748d1d7b0e08cae2937cc8a2bded941b"
)
V3_BASELINE_SHA256 = (
    "864c304ec2a7f832903fb18ff922876d0adb251286d63a6a0ef55b00d39eb3fb"
)
V3_CANDIDATE_SIGNATURE = (
    "sha256:7cd3660e5ab6184a9ec3bde4becfdd3fa458d2c0d7ed10c985d5463fa7f17e0d"
)
V3_CONFIG_SHA256 = (
    "66946722d5bf21a29a07547ddf71fa14160c5b447005920e3683b6e14436e5fe"
)
V3_INDEX_SIGNATURE_SHA256 = (
    "e122b0367d64e26bb737d23908132dea5578ce8b883830cd5331003db9ce2296"
)
V3_SBOM_SHA256 = (
    "1d63dc80897cc868c02f91ae405a237e5d524be443af12c41e415ac74eff5772"
)
V3_EVALUATION_DEFINITION_SHA256 = (
    "f620bbec2a728b1f6803ee819c94a7e4f8d125650214ea001bd935a96474b963"
)
V3_DEVELOPMENT_REPORT_RAW_SHA256 = (
    "cc71f284a3ba6f7b998e776eabb309949aff3beb5bf840243a1e93f3bba2d4c4"
)
V3_DEVELOPMENT_REPORT_CANONICAL_SHA256 = (
    "fa1731b5f7458cdd77e60d8333fe79621627ed7913adef13f65f519492e3c712"
)
V3_DEVELOPMENT_STATE_RAW_SHA256 = (
    "f66e898c22ad37244076d3e54a7162e00ad5d4e60451a97007ac613a515ac3b5"
)
V3_DEVELOPMENT_STATE_CANONICAL_SHA256 = (
    "867889a5d960b0a31f800689eea99292f1b1b640d38d9402c395eefb0061b3e2"
)
V3_HOLDOUT_RESERVATION_ID = (
    "043b75dbdb742ea3229638b8934be705a15c2b92102e69ca4b26fd0890f8f7f8"
)
V3_HOLDOUT_REPORT_RAW_SHA256 = (
    "bd5257b97f8c346d9a2d8f31a57f0eb33d09ddf1b2f4d51ed41c2b33cee3204f"
)
V3_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "6e09c4349df3786e4cb5041ddc248b6181facc44550c8b17840dee46bcfd047c"
)
V3_FINAL_STATE_RAW_SHA256 = (
    "bda8776c5784d0614eae027baa6947d71b37e230a33ad867ced67f26ed5e7f80"
)
V3_FINAL_STATE_CANONICAL_SHA256 = (
    "1aac439a868cb6143d289eb819d4db382cfac1b2aa1707c9f4d3ad79b827b9d5"
)
V3_ID_NAMESPACE = "retrieval-eval-v3-opaque-case-id-v1"
V3_ORDER_NAMESPACE = "retrieval-eval-v3-case-order-v1"
GROUPS = {
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
}
TRUTH_FIELDS = (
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


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _canonical_sha256(value: dict) -> str:
    return _sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def test_v3_frozen_artifacts_load_and_bind_raw_hashes():
    dataset = load_evaluation_dataset(
        V3_DATASET_PATH,
        freeze_path=V3_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V3_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V3_FREEZE_PATH,
    )
    freeze = _read_json(V3_FREEZE_PATH)

    assert dataset.dataset_id == "retrieval-eval-v3"
    assert dataset.dataset_version == "3"
    assert len(dataset.cases) == 120
    assert dataset.dataset_selector_resolution_rate == 1.0
    assert dataset.sha256 == V3_DATASET_SHA256
    assert (
        freeze["initial_data_freeze_sha256"]
        == V3_INITIAL_DATA_FREEZE_SHA256
    )
    assert _sha256(V3_BASELINE_PATH.read_bytes()) == V3_BASELINE_SHA256
    assert freeze["dataset_sha256"] == dataset.sha256
    assert freeze["dataset_bytes"] == len(V3_DATASET_PATH.read_bytes())
    assert freeze["keyword_baseline"]["sha256"] == _sha256(
        V3_BASELINE_PATH.read_bytes()
    )
    assert baseline["dataset_sha256"] == dataset.sha256
    assert all(
        b"\r\n" not in path.read_bytes()
        for path in (
            V3_DATASET_PATH,
            V3_FREEZE_PATH,
            V3_BASELINE_PATH,
            V3_DEVELOPMENT_REPORT_PATH,
            V3_HOLDOUT_REPORT_PATH,
            V3_STATE_PATH,
        )
    )


def test_v3_inherits_all_consumed_v2_truth_into_development():
    v2 = _read_json(V2_DATASET_PATH)
    v3 = _read_json(V3_DATASET_PATH)
    source_sha256 = _sha256(V2_DATASET_PATH.read_bytes())
    source_by_id = {case["case_id"]: case for case in v2["cases"]}
    inherited = [
        case
        for case in v3["cases"]
        if case["lineage"].get("source_dataset_id")
        == "retrieval-eval-v2"
    ]

    assert len(inherited) == 90
    assert {
        case["lineage"]["source_case_id"] for case in inherited
    } == set(source_by_id)
    for case in inherited:
        lineage = case["lineage"]
        source = source_by_id[lineage["source_case_id"]]
        assert case["split"] == "development"
        assert lineage["source_dataset_sha256"] == source_sha256
        assert lineage["source_split"] == source["split"]
        assert lineage["query_and_truth_transformation"] == "none"
        assert all(case[field] == source[field] for field in TRUTH_FIELDS)


def test_v3_partition_and_new_holdout_population_are_frozen():
    raw = _read_json(V3_DATASET_PATH)
    freeze = _read_json(V3_FREEZE_PATH)
    counts = Counter(
        (case["split"], case["group"]) for case in raw["cases"]
    )
    new_cases = [
        case
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id") is None
    ]

    assert counts == Counter(
        {
            **{("development", group): 18 for group in GROUPS},
            **{("holdout", group): 6 for group in GROUPS},
        }
    )
    assert len(new_cases) == 30
    assert {case["split"] for case in new_cases} == {"holdout"}
    assert Counter(case["group"] for case in new_cases) == Counter(
        {group: 6 for group in GROUPS}
    )
    assert all(
        case["lineage"]["prior_dataset_case_id"] is None
        and case["lineage"]["prior_query_reuse"] is False
        for case in new_cases
    )
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {group: 18 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }
    assert freeze["gates"] == _read_json(V2_FREEZE_PATH)["gates"]


def test_v3_source_freeze_and_version_history_bind_consumed_failure():
    raw = _read_json(V3_DATASET_PATH)
    freeze = _read_json(V3_FREEZE_PATH)
    history = raw["version_history"]
    source_freeze_sha256 = (
        "ea721299a44cf9f090ef471627e37c3743eebccdf4c9a838e1ed14f35e8b18e5"
    )

    assert _sha256(V2_FREEZE_PATH.read_bytes()) == source_freeze_sha256
    assert history == {
        "source_dataset_id": "retrieval-eval-v2",
        "source_dataset_sha256": _sha256(V2_DATASET_PATH.read_bytes()),
        "source_freeze_sha256": source_freeze_sha256,
        "source_case_count": 90,
        "source_development_case_count": 60,
        "source_holdout_case_count": 30,
        "source_evaluation_version_status": "HOLDOUT_FAIL",
        "source_holdout_disposition": "FAIL",
        "source_holdout_consumed": True,
        "inherited_source_development_case_count": 60,
        "inherited_source_holdout_case_count": 30,
        "new_development_case_count": 0,
        "new_holdout_case_count": 30,
    }
    assert freeze["prior_version_history"]["retrieval_eval_v2"][
        "freeze_sha256"
    ] == source_freeze_sha256
    assert freeze["version_disposition"] == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": V3_HOLDOUT_RESERVATION_ID,
            "report_path": "evidence/retrieval-eval-v3-holdout-once.json",
        },
    }


def test_v3_case_ids_and_order_are_opaque_and_candidate_safe():
    raw = _read_json(V3_DATASET_PATH)
    policy = raw["opaque_case_identity_policy"]
    logical_keys = [
        case["lineage"]["evaluator_case_key"] for case in raw["cases"]
    ]
    expected_order = sorted(
        logical_keys,
        key=lambda key: _sha256(f"{V3_ORDER_NAMESPACE}\0{key}"),
    )

    assert policy["candidate_visible_fields"] == [
        "case_id",
        "query",
        "query_tags",
    ]
    assert policy["prohibited_id_dimensions"] == [
        "split",
        "group",
        "answerability",
        "source_split",
    ]
    assert logical_keys == expected_order
    for case in raw["cases"]:
        logical_key = case["lineage"]["evaluator_case_key"]
        assert case["case_id"] == (
            "v3-case-"
            + _sha256(f"{V3_ID_NAMESPACE}\0{logical_key}")[:16]
        )
        assert case["split"] not in case["case_id"]
        assert case["group"] not in case["case_id"]


def test_v3_query_audit_covers_recursive_history_without_duplicates():
    raw = _read_json(V3_DATASET_PATH)
    audit = raw["version_query_audit"]
    new_case_ids = {
        case["case_id"]
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id") is None
    }

    assert audit["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
    ]
    assert audit["historical_case_count"] == 150
    assert audit["new_development_case_count"] == 0
    assert audit["new_holdout_case_count"] == 30
    assert {
        item["case_id"] for item in audit["cases"]
    } == new_case_ids
    assert len(
        {item["normalized_query_sha256"] for item in audit["cases"]}
    ) == 30
    assert len({item["template_sha256"] for item in audit["cases"]}) == 30
    assert audit["normalized_query"]["historical_collision_count"] == 0
    assert audit["normalized_query"]["internal_collision_count"] == 0
    assert audit["template"]["historical_collision_count"] == 0
    assert audit["template"]["internal_collision_count"] == 0
    assert audit["near_duplicate"]["reject_at_or_above"] == 0.55
    assert audit["near_duplicate"]["maximum_historical_similarity"] == (
        0.433333
    )
    assert audit["near_duplicate"]["maximum_internal_similarity"] == (
        0.088889
    )
    assert audit["near_duplicate"]["status"] == "PASS"


def test_v3_keyword_baseline_aggregate_metrics_are_frozen():
    baseline = _read_json(V3_BASELINE_PATH)
    development = baseline["splits"]["development"]["metrics"]
    holdout = baseline["splits"]["holdout"]["metrics"]

    assert development["global"] == {
        "case_count": 72,
        "citation_accuracy": 0.680556,
        "mrr_at_5": 0.6875,
        "recall_at_3": 0.652778,
    }
    assert development["no_answer_strict_abstention_count"] == 18
    assert development["answerable_not_insufficient_count"] == 22
    assert holdout["global"] == {
        "case_count": 24,
        "citation_accuracy": 0.666667,
        "mrr_at_5": 0.666667,
        "recall_at_3": 0.645833,
    }
    assert holdout["no_answer_strict_abstention_count"] == 6
    assert holdout["answerable_not_insufficient_count"] == 4
    assert development["dataset_selector_resolution_rate"] == 1.0
    assert holdout["dataset_selector_resolution_rate"] == 1.0


def test_v3_development_pass_evidence_and_candidate_freeze_are_hash_bound():
    freeze = _read_json(V3_FREEZE_PATH)
    report = _read_json(V3_DEVELOPMENT_REPORT_PATH)
    state = _read_json(V3_STATE_PATH)
    attempt = freeze["development_attempts"][0]
    result = freeze["development_result"]
    candidate_freeze = result["candidate_freeze"]

    assert freeze["initial_data_freeze_sha256"] == (
        V3_INITIAL_DATA_FREEZE_SHA256
    )
    assert freeze["development_attempts"] == [
        {
            "attempt_number": 1,
            "status": "PASS",
            "candidate_signature": V3_CANDIDATE_SIGNATURE,
            "report_path": (
                "evidence/retrieval-eval-v3-development-attempt-01.json"
            ),
            "report_sha256": V3_DEVELOPMENT_REPORT_RAW_SHA256,
            "report_canonical_json_sha256": (
                V3_DEVELOPMENT_REPORT_CANONICAL_SHA256
            ),
            "failed_gates": [],
        }
    ]
    assert result["status"] == "PASS"
    assert result["holdout_status"] == "FAIL"
    assert result["candidate_signature_at_execution"] == (
        V3_CANDIDATE_SIGNATURE
    )
    assert result["evaluation_definition_sha256"] == (
        V3_EVALUATION_DEFINITION_SHA256
    )
    assert result["development_attempt_number"] == 1
    assert result["report_sha256"] == V3_DEVELOPMENT_REPORT_RAW_SHA256
    assert result["report_canonical_json_sha256"] == (
        V3_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert result["state_sha256"] == V3_DEVELOPMENT_STATE_RAW_SHA256
    assert result["failed_gates"] == []
    assert candidate_freeze == {
        "retrieval_config_canonical_sha256": V3_CONFIG_SHA256,
        "embedding_model": "BAAI/bge-small-zh-v1.5",
        "embedding_revision": (
            "7999e1d3359715c523056ef9478215996d62a620"
        ),
        "embedding_weights_sha256": (
            "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
        ),
        "query_serialization_version": "eduagent-bge-query-v2",
        "query_code_token_emphasis": (
            "repeat-inline-code-literals-twice-v1"
        ),
        "dependency_sbom_path": "retrieval-sbom-v1.json",
        "dependency_sbom_sha256": V3_SBOM_SHA256,
        "active_index_signature_sha256": V3_INDEX_SIGNATURE_SHA256,
        "evaluation_definition_sha256": V3_EVALUATION_DEFINITION_SHA256,
    }

    assert _sha256(V3_DEVELOPMENT_REPORT_PATH.read_bytes()) == (
        V3_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert _canonical_sha256(report) == (
        V3_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert attempt["report_sha256"] == _sha256(
        V3_DEVELOPMENT_REPORT_PATH.read_bytes()
    )
    assert report["status"] == "PASS"
    assert report["candidate_signature"] == V3_CANDIDATE_SIGNATURE
    assert report["evaluation_definition_sha256"] == (
        V3_EVALUATION_DEFINITION_SHA256
    )

    state_attempt = state["development_attempts"][0]
    assert state["development_status"] == "PASS"
    assert state["candidate_signature"] == V3_CANDIDATE_SIGNATURE
    assert state["evaluation_definition_sha256"] == (
        V3_EVALUATION_DEFINITION_SHA256
    )
    assert state_attempt["candidate_signature"] == V3_CANDIDATE_SIGNATURE
    assert state_attempt["report_raw_sha256"] == (
        V3_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert state_attempt["report_canonical_json_sha256"] == (
        V3_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert state["holdout"]["prior_state_sha256"] == (
        V3_DEVELOPMENT_STATE_CANONICAL_SHA256
    )
    assert state["holdout"]["report_raw_sha256"] == (
        V3_HOLDOUT_REPORT_RAW_SHA256
    )
    assert state["holdout"]["report_canonical_json_sha256"] == (
        V3_HOLDOUT_REPORT_CANONICAL_SHA256
    )


def test_v3_development_pass_metrics_and_every_gate_pass():
    report = _read_json(V3_DEVELOPMENT_REPORT_PATH)
    metrics = report["metrics"]

    assert report["split"] == "development"
    assert report["development_attempt_number"] == 1
    assert metrics["case_count"] == 90
    assert metrics["answerable_count"] == 72
    assert metrics["answerable_not_insufficient_count"] == 72
    assert metrics["no_answer_count"] == 18
    assert metrics["no_answer_strict_abstention_count"] == 18
    assert metrics["dataset_selector_resolution_rate"] == 1.0
    assert metrics["returned_selector_resolution_rate"] == 1.0
    assert metrics["runtime_network_dispatch_count"] == 0
    assert metrics["external_call_count"] == 0
    assert metrics["external_cost_usd"] == 0.0
    assert metrics["telemetry_asserted_count"] == 90
    assert metrics["global"]["case_count"] == 72
    assert {
        group: group_metrics["case_count"]
        for group, group_metrics in metrics["groups"].items()
    } == {
        "exact_term": 18,
        "code_symbol": 18,
        "semantic_paraphrase": 18,
        "cross_chapter": 18,
    }
    assert len(report["gates"]) == 22
    assert all(gate["passed"] is True for gate in report["gates"])
    assert {gate["name"] for gate in report["gates"]} >= {
        "canonical_selector_resolution",
        "global_mrr_at_5_delta",
        "global_recall_at_3_delta",
        "semantic_mrr_at_5_delta",
        "semantic_recall_at_3_delta",
        "cross_chapter_recall_at_3_delta",
        "exact_term_mrr_at_5_non_regression",
        "code_symbol_mrr_at_5_non_regression",
        "citation_accuracy_non_regression",
        "no_answer_strict_abstention",
        "answerable_not_false_insufficient",
        "cpu_latency_p95",
        "five_chunk_index_build",
        "runtime_network_dispatch_zero",
        "external_calls_zero",
        "external_cost_zero",
        "holdout_not_consumed_by_development",
    }


def test_v3_unique_holdout_failure_is_consumed_and_fully_hash_bound():
    freeze = _read_json(V3_FREEZE_PATH)
    report = _read_json(V3_HOLDOUT_REPORT_PATH)
    state = _read_json(V3_STATE_PATH)
    result = freeze["holdout_result"]
    failed_gate_names = {
        gate["name"] for gate in report["gates"] if not gate["passed"]
    }

    assert freeze["development_result"]["holdout_status"] == "FAIL"
    assert result == {
        "status": "FAIL",
        "consumed": True,
        "candidate_signature_at_execution": V3_CANDIDATE_SIGNATURE,
        "evaluation_definition_sha256": V3_EVALUATION_DEFINITION_SHA256,
        "development_attempt_number": 1,
        "reservation_id": V3_HOLDOUT_RESERVATION_ID,
        "report_path": "evidence/retrieval-eval-v3-holdout-once.json",
        "report_sha256": V3_HOLDOUT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V3_HOLDOUT_REPORT_CANONICAL_SHA256
        ),
        "state_path": "retrieval-eval-v3.state.json",
        "state_sha256": V3_FINAL_STATE_RAW_SHA256,
        "failed_gates": [
            "exact_term_mrr_at_5_non_regression",
            "exact_term_citation_accuracy_non_regression",
            "code_symbol_mrr_at_5_non_regression",
            "code_symbol_recall_at_3_non_regression",
            "code_symbol_citation_accuracy_non_regression",
            "answerable_not_false_insufficient",
        ],
        "no_answer_strict_abstention": "6/6",
        "answerable_not_false_insufficient": "22/24",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
    }
    assert freeze["version_disposition"] == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": V3_HOLDOUT_RESERVATION_ID,
            "report_path": "evidence/retrieval-eval-v3-holdout-once.json",
        },
    }

    assert _sha256(V3_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V3_HOLDOUT_REPORT_RAW_SHA256
    )
    assert _canonical_sha256(report) == V3_HOLDOUT_REPORT_CANONICAL_SHA256
    assert report["status"] == "FAIL"
    assert report["candidate_signature"] == V3_CANDIDATE_SIGNATURE
    assert report["evaluation_definition_sha256"] == (
        V3_EVALUATION_DEFINITION_SHA256
    )
    assert report["evaluation_reservation"] == V3_HOLDOUT_RESERVATION_ID
    assert len(failed_gate_names) == 6
    assert failed_gate_names == set(result["failed_gates"])

    metrics = report["metrics"]
    assert metrics["case_count"] == 30
    assert metrics["no_answer_count"] == 6
    assert metrics["no_answer_strict_abstention_count"] == 6
    assert metrics["answerable_count"] == 24
    assert metrics["answerable_not_insufficient_count"] == 22
    assert metrics["runtime_network_dispatch_count"] == 0
    assert metrics["external_call_count"] == 0
    assert metrics["external_cost_usd"] == 0.0
    assert metrics["telemetry_asserted_count"] == 30

    assert _sha256(V3_STATE_PATH.read_bytes()) == V3_FINAL_STATE_RAW_SHA256
    assert _canonical_sha256(state) == V3_FINAL_STATE_CANONICAL_SHA256
    assert state["holdout_status"] == "FAIL"
    assert state["holdout_reservation"] == V3_HOLDOUT_RESERVATION_ID
    assert state["holdout"]["status"] == "FAIL"
    assert state["holdout"]["candidate_signature"] == (
        V3_CANDIDATE_SIGNATURE
    )
    assert state["holdout"]["report_raw_sha256"] == (
        V3_HOLDOUT_REPORT_RAW_SHA256
    )
    assert state["holdout"]["report_canonical_json_sha256"] == (
        V3_HOLDOUT_REPORT_CANONICAL_SHA256
    )


def test_v3_freeze_preserves_v2_consumed_holdout_failure():
    freeze = _read_json(V3_FREEZE_PATH)
    v2_freeze = _read_json(V2_FREEZE_PATH)
    v2_report = _read_json(V2_HOLDOUT_REPORT_PATH)
    prior = freeze["prior_version_history"]["retrieval_eval_v2"]

    assert prior["evaluation_version_status"] == "HOLDOUT_FAIL"
    assert prior["holdout_status"] == "FAIL"
    assert prior["holdout_consumed"] is True
    assert prior["holdout_report_sha256"] == (
        "ab453abb9545f7e7a8e40118f2f215c2678ad23cd91f85bc8882cd004e94df78"
    )
    assert _sha256(V2_HOLDOUT_REPORT_PATH.read_bytes()) == (
        prior["holdout_report_sha256"]
    )
    assert v2_freeze["version_disposition"]["status"] == "HOLDOUT_FAIL"
    assert v2_freeze["holdout_result"]["consumed"] is True
    assert v2_report["status"] == "FAIL"
    assert v2_report["metrics"]["no_answer_strict_abstention_count"] == 5
    assert v2_report["metrics"]["answerable_not_insufficient_count"] == 24


def test_v3_generator_rejects_pre_evaluation_freeze_drift():
    _, initial_freeze = generate_retrieval_eval_v3.build_artifacts()
    current_freeze = _read_json(V3_FREEZE_PATH)
    generate_retrieval_eval_v3._validate_append_only_freeze(
        initial_freeze=initial_freeze,
        current_freeze=current_freeze,
        current_freeze_bytes=V3_FREEZE_PATH.read_bytes(),
    )

    drifted = json.loads(json.dumps(current_freeze))
    drifted["candidate_parameters"]["config_canonical_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="pre-evaluation freeze fields"):
        generate_retrieval_eval_v3._validate_append_only_freeze(
            initial_freeze=initial_freeze,
            current_freeze=drifted,
            current_freeze_bytes=generate_retrieval_eval_v3._json_bytes(
                drifted
            ),
        )


def test_v3_generator_reproduces_checked_in_dataset_and_freeze():
    result = subprocess.run(
        [sys.executable, str(GENERATOR_PATH), "--check"],
        cwd=BACKEND_DIR,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["status"] == "PASS"
    assert output["dataset_sha256"] == V3_DATASET_SHA256
    assert output["initial_data_freeze_sha256"] == (
        V3_INITIAL_DATA_FREEZE_SHA256
    )
