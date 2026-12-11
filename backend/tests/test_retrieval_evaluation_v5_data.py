from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from app.services.canonical_hash_service import canonical_sha256
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.retrieval_evaluation_service import (
    load_evaluation_dataset,
    load_keyword_baseline_bundle,
)
from scripts import generate_retrieval_eval_v5


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
V1_DATASET_PATH = DATA_DIR / "retrieval-eval-v1.json"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V4_DATASET_PATH = DATA_DIR / "retrieval-eval-v4.json"
V4_FREEZE_PATH = DATA_DIR / "retrieval-eval-v4.freeze.json"
V4_STATE_PATH = DATA_DIR / "retrieval-eval-v4.state.json"
V4_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-holdout-once.json"
)
V5_DATASET_PATH = DATA_DIR / "retrieval-eval-v5.json"
V5_FREEZE_PATH = DATA_DIR / "retrieval-eval-v5.freeze.json"
V5_BASELINE_PATH = DATA_DIR / "retrieval-eval-v5-keyword-baseline.json"
V5_STATE_PATH = DATA_DIR / "retrieval-eval-v5.state.json"
V5_DEVELOPMENT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v5-development-attempt-01.json"
)
V5_PRE_HOLDOUT_GATES_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v5-pre-holdout-gates.json"
)
V5_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v5-holdout-once.json"
)
GENERATOR_PATH = BACKEND_DIR / "scripts" / "generate_retrieval_eval_v5.py"

V4_DATASET_SHA256 = (
    "0be9491be2f2e3cf136c6c6e6cb0fc1f8afa7bbab95dc717ec827cb60405588c"
)
V4_FINAL_FREEZE_SHA256 = (
    "b4412494db71d96e6f2b5f378648670e71826846c231bd62c03514abf8794403"
)
V4_FINAL_STATE_SHA256 = (
    "4d3a1f415d88926978d29d8eb1394c9c83b69fdd9ebec247be98cccec8f7bb8b"
)
V4_HOLDOUT_REPORT_SHA256 = (
    "096f33dc1faa651c85f4a2e079e69c47e9675b9b2660dd6096985b983be4788c"
)
V5_DATASET_SHA256 = (
    "e5dd439224b4a650b1f6ea5dc90f62ac90179f99ceb998a5231f5c3dad0ad19c"
)
V5_INITIAL_DATA_FREEZE_SHA256 = (
    "aa892c07f0ffe1f58f07418dc175ac2f1630e641244c63aa1df9996e3e50d796"
)
V5_BASELINE_SHA256 = (
    "27c2cfc252fc6a0b75c1019e837ab2e0a60b4732df127aa2be8e2308e67ce05c"
)
V5_EVALUATION_DEFINITION_SHA256 = (
    "73885eeefb9aa5404ce54b3ed7ab06ca2b557f727bd297f4b13b174c87962626"
)
V5_CANDIDATE_SIGNATURE = (
    "sha256:f21f61a2d1aa3f8cb60ccfb79e282671689f29fc14734f7e94786506c7425fb3"
)
V5_DEVELOPMENT_RESERVATION_ID = (
    "168810e4a8a7f22ab421adb52687726bbb85285861335b2ce0ea11b5062c6413"
)
V5_DEVELOPMENT_REPORT_RAW_SHA256 = (
    "96ff623756222bccb0313700d2e73483a8a4ca597167f877ccfd633de5b211e4"
)
V5_DEVELOPMENT_REPORT_CANONICAL_SHA256 = (
    "0a48d9695e842e71b541d63274353cf5f9ebb256fa34e909c5e4cf22ddad38ac"
)
V5_DEVELOPMENT_STATE_RAW_SHA256 = (
    "1bab61422bd1d7c32512fea07e0492df5845d439709317eb708e91bddb30b2de"
)
V5_DEVELOPMENT_STATE_CANONICAL_SHA256 = (
    "3316d5b5f0159a1379621b759a6224c459702affb35bcafaf23c7fec0a7f1379"
)
V5_PRE_HOLDOUT_GATES_RAW_SHA256 = (
    "1315fda64d9860b802596befeb8d44a22937c05e056df53a963f19347694a8e2"
)
V5_PRE_HOLDOUT_GATES_CANONICAL_SHA256 = (
    "4a79487d3833f10dc301b06d72fbcfb484f170a25edddc3bce9f97572ccfbe38"
)
V5_HOLDOUT_RESERVATION_ID = (
    "9de9217fdb0798fc94a3c5c77c4864f013230f2d735491b9d6dbccfba07fd159"
)
V5_HOLDOUT_REPORT_RAW_SHA256 = (
    "8847c0bdc6f216cd1399a2ff8c95969dabc62f2a3b2f53c4d3122d372577edca"
)
V5_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "ab4604e3d3c2aae722976881a1c4ea329aae124914e4000be0ec4228507e9dbb"
)
V5_FINAL_STATE_RAW_SHA256 = (
    "c6fe132ca508af1364782fd59913305a3ed5e4dc6ea394f24a234ab0ffa810f6"
)
V5_FINAL_STATE_CANONICAL_SHA256 = (
    "0f9d4cc53bf2280bc23313a2ef6cff0a3aee240606d3b1ad9b59e217dfe2ddc2"
)
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)


