from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from app.services.canonical_hash_service import canonical_sha256
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.retrieval_evaluation_service import (
    load_evaluation_dataset,
    load_keyword_baseline_bundle,
)
from scripts import generate_retrieval_eval_v6


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
V5_DATASET_PATH = DATA_DIR / "retrieval-eval-v5.json"
V5_FREEZE_PATH = DATA_DIR / "retrieval-eval-v5.freeze.json"
V5_STATE_PATH = DATA_DIR / "retrieval-eval-v5.state.json"
V5_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v5-holdout-once.json"
)
V6_DATASET_PATH = DATA_DIR / "retrieval-eval-v6.json"
V6_FREEZE_PATH = DATA_DIR / "retrieval-eval-v6.freeze.json"
V6_BASELINE_PATH = DATA_DIR / "retrieval-eval-v6-keyword-baseline.json"
V6_STATE_PATH = DATA_DIR / "retrieval-eval-v6.state.json"
V6_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v6-holdout-once.json"
)
GENERATOR_PATH = BACKEND_DIR / "scripts" / "generate_retrieval_eval_v6.py"

V5_DATASET_SHA256 = (
    "e5dd439224b4a650b1f6ea5dc90f62ac90179f99ceb998a5231f5c3dad0ad19c"
)
V5_FINAL_FREEZE_SHA256 = (
    "59b275c12b195cb19f9c78f848a9b9fb99cdc510ba2797424017b420aceb696e"
)
V5_FINAL_STATE_SHA256 = (
    "c6fe132ca508af1364782fd59913305a3ed5e4dc6ea394f24a234ab0ffa810f6"
)
V5_HOLDOUT_REPORT_SHA256 = (
    "8847c0bdc6f216cd1399a2ff8c95969dabc62f2a3b2f53c4d3122d372577edca"
)
V6_DATASET_SHA256 = (
    "ffa46abedf169b919c6926043efca8b97b02012c8afc916bd2498f50ced883a6"
)
V6_INITIAL_DATA_FREEZE_SHA256 = (
    "9c4e1e4680af7ad42948d1cbec6461c03cf765e9320fe7def3ae42f72f782477"
)
V6_BASELINE_SHA256 = (
    "db807739813c93981809b8275ccd02046d623ecfa51f5b05ab098da4396fbc35"
)
V6_DEVELOPMENT_ATTEMPT_01_CANDIDATE_SIGNATURE = (
    "sha256:72b118f924bad74958dae220c131f0f95cc80ad349fb1a5a15c0c12bda1d7cb3"
)
V6_DEVELOPMENT_ATTEMPT_01_REPORT_RAW_SHA256 = (
    "8cbf227b056957413dc9002e841112e13047dc6d5f32fd3f72e1389c66978777"
)
V6_DEVELOPMENT_ATTEMPT_01_REPORT_CANONICAL_SHA256 = (
    "f27983ae4db7e18b299041448ac5a0db22ee5ec0844ded77d4bc2028e93ca4b7"
)
V6_DEVELOPMENT_ATTEMPT_02_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v6-development-attempt-02.json"
)
V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v6-development-attempt-02-calibration.json"
)
V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v6-pre-holdout-plan-gate-blocker.json"
)
V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE = (
    "sha256:09444328ce59468fe0920cd7134aa5dba9974a9eef3c3686028bcc588718a8e2"
)
V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256 = (
    "9f4ce175f62abd1f2c0aadeb969fc8525bdf475154c669eb69ce89036afaf254"
)
V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256 = (
    "584d5d802b6b44b3263b5c53898e7393f1673d5f0dc0e746ccdf09dabccd72cf"
)
V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256 = (
    "abd31555014b303dcb4bb08841dbbcaae00da042261bc688d9e305df2eccff43"
)
V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256 = (
    "9b1c738e15106886530f26dc0b1139d9b02370ebf8c885cacf1d011bc5c3f9a4"
)
V6_DEVELOPMENT_STATE_RAW_SHA256 = (
    "15b80e7b0ef3d60998eeb98311a4281a347ef49420f7c051b303f42199048c13"
)
V6_DEVELOPMENT_STATE_CANONICAL_SHA256 = (
    "50a193402c584be3a69fb6a28f974f265278abaf6d5199aa28d158c242e9f20c"
)
V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_RAW_SHA256 = (
    "e788af23a032d1936a66df468204a2e47161b086df36a72d1a2d9a618bbde7d0"
)
V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_CANONICAL_SHA256 = (
    "b87298963e8949b666e422beb67865289a4e93c9393f06eda5060d002e5613e4"
)
V6_CONFIG_SHA256 = (
    "a1b93f9f187605dc08368fc2806fcf35d90fd49aa9c07147815093f50e691161"
)
V6_INDEX_SIGNATURE_SHA256 = (
    "b7b06ddda45f6c6cddd016abd0143013862759a94bc47303c81125f95345fdcd"
)
V6_SBOM_SHA256 = (
    "1d63dc80897cc868c02f91ae405a237e5d524be443af12c41e415ac74eff5772"
)
V6_VECTOR_REPRESENTATION_SHA256 = (
    "04be24f8eaef616876e792e96a7eae00e551e7bedddff3b1c628ee16e44843d2"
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


def test_v6_inherits_all_consumed_v5_cases_and_freezes_new_holdout():
    v5 = _read_json(V5_DATASET_PATH)
    v5_freeze = _read_json(V5_FREEZE_PATH)
    v5_state = _read_json(V5_STATE_PATH)
    v5_report = _read_json(V5_HOLDOUT_REPORT_PATH)
    v6 = _read_json(V6_DATASET_PATH)
    freeze = _read_json(V6_FREEZE_PATH)

    assert _sha256(V5_DATASET_PATH.read_bytes()) == V5_DATASET_SHA256
    assert _sha256(V5_FREEZE_PATH.read_bytes()) == V5_FINAL_FREEZE_SHA256
    assert _sha256(V5_STATE_PATH.read_bytes()) == V5_FINAL_STATE_SHA256
    assert _sha256(V5_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V5_HOLDOUT_REPORT_SHA256
    )
    assert v5_freeze["version_disposition"]["status"] == "HOLDOUT_FAIL"
    assert v5_freeze["holdout_result"]["consumed"] is True
    assert v5_state["holdout_status"] == "FAIL"
    assert v5_report["status"] == "FAIL"

    assert v6["dataset_id"] == "retrieval-eval-v6"
    assert v6["dataset_version"] == "6"
    assert _sha256(V6_DATASET_PATH.read_bytes()) == V6_DATASET_SHA256
    cases = v6["cases"]
    assert isinstance(cases, list)
    assert len(cases) == 210
    assert Counter(case["split"] for case in cases) == {
        "development": 180,
        "holdout": 30,
    }
    assert {
        split: Counter(case["group"] for case in cases if case["split"] == split)
        for split in ("development", "holdout")
    } == {
        "development": {group: 36 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }

    source_by_id = {case["case_id"]: case for case in v5["cases"]}
    inherited = [
        case
        for case in cases
        if case["lineage"].get("source_dataset_id") == "retrieval-eval-v5"
    ]
    new_holdout = [
        case for case in cases if case["lineage"].get("source_dataset_id") is None
    ]
    assert len(inherited) == 180
    assert len(new_holdout) == 30
    for case in inherited:
        source = source_by_id[case["lineage"]["source_case_id"]]
        assert case["split"] == "development"
        assert case["lineage"]["source_split"] == source["split"]
        assert case["lineage"]["query_and_truth_transformation"] == "none"
        for field in (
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
        ):
            assert case[field] == source[field]
    for case in new_holdout:
        assert case["split"] == "holdout"
        assert case["query_tags"] == []
        assert case["lineage"]["prior_dataset_case_id"] is None
        assert case["lineage"]["prior_query_reuse"] is False
        if case["group"] == "no_answer":
            assert case["expected_knowledge_insufficient"] is True
            assert case["canonical_selector_ids"] == []
            assert case["relevance_judgments"] == []
        else:
            assert case["expected_knowledge_insufficient"] is False
            assert case["canonical_selector_ids"]
            assert case["relevance_judgments"]

    audit = v6["version_query_audit"]
    assert audit["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
        "retrieval-eval-v3",
        "retrieval-eval-v4",
        "retrieval-eval-v5",
    ]
    assert audit["historical_case_count"] == 600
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

    assert freeze["dataset_id"] == "retrieval-eval-v6"
    assert freeze["dataset_sha256"] == V6_DATASET_SHA256
    assert freeze["scope"]["query_case_count"] == 210
    assert freeze["scope"]["cumulative_public_development_case_count"] == 180
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {group: 36 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }
    assert freeze["initial_data_freeze_sha256"] == V6_INITIAL_DATA_FREEZE_SHA256
    assert freeze["candidate_parameters"]["candidate_binding"]["status"] == (
        "PENDING_FIRST_AUTHORITATIVE_V6_DEVELOPMENT"
    )
    assert freeze["candidate_parameters"]["config_reference_status"] == (
        "PRE_V6_CANDIDATE_FREEZE_REFERENCE_ONLY"
    )
    # Attempt 1 is permanently retained. Attempt 2 is a different candidate
    # and preserves its own programmatic PASS evidence; neither report may be
    # overwritten by the plan-level closure decision below.
    assert freeze["development_attempts"][0] == {
        "attempt_number": 1,
        "status": "FAIL",
        "candidate_signature": V6_DEVELOPMENT_ATTEMPT_01_CANDIDATE_SIGNATURE,
        "report_path": "evidence/retrieval-eval-v6-development-attempt-01.json",
        "report_sha256": V6_DEVELOPMENT_ATTEMPT_01_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_01_REPORT_CANONICAL_SHA256
        ),
        "calibration_receipt_path": (
            "evidence/retrieval-eval-v6-development-attempt-01-calibration.json"
        ),
        "failed_gates": [
            "global_mrr_at_5_delta",
            "semantic_mrr_at_5_delta",
            "exact_term_mrr_at_5_non_regression",
            "exact_term_recall_at_3_non_regression",
            "exact_term_citation_accuracy_non_regression",
            "code_symbol_mrr_at_5_non_regression",
            "code_symbol_recall_at_3_non_regression",
            "code_symbol_citation_accuracy_non_regression",
            "answerable_not_false_insufficient",
            "five_chunk_index_build",
        ],
    }
    assert freeze["development_attempts"][1] == {
        "attempt_number": 2,
        "status": "PASS",
        "candidate_signature": V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE,
        "report_path": "evidence/retrieval-eval-v6-development-attempt-02.json",
        "report_sha256": V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256
        ),
        "calibration_receipt_path": (
            "evidence/retrieval-eval-v6-development-attempt-02-calibration.json"
        ),
        "calibration_receipt_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
        ),
        "calibration_receipt_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
        ),
        "failed_gates": [],
    }
    assert len(freeze["development_attempts"]) == 2
    development_result = freeze["development_result"]
    assert development_result == {
        "status": "PASS",
        "holdout_status": "NOT_RUN",
        "candidate_signature_at_execution": (
            V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE
        ),
        "evaluation_definition_sha256": (
            "e27554144001af39ebd1572cf8120d821f837ee2e72f1c147990fc0772d00f46"
        ),
        "development_attempt_number": 2,
        "report_path": "evidence/retrieval-eval-v6-development-attempt-02.json",
        "report_sha256": V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256
        ),
        "calibration_receipt_path": (
            "evidence/retrieval-eval-v6-development-attempt-02-calibration.json"
        ),
        "calibration_receipt_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
        ),
        "calibration_receipt_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
        ),
        "state_path": "retrieval-eval-v6.state.json",
        "state_sha256": V6_DEVELOPMENT_STATE_RAW_SHA256,
        "state_canonical_json_sha256": V6_DEVELOPMENT_STATE_CANONICAL_SHA256,
        "failed_gates": [],
        "no_answer_strict_abstention": "36/36",
        "answerable_not_false_insufficient": "143/144",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "index_build_seconds": 0.182,
        "cpu_latency_p95_ms": 107.972,
        "programmatic_gate_count": 22,
        "programmatic_passed_gate_count": 22,
        "candidate_freeze": {
            "candidate_implementation_commit": (
                "702fe5aefbbd636c1a74c38b9ff94854dc929aff"
            ),
            "retrieval_config_canonical_sha256": V6_CONFIG_SHA256,
            "embedding_model": "BAAI/bge-small-zh-v1.5",
            "embedding_revision": "7999e1d3359715c523056ef9478215996d62a620",
            "embedding_weights_sha256": (
                "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
            ),
            "document_serialization_version": "eduagent-bge-document-v3",
            "query_serialization_version": "eduagent-bge-query-v2",
            "query_code_token_emphasis": "repeat-inline-code-literals-twice-v1",
            "vector_score_space": "bge-cls-sha256-anchor-projection-v1",
            "vector_representation_sha256": V6_VECTOR_REPRESENTATION_SHA256,
            "dependency_sbom_path": "retrieval-sbom-v1.json",
            "dependency_sbom_sha256": V6_SBOM_SHA256,
            "active_index_signature_sha256": V6_INDEX_SIGNATURE_SHA256,
            "evaluation_definition_sha256": (
                "e27554144001af39ebd1572cf8120d821f837ee2e72f1c147990fc0772d00f46"
            ),
        },
    }
    assert freeze["holdout_result"] == {
        "status": "NOT_RUN",
        "consumed": False,
        "candidate_signature_at_execution": None,
        "report_path": None,
    }
    disposition = freeze["version_disposition"]
    assert disposition["status"] == "CLOSED_PRE_HOLDOUT"
    assert disposition["development"] == "PASS_AS_EXECUTED"
    assert disposition["candidate"] == "DISQUALIFIED_PRE_HOLDOUT"
    assert disposition["next_dataset_id"] == "retrieval-eval-v7"
    assert disposition["plan_level_pre_holdout_gate"] == {
        "status": "FAIL",
        "reason_code": "V6_DEVELOPMENT_ANSWERABLE_COMPLETENESS_REQUIRED",
        "expected_answerable_not_false_insufficient": "144/144",
        "actual_answerable_not_false_insufficient": "143/144",
        "report_programmatic_gate": "at least 143 of 144",
        "report_programmatic_status": "PASS",
        "holdout_authorized": False,
        "blocker_report_path": (
            "evidence/retrieval-eval-v6-pre-holdout-plan-gate-blocker.json"
        ),
        "blocker_report_sha256": V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_RAW_SHA256,
        "blocker_report_canonical_json_sha256": (
            V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_CANONICAL_SHA256
        ),
    }
    assert freeze["version_disposition"]["holdout"] == {
        "status": "NOT_RUN",
        "reservation_created": False,
        "execution_started": False,
        "report_created": False,
        "consumed": False,
    }
    history = freeze["prior_version_history"]["retrieval_eval_v5"]
    assert history["dataset_sha256"] == V5_DATASET_SHA256
    assert history["freeze_sha256"] == V5_FINAL_FREEZE_SHA256
    assert history["final_state_sha256"] == V5_FINAL_STATE_SHA256
    assert history["holdout_report_sha256"] == V5_HOLDOUT_REPORT_SHA256
    assert history["holdout_consumed"] is True
    assert history["failed_gates"] == [
        "cross_chapter_recall_at_3_delta",
        "exact_term_mrr_at_5_non_regression",
        "exact_term_citation_accuracy_non_regression",
        "no_answer_strict_abstention",
    ]
    attempt_2_report = _read_json(V6_DEVELOPMENT_ATTEMPT_02_PATH)
    attempt_2_calibration = _read_json(V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH)
    blocker = _read_json(V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_PATH)
    state = _read_json(V6_STATE_PATH)
    assert _sha256(V6_DEVELOPMENT_ATTEMPT_02_PATH.read_bytes()) == (
        V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256
    )
    assert canonical_sha256(attempt_2_report) == (
        V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256
    )
    assert _sha256(V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH.read_bytes()) == (
        V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
    )
    assert canonical_sha256(attempt_2_calibration) == (
        V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
    )
    assert _sha256(V6_STATE_PATH.read_bytes()) == V6_DEVELOPMENT_STATE_RAW_SHA256
    assert canonical_sha256(state) == V6_DEVELOPMENT_STATE_CANONICAL_SHA256
    assert attempt_2_report["status"] == "PASS"
    assert attempt_2_report["split"] == "development"
    assert attempt_2_report["candidate_signature"] == (
        V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE
    )
    assert len(attempt_2_report["gates"]) == 22
    assert all(gate["passed"] for gate in attempt_2_report["gates"])
    assert attempt_2_report["metrics"]["answerable_not_insufficient_count"] == 143
    assert attempt_2_report["metrics"]["answerable_count"] == 144
    assert attempt_2_report["metrics"]["no_answer_strict_abstention_count"] == 36
    assert attempt_2_calibration["source_report"] == {
        "raw_sha256": V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256,
        "canonical_json_sha256": V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256,
    }
    assert attempt_2_calibration["scope"] == {
        "candidate_parameter_mutated": False,
        "development_truth_may_be_aggregated": True,
        "holdout_state_mutated": False,
        "holdout_truth_accessed": False,
        "split": "development",
    }
    assert [attempt["status"] for attempt in state["development_attempts"]] == [
        "FAIL",
        "PASS",
    ]
    assert state["development_attempts"][0]["candidate_signature"] == (
        V6_DEVELOPMENT_ATTEMPT_01_CANDIDATE_SIGNATURE
    )
    assert state["development_attempts"][1]["candidate_signature"] == (
        V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE
    )
    assert state["development_status"] == "PASS"
    assert state["candidate_signature"] == V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE
    assert "holdout" not in state
    assert not V6_HOLDOUT_REPORT_PATH.exists()
    assert _sha256(V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_PATH.read_bytes()) == (
        V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_RAW_SHA256
    )
    assert canonical_sha256(blocker) == (
        V6_PRE_HOLDOUT_PLAN_GATE_BLOCKER_CANONICAL_SHA256
    )
    assert blocker["development_attempt"] == {
        "attempt_number": 2,
        "status": "PASS_AS_EXECUTED",
        "candidate_signature": V6_DEVELOPMENT_ATTEMPT_02_CANDIDATE_SIGNATURE,
        "report_path": "evidence/retrieval-eval-v6-development-attempt-02.json",
        "report_sha256": V6_DEVELOPMENT_ATTEMPT_02_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_REPORT_CANONICAL_SHA256
        ),
        "calibration_receipt_path": (
            "evidence/retrieval-eval-v6-development-attempt-02-calibration.json"
        ),
        "calibration_receipt_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
        ),
        "calibration_receipt_canonical_json_sha256": (
            V6_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
        ),
        "state_path": "retrieval-eval-v6.state.json",
        "state_sha256": V6_DEVELOPMENT_STATE_RAW_SHA256,
        "state_canonical_json_sha256": V6_DEVELOPMENT_STATE_CANONICAL_SHA256,
        "programmatic_gate_count": 22,
        "programmatic_passed_gate_count": 22,
    }
    assert blocker["frozen_candidate"] == development_result["candidate_freeze"]
    assert blocker["plan_level_pre_holdout_gate"] == {
        "id": "development_answerable_completeness",
        "status": "FAIL",
        "reason_code": "V6_DEVELOPMENT_ANSWERABLE_COMPLETENESS_REQUIRED",
        "expected": "144 of 144 answerable cases must not be knowledge_insufficient",
        "actual": "143 of 144 answerable cases were not knowledge_insufficient",
        "report_programmatic_gate": "at least 143 of 144",
        "report_programmatic_status": "PASS",
        "interpretation": (
            "The plan-level eligibility rule is stricter than the immutable "
            "programmatic report gate; it does not alter that report or its "
            "state-machine PASS."
        ),
        "holdout_authorized": False,
    }
    assert blocker["holdout"] == disposition["holdout"]
    assert blocker["version_disposition"] == {
        "development": "PASS_AS_EXECUTED",
        "candidate": "DISQUALIFIED_PRE_HOLDOUT",
        "status": "CLOSED_PRE_HOLDOUT",
        "next_dataset_id": "retrieval-eval-v7",
    }