def _read_json(path: Path) -> dict[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def test_v5_inherits_consumed_v4_holdout_and_freezes_new_programmatic_holdout():
    v1 = _read_json(V1_DATASET_PATH)
    v2 = _read_json(V2_DATASET_PATH)
    v3 = _read_json(V3_DATASET_PATH)
    v4 = _read_json(V4_DATASET_PATH)
    v4_freeze = _read_json(V4_FREEZE_PATH)
    v4_state = _read_json(V4_STATE_PATH)
    v4_report = _read_json(V4_HOLDOUT_REPORT_PATH)
    v5 = _read_json(V5_DATASET_PATH)
    freeze = _read_json(V5_FREEZE_PATH)

    assert _sha256(V4_DATASET_PATH.read_bytes()) == V4_DATASET_SHA256
    assert _sha256(V4_FREEZE_PATH.read_bytes()) == V4_FINAL_FREEZE_SHA256
    assert _sha256(V4_STATE_PATH.read_bytes()) == V4_FINAL_STATE_SHA256
    assert _sha256(V4_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V4_HOLDOUT_REPORT_SHA256
    )
    assert v4_freeze["version_disposition"] == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": (
                "2668699eb5b6704eafd981f54a28d9e1dbadb896bc40c685f4ef2ea60ce356d4"
            ),
            "report_path": "evidence/retrieval-eval-v4-holdout-once.json",
        },
    }
    assert v4_freeze["holdout_result"]["failed_gates"] == [
        "five_chunk_index_build"
    ]
    assert v4_freeze["holdout_result"]["index_build_seconds"] == 66.036
    assert v4_state["holdout_status"] == "FAIL"
    assert v4_report["status"] == "FAIL"

    assert v5["dataset_id"] == "retrieval-eval-v5"
    assert v5["dataset_version"] == "5"
    assert _sha256(V5_DATASET_PATH.read_bytes()) == V5_DATASET_SHA256
    assert len(v5["cases"]) == 180
    assert Counter(case["split"] for case in v5["cases"]) == {
        "development": 150,
        "holdout": 30,
    }
    assert {
        split: Counter(
            case["group"] for case in v5["cases"] if case["split"] == split
        )
        for split in ("development", "holdout")
    } == {
        "development": {group: 30 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }

    inherited = [
        case
        for case in v5["cases"]
        if case["lineage"].get("source_dataset_id") == "retrieval-eval-v4"
    ]
    new_holdout = [
        case
        for case in v5["cases"]
        if case["lineage"].get("source_dataset_id") is None
    ]
    assert len(inherited) == 150
    assert len(new_holdout) == 30
    source_by_id = {case["case_id"]: case for case in v4["cases"]}
    for case in inherited:
        lineage = case["lineage"]
        source = source_by_id[lineage["source_case_id"]]
        assert case["split"] == "development"
        assert lineage["source_split"] == source["split"]
        assert lineage["query_and_truth_transformation"] == "none"
        for key in (
            "group",
            "query",
            "query_tags",
            "required_points",
            "canonical_selector_ids",
            "relevance_judgments",
            "expected_knowledge_insufficient",
        ):
            assert case[key] == source[key]
    for case in new_holdout:
        assert case["split"] == "holdout"
        assert case["query_tags"] == []
        assert case["lineage"]["prior_dataset_case_id"] is None
        assert case["lineage"]["prior_query_reuse"] is False
        assert case["data_scope"] == "test"
        assert case["synthetic"] is True
        assert case["case_id"].startswith("v5-case-")
        if case["expected_knowledge_insufficient"]:
            assert case["group"] == "no_answer"
            assert case["canonical_selector_ids"] == []
            assert case["relevance_judgments"] == []
        else:
            assert case["group"] != "no_answer"
            assert case["canonical_selector_ids"]
            assert case["relevance_judgments"]

    audit = v5["version_query_audit"]
    assert audit["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
        "retrieval-eval-v3",
        "retrieval-eval-v4",
    ]
    assert audit["historical_case_count"] == 420
    assert audit["new_development_case_count"] == 0
    assert audit["new_holdout_case_count"] == 30
    assert audit["normalized_query"]["historical_collision_count"] == 0
    assert audit["normalized_query"]["internal_collision_count"] == 0
    assert audit["template"]["historical_collision_count"] == 0
    assert audit["template"]["internal_collision_count"] == 0
    assert audit["near_duplicate"]["reject_at_or_above"] == 0.55
    assert audit["near_duplicate"]["maximum_historical_similarity"] < 0.55
    assert audit["near_duplicate"]["maximum_internal_similarity"] < 0.55
    assert audit["near_duplicate"]["status"] == "PASS"
    assert len(audit["cases"]) == 30
    assert {entry["case_id"] for entry in audit["cases"]} == {
        case["case_id"] for case in new_holdout
    }

    assert freeze["dataset_id"] == "retrieval-eval-v5"
    assert freeze["dataset_sha256"] == V5_DATASET_SHA256
    assert freeze["initial_data_freeze_sha256"] == (
        V5_INITIAL_DATA_FREEZE_SHA256
    )
    assert freeze["scope"]["query_case_count"] == 180
    assert freeze["scope"]["cumulative_public_development_case_count"] == 150
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {group: 30 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }
    assert freeze["candidate_parameters"]["candidate_binding"]["status"] == (
        "PENDING_FIRST_AUTHORITATIVE_V5_DEVELOPMENT"
    )
    assert freeze["candidate_parameters"]["config_reference_status"] == (
        "PRE_V5_CANDIDATE_FREEZE_REFERENCE_ONLY"
    )
    assert freeze["development_attempts"] == [
        {
            "attempt_number": 1,
            "status": "PASS",
            "candidate_signature": V5_CANDIDATE_SIGNATURE,
            "report_path": (
                "evidence/retrieval-eval-v5-development-attempt-01.json"
            ),
            "report_sha256": V5_DEVELOPMENT_REPORT_RAW_SHA256,
            "report_canonical_json_sha256": (
                V5_DEVELOPMENT_REPORT_CANONICAL_SHA256
            ),
            "failed_gates": [],
        }
    ]
    development_result = freeze["development_result"]
    assert development_result["status"] == "PASS"
    assert development_result["holdout_status"] == "FAIL"
    assert development_result["candidate_signature_at_execution"] == (
        V5_CANDIDATE_SIGNATURE
    )
    assert development_result["evaluation_definition_sha256"] == (
        V5_EVALUATION_DEFINITION_SHA256
    )
    assert development_result["development_attempt_number"] == 1
    assert development_result["report_path"] == (
        "evidence/retrieval-eval-v5-development-attempt-01.json"
    )
    assert development_result["report_sha256"] == (
        V5_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert development_result["report_canonical_json_sha256"] == (
        V5_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert development_result["state_path"] == "retrieval-eval-v5.state.json"
    assert development_result["state_sha256"] == V5_DEVELOPMENT_STATE_RAW_SHA256
    assert development_result["failed_gates"] == []
    assert development_result["candidate_freeze"]["evaluation_definition_sha256"] == (
        V5_EVALUATION_DEFINITION_SHA256
    )
    assert development_result["candidate_freeze"][
        "retrieval_config_canonical_sha256"
    ] == "bf89c7a118951b9bb547b9609730ecd930207c7f71457c9921f8b01f9cfa843c"
    assert freeze["holdout_result"]["status"] == "FAIL"
    assert freeze["holdout_result"]["consumed"] is True
    assert freeze["version_disposition"]["status"] == "HOLDOUT_FAIL"
    prior = freeze["prior_version_history"]["retrieval_eval_v4"]
    assert prior["dataset_sha256"] == V4_DATASET_SHA256
    assert prior["freeze_sha256"] == V4_FINAL_FREEZE_SHA256
    assert prior["final_state_sha256"] == V4_FINAL_STATE_SHA256
    assert prior["holdout_report_sha256"] == V4_HOLDOUT_REPORT_SHA256
    assert prior["evaluation_version_status"] == "HOLDOUT_FAIL"
    assert prior["holdout_consumed"] is True
    assert prior["failed_gates"] == ["five_chunk_index_build"]


def test_v5_baseline_is_frozen_without_external_dispatch():
    dataset = load_evaluation_dataset(
        V5_DATASET_PATH,
        freeze_path=V5_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V5_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V5_FREEZE_PATH,
    )

    assert dataset.sha256 == V5_DATASET_SHA256
    assert dataset.evaluation_definition_sha256 == (
        V5_EVALUATION_DEFINITION_SHA256
    )
    assert _sha256(V5_BASELINE_PATH.read_bytes()) == V5_BASELINE_SHA256
    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_id"] == "retrieval-eval-v5"
    assert baseline["dataset_sha256"] == V5_DATASET_SHA256
    for split, case_count, answerable_count, no_answer_count in (
        ("development", 150, 120, 30),
        ("holdout", 30, 24, 6),
    ):
        metrics = baseline["splits"][split]["metrics"]
        assert metrics["case_count"] == case_count
        assert metrics["answerable_count"] == answerable_count
        assert metrics["no_answer_count"] == no_answer_count
        assert metrics["dataset_selector_resolution_rate"] == 1.0
        assert metrics["runtime_network_dispatch_count"] == 0
        assert metrics["external_call_count"] == 0
        assert metrics["external_cost_usd"] == 0.0
        assert metrics["fallback_count"] == 0
    assert V5_HOLDOUT_REPORT_PATH.exists()


def test_v5_development_pass_is_hash_bound_before_holdout_consumption():
    freeze = _read_json(V5_FREEZE_PATH)
    state = _read_json(V5_STATE_PATH)
    report = _read_json(V5_DEVELOPMENT_REPORT_PATH)

    assert _sha256(V5_DEVELOPMENT_REPORT_PATH.read_bytes()) == (
        V5_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert canonical_sha256(report) == V5_DEVELOPMENT_REPORT_CANONICAL_SHA256

    assert report["status"] == "PASS"
    assert report["split"] == "development"
    assert report["candidate_signature"] == V5_CANDIDATE_SIGNATURE
    assert report["dataset_id"] == "retrieval-eval-v5"
    assert report["dataset_sha256"] == V5_DATASET_SHA256
    assert report["evaluation_definition_sha256"] == (
        V5_EVALUATION_DEFINITION_SHA256
    )
    assert report["evaluation_reservation"] == V5_DEVELOPMENT_RESERVATION_ID
    assert report["baseline_sha256"] == V5_BASELINE_SHA256
    assert len(report["gates"]) == 22
    assert all(gate["passed"] for gate in report["gates"])
    assert {gate["name"] for gate in report["gates"]} == {
        "canonical_selector_resolution",
        "global_mrr_at_5_delta",
        "global_recall_at_3_delta",
        "semantic_mrr_at_5_delta",
        "semantic_recall_at_3_delta",
        "cross_chapter_recall_at_3_delta",
        "exact_term_mrr_at_5_non_regression",
        "exact_term_recall_at_3_non_regression",
        "exact_term_citation_accuracy_non_regression",
        "code_symbol_mrr_at_5_non_regression",
        "code_symbol_recall_at_3_non_regression",
        "code_symbol_citation_accuracy_non_regression",
        "citation_accuracy_non_regression",
        "no_answer_strict_abstention",
        "answerable_not_false_insufficient",
        "cpu_latency_p95",
        "five_chunk_index_build",
        "runtime_telemetry_complete",
        "runtime_network_dispatch_zero",
        "external_calls_zero",
        "external_cost_zero",
        "holdout_not_consumed_by_development",
    }
    assert report["metrics"] == {
        "case_count": 150,
        "answerable_count": 120,
        "answerable_not_insufficient_count": 120,
        "no_answer_count": 30,
        "no_answer_strict_abstention_count": 30,
        "dataset_selector_resolution_rate": 1.0,
        "returned_selector_resolution_rate": 1.0,
        "fallback_count": 0,
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "telemetry_asserted_count": 150,
        "index_build_seconds": 18.272,
        "latency_p95_ms": 109.207,
        "global": {
            "case_count": 120,
            "citation_accuracy": 0.916667,
            "mrr_at_5": 0.956944,
            "recall_at_3": 0.9875,
        },
        "groups": {
            "exact_term": {
                "case_count": 30,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
                "recall_at_3": 1.0,
            },
            "code_symbol": {
                "case_count": 30,
                "citation_accuracy": 0.933333,
                "mrr_at_5": 0.966667,
                "recall_at_3": 1.0,
            },
            "semantic_paraphrase": {
                "case_count": 30,
                "citation_accuracy": 0.733333,
                "mrr_at_5": 0.861111,
                "recall_at_3": 1.0,
            },
            "cross_chapter": {
                "case_count": 30,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
                "recall_at_3": 0.95,
            },
        },
    }

    assert state["development_status"] == "PASS"
    assert state["active_development_attempt"] == 1
    assert state["candidate_signature"] == V5_CANDIDATE_SIGNATURE
    assert state["development_report_sha256"] == (
        V5_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert state["development_attempts"] == [
        {
            "attempt_number": 1,
            "baseline_sha256": V5_BASELINE_SHA256,
            "baseline_split_canonical_sha256": (
                "89bd9fcfd07148e9489fc3536b4aa561d84a6deb0eba5e2c7fe619297ca144db"
            ),
            "candidate_signature": V5_CANDIDATE_SIGNATURE,
            "index_build_seconds": 18.272,
            "prior_state_sha256": (
                "5f3a89b52d1cf0c55613234ba7f563736119aae85ede2f91e0000937baffd4d2"
            ),
            "report_canonical_json_sha256": (
                V5_DEVELOPMENT_REPORT_CANONICAL_SHA256
            ),
            "report_path": (
                "evidence/retrieval-eval-v5-development-attempt-01.json"
            ),
            "report_raw_sha256": V5_DEVELOPMENT_REPORT_RAW_SHA256,
            "report_sha256": V5_DEVELOPMENT_REPORT_CANONICAL_SHA256,
            "reservation_id": V5_DEVELOPMENT_RESERVATION_ID,
            "status": "PASS",
        }
    ]
    assert freeze["development_result"]["status"] == "PASS"
    assert freeze["development_result"]["state_sha256"] == (
        V5_DEVELOPMENT_STATE_RAW_SHA256
    )


def test_v5_pre_holdout_gate_receipt_binds_the_frozen_development_pass():
    receipt = _read_json(V5_PRE_HOLDOUT_GATES_PATH)
    freeze = _read_json(V5_FREEZE_PATH)

    assert _sha256(V5_PRE_HOLDOUT_GATES_PATH.read_bytes()) == (
        V5_PRE_HOLDOUT_GATES_RAW_SHA256
    )
    assert canonical_sha256(receipt) == V5_PRE_HOLDOUT_GATES_CANONICAL_SHA256
    assert receipt["contract_version"] == (
        "knowledge.retrieval-eval-pre-holdout-gate-receipt.v1"
    )
    assert receipt["overall_status"] == "PASS"
    assert len(receipt["gates"]) == 9
    assert all(gate["result"] == "PASS" for gate in receipt["gates"])

    assert receipt["candidate"] == {
        "commit": "a4227e9daa7aacee0bd25b8e54de97f26ea14c01",
        "signature": V5_CANDIDATE_SIGNATURE,
        "implementation_diff_from_commit": 0,
        "implementation_change_after_candidate_freeze_allowed": False,
    }
    assert receipt["evaluation"] == {
        "dataset_id": "retrieval-eval-v5",
        "dataset_version": "5",
        "dataset_sha256": V5_DATASET_SHA256,
        "baseline_path": "retrieval-eval-v5-keyword-baseline.json",
        "baseline_sha256": V5_BASELINE_SHA256,
        "evaluation_definition_sha256": V5_EVALUATION_DEFINITION_SHA256,
    }
    assert receipt["development_freeze"] == {
        "freeze_commit": "f06c71d656492e7ab671004a5feadd16f57759b7",
        "freeze_path": "retrieval-eval-v5.freeze.json",
        "freeze_raw_sha256": (
            "ee913e39c3d6b30c3b9e8977f187709511ca198394406a16e428c2dfac8101d5"
        ),
        "freeze_canonical_json_sha256": (
            "dfa530ed4735fb777e63a15b48fcba77683cac98774b0bd2c9a69123e698094c"
        ),
        "state_path": "retrieval-eval-v5.state.json",
        "state_raw_sha256": V5_DEVELOPMENT_STATE_RAW_SHA256,
        "state_canonical_json_sha256": (
            V5_DEVELOPMENT_STATE_CANONICAL_SHA256
        ),
        "development_attempt": 1,
        "development_report_path": (
            "evidence/retrieval-eval-v5-development-attempt-01.json"
        ),
        "development_report_raw_sha256": V5_DEVELOPMENT_REPORT_RAW_SHA256,
        "development_report_canonical_json_sha256": (
            V5_DEVELOPMENT_REPORT_CANONICAL_SHA256
        ),
        "development_status": "PASS",
        "development_case_count": 150,
        "development_answerable_not_false_insufficient": "120/120",
        "development_no_answer_strict_abstention": "30/30",
        "development_gate_count": 22,
        "development_passed_gate_count": 22,
    }
    assert receipt["frozen_identity"] == freeze["development_result"][
        "candidate_freeze"
    ]
    assert receipt["holdout_precondition"] == {
        "status": "NOT_RUN",
        "consumed": False,
        "reservation_exists": False,
        "report_exists": False,
        "one_time_execution_authorized_after_this_receipt": True,
    }
    assert freeze["development_result"]["status"] == "PASS"
    assert freeze["development_result"]["candidate_freeze"] == receipt[
        "frozen_identity"
    ]


def test_v5_unique_holdout_failure_is_consumed_and_hash_bound():
    freeze = _read_json(V5_FREEZE_PATH)
    report = _read_json(V5_HOLDOUT_REPORT_PATH)
    state = _read_json(V5_STATE_PATH)
    result = freeze["holdout_result"]
    failed_gate_names = [
        gate["name"] for gate in report["gates"] if not gate["passed"]
    ]

    assert freeze["development_result"]["holdout_status"] == "FAIL"
    assert result == {
        "status": "FAIL",
        "consumed": True,
        "candidate_signature_at_execution": V5_CANDIDATE_SIGNATURE,
        "evaluation_definition_sha256": V5_EVALUATION_DEFINITION_SHA256,
        "development_attempt_number": 1,
        "reservation_id": V5_HOLDOUT_RESERVATION_ID,
        "report_path": "evidence/retrieval-eval-v5-holdout-once.json",
        "report_sha256": V5_HOLDOUT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": V5_HOLDOUT_REPORT_CANONICAL_SHA256,
        "state_path": "retrieval-eval-v5.state.json",
        "state_sha256": V5_FINAL_STATE_RAW_SHA256,
        "failed_gates": [
            "cross_chapter_recall_at_3_delta",
            "exact_term_mrr_at_5_non_regression",
            "exact_term_citation_accuracy_non_regression",
            "no_answer_strict_abstention",
        ],
        "no_answer_strict_abstention": "5/6",
        "answerable_not_false_insufficient": "24/24",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "index_build_seconds": 23.858,
        "cpu_latency_p95_ms": 104.578,
    }
    assert freeze["version_disposition"] == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": V5_HOLDOUT_RESERVATION_ID,
            "report_path": "evidence/retrieval-eval-v5-holdout-once.json",
        },
    }

    assert _sha256(V5_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V5_HOLDOUT_REPORT_RAW_SHA256
    )
    assert canonical_sha256(report) == V5_HOLDOUT_REPORT_CANONICAL_SHA256
    assert report["status"] == "FAIL"
    assert report["split"] == "holdout"
    assert report["candidate_signature"] == V5_CANDIDATE_SIGNATURE
    assert report["evaluation_definition_sha256"] == (
        V5_EVALUATION_DEFINITION_SHA256
    )
    assert report["evaluation_reservation"] == V5_HOLDOUT_RESERVATION_ID
    assert failed_gate_names == result["failed_gates"]

    assert report["metrics"] == {
        "case_count": 30,
        "answerable_count": 24,
        "answerable_not_insufficient_count": 24,
        "no_answer_count": 6,
        "no_answer_strict_abstention_count": 5,
        "dataset_selector_resolution_rate": 1.0,
        "returned_selector_resolution_rate": 1.0,
        "fallback_count": 0,
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "telemetry_asserted_count": 30,
        "index_build_seconds": 23.858,
        "latency_p95_ms": 104.578,
        "global": {
            "case_count": 24,
            "citation_accuracy": 0.875,
            "mrr_at_5": 0.930556,
            "recall_at_3": 0.965278,
        },
        "groups": {
            "exact_term": {
                "case_count": 6,
                "citation_accuracy": 0.666667,
                "mrr_at_5": 0.833333,
                "recall_at_3": 1.0,
            },
            "code_symbol": {
                "case_count": 6,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
                "recall_at_3": 1.0,
            },
            "semantic_paraphrase": {
                "case_count": 6,
                "citation_accuracy": 0.833333,
                "mrr_at_5": 0.888889,
                "recall_at_3": 1.0,
            },
            "cross_chapter": {
                "case_count": 6,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
                "recall_at_3": 0.861111,
            },
        },
    }

    assert _sha256(V5_STATE_PATH.read_bytes()) == V5_FINAL_STATE_RAW_SHA256
    assert canonical_sha256(state) == V5_FINAL_STATE_CANONICAL_SHA256
    assert state["holdout_status"] == "FAIL"
    assert state["holdout_reservation"] == V5_HOLDOUT_RESERVATION_ID
    assert state["holdout"] == {
        "baseline_sha256": V5_BASELINE_SHA256,
        "baseline_split_canonical_sha256": (
            "5d6c97b78ef2bac377165302a99d50a89074fd02465ae4d2f9e0a5039ffea707"
        ),
        "candidate_signature": V5_CANDIDATE_SIGNATURE,
        "development_attempt_number": 1,
        "index_build_seconds": 23.858,
        "prior_state_sha256": V5_DEVELOPMENT_STATE_CANONICAL_SHA256,
        "report_canonical_json_sha256": V5_HOLDOUT_REPORT_CANONICAL_SHA256,
        "report_path": "evidence/retrieval-eval-v5-holdout-once.json",
        "report_raw_sha256": V5_HOLDOUT_REPORT_RAW_SHA256,
        "report_sha256": V5_HOLDOUT_REPORT_CANONICAL_SHA256,
        "reservation_id": V5_HOLDOUT_RESERVATION_ID,
        "status": "FAIL",
    }


def test_v5_generator_check_is_read_only_and_passes():
    paths = (V5_DATASET_PATH, V5_FREEZE_PATH, V5_BASELINE_PATH)
    before = {path: path.read_bytes() for path in paths}
    completed = subprocess.run(
        [sys.executable, str(GENERATOR_PATH), "--check"],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    result = json.loads(completed.stdout)
    assert result == {
        "status": "PASS",
        "dataset_sha256": V5_DATASET_SHA256,
        "initial_data_freeze_sha256": V5_INITIAL_DATA_FREEZE_SHA256,
        "current_freeze_sha256": _sha256(V5_FREEZE_PATH.read_bytes()),
        "baseline_sha256": V5_BASELINE_SHA256,
    }
    assert {path: path.read_bytes() for path in paths} == before


@pytest.mark.parametrize(
    "path",
    (V5_DATASET_PATH, V5_FREEZE_PATH, V5_BASELINE_PATH),
)
def test_v5_frozen_json_has_one_lf_and_no_bom(path: Path):
    raw = path.read_bytes()

    assert raw.startswith(b"{")
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.endswith(b"\n")
    assert not raw.endswith(b"\n\n")
    assert b"\r" not in raw