def test_v6_keyword_baseline_is_frozen_without_external_dispatch():
    dataset = load_evaluation_dataset(
        V6_DATASET_PATH,
        freeze_path=V6_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V6_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V6_FREEZE_PATH,
    )

    assert dataset.sha256 == V6_DATASET_SHA256
    assert _sha256(V6_BASELINE_PATH.read_bytes()) == V6_BASELINE_SHA256
    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_id"] == "retrieval-eval-v6"
    assert baseline["dataset_sha256"] == V6_DATASET_SHA256
    for split, case_count, answerable_count, no_answer_count in (
        ("development", 180, 144, 36),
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


def test_v6_generator_check_is_read_only_and_passes():
    paths = (V6_DATASET_PATH, V6_FREEZE_PATH, V6_BASELINE_PATH)
    before = {path: path.read_bytes() for path in paths}
    completed = subprocess.run(
        [sys.executable, str(GENERATOR_PATH), "--check"],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert json.loads(completed.stdout) == {
        "status": "PASS",
        "dataset_sha256": V6_DATASET_SHA256,
        "initial_data_freeze_sha256": V6_INITIAL_DATA_FREEZE_SHA256,
        "current_freeze_sha256": _sha256(V6_FREEZE_PATH.read_bytes()),
        "baseline_sha256": V6_BASELINE_SHA256,
    }
    assert {path: path.read_bytes() for path in paths} == before


def test_v6_frozen_json_has_one_lf_and_no_bom():
    for path in (V6_DATASET_PATH, V6_FREEZE_PATH, V6_BASELINE_PATH):
        raw = path.read_bytes()
        assert raw.startswith(b"{")
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert raw.endswith(b"\n")
        assert not raw.endswith(b"\n\n")
        assert b"\r" not in raw
        assert canonical_sha256(_read_json(path))
