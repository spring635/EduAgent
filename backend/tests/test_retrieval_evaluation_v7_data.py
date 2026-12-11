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
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from scripts import finalize_retrieval_eval_v7_holdout as v7_holdout_finalizer
from scripts import run_retrieval_eval_v7_holdout_once as v7_holdout_once


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
V6_DATASET_PATH = DATA_DIR / "retrieval-eval-v6.json"
V6_FREEZE_PATH = DATA_DIR / "retrieval-eval-v6.freeze.json"
V7_DATASET_PATH = DATA_DIR / "retrieval-eval-v7.json"
V7_FREEZE_PATH = DATA_DIR / "retrieval-eval-v7.freeze.json"
V7_BASELINE_PATH = DATA_DIR / "retrieval-eval-v7-keyword-baseline.json"
GENERATOR_PATH = BACKEND_DIR / "scripts" / "generate_retrieval_eval_v7.py"
DEVELOPMENT_FREEZE_SCRIPT_PATH = (
    BACKEND_DIR / "scripts" / "freeze_retrieval_eval_v7_development.py"
)
HOLDOUT_FINALIZER_SCRIPT_PATH = (
    BACKEND_DIR / "scripts" / "finalize_retrieval_eval_v7_holdout.py"
)
V7_STATE_PATH = DATA_DIR / "retrieval-eval-v7.state.json"
V7_DEVELOPMENT_ATTEMPT_01_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-development-attempt-01.json"
)
V7_DEVELOPMENT_ATTEMPT_02_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-development-attempt-02.json"
)
V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-development-attempt-02-calibration.json"
)
V7_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-holdout-once.json"
)
V7_ACCEPTANCE_REPORT_PATH = (
    DATA_DIR / "evidence" / "stage6-offline-acceptance-v7.md"
)
V7_PRE_HOLDOUT_GATES_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v7-pre-holdout-gates.json"
)

V7_CANDIDATE_COMMIT = "638d32d75e9d06d390989b539016e360bf5cf415"
V7_PASSING_CANDIDATE_SIGNATURE = (
    "sha256:520331c33e16f1b024d7e537fa0a246781912150ae92f3160f09dd91ddcc144b"
)
V7_EVALUATION_DEFINITION_SHA256 = (
    "34d4afabe83370f92b3ff6300e57ed2a7d7553a5cb027e2fde3127122ae74079"
)
V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256 = (
    "e6a1dcec6e1adb142325cdfa1be167029e57bd78ac97f5241db064f10afeedb2"
)
V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256 = (
    "b402ea5f3f0dadee589a024f7c0c627ae5c84c86687911c273fb1492d8757a90"
)
V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256 = (
    "5ff919f39100a480c501240b6f7368f9cb7c7c27a183f6a3e49b7b903e16cdb9"
)
V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256 = (
    "560b440e143e162ca337aebe23f1f7271ad4df82f085e1fc276c5eca05803582"
)
V7_STATE_RAW_SHA256 = (
    "34f6cad155ac0fef416f1ba6f736f3134590ddcc648ff5c90a7363751fdf031a"
)
V7_STATE_CANONICAL_SHA256 = (
    "83402e4e33a1caa00b910f07b753e344754c10d2c032e420da952fb315743425"
)
V7_RETRIEVAL_CONFIG_CANONICAL_SHA256 = (
    "bdfa9f0041b463b9904df63dd53a8cd07d17d41d95f21be68c66251966d99466"
)
V7_ACTIVE_INDEX_SIGNATURE_SHA256 = (
    "4ed6dd11fbf90835465f0058c465fbfe9411000be2bb1798404c33ca6b257130"
)
V7_SBOM_SHA256 = "1d63dc80897cc868c02f91ae405a237e5d524be443af12c41e415ac74eff5772"
V7_VECTOR_REPRESENTATION_SHA256 = (
    "04be24f8eaef616876e792e96a7eae00e551e7bedddff3b1c628ee16e44843d2"
)
V7_PRE_HOLDOUT_FREEZE_RAW_SHA256 = (
    "53e703119fcd4cd50e4311394b1daced4cd8b3020088c4479b52d5a686ac91ba"
)
V7_PRE_HOLDOUT_FREEZE_CANONICAL_SHA256 = (
    "24a8ddb3f041e6c2896890da54fbefbe66ebd9ae435efbcde5457d564c8bf36e"
)
V7_HOLDOUT_REPORT_RAW_SHA256 = (
    "3b6430c4816d19a21067a01135a1aa4300b64241dbd280a8105173ce53fda29e"
)
V7_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "296eb619e3d27f8d685e0734b02eb155425630f9786f2c4532cbd8ad17280416"
)
V7_FINAL_STATE_RAW_SHA256 = (
    "1e87f91044d3d2585b31e7873b13d98020b2a2266cb57651d77d85450ed1c574"
)
V7_FINAL_STATE_CANONICAL_SHA256 = (
    "7e007e0e6fed66bd108f099009923055c6b79b7d704fc2c7e8a9cf5ae3e9ab4d"
)
V7_HOLDOUT_RESERVATION_ID = (
    "f930cd42a9ad8f68591a81545ca5eb5802ccd875822cfc5beb22548b989b29b9"
)

V7_DATASET_SHA256 = (
    "89952a1dcac62acfc9cd7b80a471e11e36a189d0b7b28c785b7c8fc9fee93d2f"
)
V7_INITIAL_DATA_FREEZE_SHA256 = (
    "d2f85a7994b1ca0d42f1a3eff8e7794ab1c44a92b45942e424719857a09a4ac1"
)
V7_BASELINE_SHA256 = (
    "6ca60a25f95bb1380e49fc24fec3e58fb606729b54927ff3729fe641c6b8ceb0"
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


def test_v7_loader_binds_strict_public_development_protocol():
    dataset = load_evaluation_dataset(
        V7_DATASET_PATH,
        freeze_path=V7_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )

    assert dataset.dataset_id == "retrieval-eval-v7"
    assert dataset.dataset_version == "7"
    assert len(dataset.cases) == 210
    assert dataset.split_group_counts == {
        **{("development", group): 36 for group in GROUPS},
        **{("holdout", group): 6 for group in GROUPS},
    }
    assert dataset.development_gate_policy == {
        "strict_answerable_acceptance": "all",
        "answerable_not_false_insufficient": "144/144",
        "allowed_false_insufficient_count": 0,
        "expected_case_count": 180,
        "expected_answerable_case_count": 144,
        "expected_no_answer_case_count": 36,
        "groups": {group: 36 for group in GROUPS},
        "v6_unconsumed_holdout_promoted": False,
        "policy_reason": "v6 did not consume its holdout; v7 may not convert private holdout truth into development calibration",
    }


def test_v7_inherits_only_public_v6_development_and_freezes_new_holdout():
    v6 = _read_json(V6_DATASET_PATH)
    v6_freeze = _read_json(V6_FREEZE_PATH)
    v7 = _read_json(V7_DATASET_PATH)
    freeze = _read_json(V7_FREEZE_PATH)

    v6_cases = v6["cases"]
    v7_cases = v7["cases"]
    assert isinstance(v6_cases, list)
    assert isinstance(v7_cases, list)
    public_v6_development_ids = {
        case["case_id"] for case in v6_cases if case["split"] == "development"
    }
    unconsumed_v6_holdout_ids = {
        case["case_id"] for case in v6_cases if case["split"] == "holdout"
    }

    assert len(public_v6_development_ids) == 180
    assert len(unconsumed_v6_holdout_ids) == 30
    assert v6_freeze["holdout_result"] == {
        "status": "NOT_RUN",
        "consumed": False,
        "candidate_signature_at_execution": None,
        "report_path": None,
    }

    assert v7["dataset_id"] == "retrieval-eval-v7"
    assert v7["dataset_version"] == "7"
    assert _sha256(V7_DATASET_PATH.read_bytes()) == V7_DATASET_SHA256
    assert len(v7_cases) == 210
    assert Counter(case["split"] for case in v7_cases) == {
        "development": 180,
        "holdout": 30,
    }
    assert {
        split: Counter(case["group"] for case in v7_cases if case["split"] == split)
        for split in ("development", "holdout")
    } == {
        "development": {group: 36 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }

    inherited = [
        case
        for case in v7_cases
        if case["lineage"].get("source_dataset_id") == "retrieval-eval-v6"
    ]
    new_holdout = [
        case for case in v7_cases if case["lineage"].get("source_dataset_id") is None
    ]
    assert len(inherited) == 180
    assert len(new_holdout) == 30
    assert {
        case["lineage"]["source_case_id"] for case in inherited
    } == public_v6_development_ids
    assert not {
        case["lineage"]["source_case_id"] for case in inherited
    }.intersection(unconsumed_v6_holdout_ids)
    for case in inherited:
        assert case["split"] == "development"
        assert case["lineage"]["source_split"] == "development"
        assert case["lineage"]["query_and_truth_transformation"] == "none"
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

    history = v7["version_history"]
    assert history["source_holdout_consumed"] is False
    assert history["inherited_source_development_case_count"] == 180
    assert history["inherited_source_holdout_case_count"] == 0
    assert history["source_strict_development_answerable_not_false_insufficient"] == (
        "143/144"
    )
    assert history["source_required_development_answerable_not_false_insufficient"] == (
        "144/144"
    )

    audit = v7["version_query_audit"]
    assert audit["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
        "retrieval-eval-v3",
        "retrieval-eval-v4",
        "retrieval-eval-v5",
        "retrieval-eval-v6",
    ]
    assert audit["historical_case_count"] == 810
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

    assert freeze["dataset_id"] == "retrieval-eval-v7"
    assert freeze["dataset_sha256"] == V7_DATASET_SHA256
    assert freeze["initial_data_freeze_sha256"] == V7_INITIAL_DATA_FREEZE_SHA256
    assert freeze["scope"]["query_case_count"] == 210
    assert freeze["scope"]["cumulative_public_development_case_count"] == 180
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {group: 36 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }
    assert freeze["gate_policy_version"] == "knowledge.retrieval-eval-gate-policy.v2"
    assert freeze["development_gate_policy"] == {
        "strict_answerable_acceptance": "all",
        "answerable_not_false_insufficient": "144/144",
        "allowed_false_insufficient_count": 0,
        "expected_case_count": 180,
        "expected_answerable_case_count": 144,
        "expected_no_answer_case_count": 36,
        "groups": {group: 36 for group in GROUPS},
        "v6_unconsumed_holdout_promoted": False,
        "policy_reason": "v6 did not consume its holdout; v7 may not convert private holdout truth into development calibration",
    }
    assert freeze["candidate_parameters"]["candidate_binding"]["status"] == (
        "PENDING_FIRST_AUTHORITATIVE_V7_DEVELOPMENT"
    )
    assert freeze["candidate_parameters"]["config_reference_status"] == (
        "PRE_V7_CANDIDATE_FREEZE_REFERENCE_ONLY"
    )
    assert [attempt["status"] for attempt in freeze["development_attempts"]] == [
        "FAIL",
        "PASS",
    ]
    assert freeze["development_result"]["status"] == "PASS"
    assert freeze["development_result"]["holdout_status"] == "PASS"
    assert freeze["holdout_result"]["status"] == "PASS"
    assert freeze["holdout_result"]["consumed"] is True
    assert freeze["version_disposition"]["status"] == "HOLDOUT_PASS"


def test_v7_development_pass_freeze_preserves_attempt_history_and_candidate_identity():
    freeze = _read_json(V7_FREEZE_PATH)
    state = _read_json(V7_STATE_PATH)
    attempt_01 = _read_json(V7_DEVELOPMENT_ATTEMPT_01_PATH)
    attempt_02 = _read_json(V7_DEVELOPMENT_ATTEMPT_02_PATH)
    calibration = _read_json(V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH)

    assert _sha256(V7_DEVELOPMENT_ATTEMPT_02_PATH.read_bytes()) == (
        V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256
    )
    assert canonical_sha256(attempt_02) == V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256
    assert _sha256(V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH.read_bytes()) == (
        V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
    )
    assert canonical_sha256(calibration) == (
        V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
    )
    assert _sha256(V7_STATE_PATH.read_bytes()) == V7_FINAL_STATE_RAW_SHA256
    assert canonical_sha256(state) == V7_FINAL_STATE_CANONICAL_SHA256

    attempts = freeze["development_attempts"]
    assert [attempt["attempt_number"] for attempt in attempts] == [1, 2]
    assert [attempt["status"] for attempt in attempts] == ["FAIL", "PASS"]
    assert attempts[0]["candidate_signature"] == attempt_01["candidate_signature"]
    assert attempts[0]["failed_gates"] == ["answerable_not_false_insufficient"]
    assert attempts[1] == {
        "attempt_number": 2,
        "status": "PASS",
        "candidate_signature": V7_PASSING_CANDIDATE_SIGNATURE,
        "report_path": "evidence/retrieval-eval-v7-development-attempt-02.json",
        "report_sha256": V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256,
        "report_raw_sha256": V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256,
        "report_canonical_json_sha256": V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256,
        "failed_gates": [],
        "calibration_receipt_path": (
            "evidence/retrieval-eval-v7-development-attempt-02-calibration.json"
        ),
        "calibration_receipt_sha256": V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256,
        "calibration_receipt_canonical_json_sha256": (
            V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
        ),
    }

    result = freeze["development_result"]
    assert result["status"] == "PASS"
    assert result["holdout_status"] == "PASS"
    assert result["candidate_signature_at_execution"] == V7_PASSING_CANDIDATE_SIGNATURE
    assert result["evaluation_definition_sha256"] == V7_EVALUATION_DEFINITION_SHA256
    assert result["development_attempt_number"] == 2
    assert result["report_sha256"] == V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256
    assert result["report_raw_sha256"] == V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256
    assert result["report_canonical_json_sha256"] == (
        V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256
    )
    assert result["calibration_receipt_sha256"] == (
        V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_RAW_SHA256
    )
    assert result["calibration_receipt_canonical_json_sha256"] == (
        V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_CANONICAL_SHA256
    )
    assert result["state_sha256"] == V7_STATE_RAW_SHA256
    assert result["state_canonical_json_sha256"] == V7_STATE_CANONICAL_SHA256
    assert result["failed_gates"] == []
    assert result["no_answer_strict_abstention"] == "36/36"
    assert result["answerable_not_false_insufficient"] == "144/144"
    assert result["programmatic_gate_count"] == 22
    assert result["programmatic_passed_gate_count"] == 22
    assert result["runtime_network_dispatch_count"] == 0
    assert result["external_call_count"] == 0
    assert result["external_cost_usd"] == 0.0
    assert result["cpu_latency_p95_ms"] <= 500.0
    assert result["index_build_seconds"] <= 60.0

    candidate = result["candidate_freeze"]
    assert candidate["candidate_implementation_commit"] == V7_CANDIDATE_COMMIT
    assert candidate["candidate_signature"] == V7_PASSING_CANDIDATE_SIGNATURE
    assert candidate["retrieval_config_canonical_sha256"] == (
        V7_RETRIEVAL_CONFIG_CANONICAL_SHA256
    )
    assert candidate["active_index_signature_sha256"] == (
        V7_ACTIVE_INDEX_SIGNATURE_SHA256
    )
    assert candidate["dependency_sbom_sha256"] == V7_SBOM_SHA256
    assert candidate["vector_representation_sha256"] == (
        V7_VECTOR_REPRESENTATION_SHA256
    )
    assert candidate["evaluation_definition_sha256"] == V7_EVALUATION_DEFINITION_SHA256
    assert candidate["embedding_revision"] == "7999e1d3359715c523056ef9478215996d62a620"
    assert candidate["active_index_status"] == "validated"

    assert state["development_status"] == "PASS"
    assert state["active_development_attempt"] == 2
    assert state["candidate_signature"] == V7_PASSING_CANDIDATE_SIGNATURE
    assert [attempt["status"] for attempt in state["development_attempts"]] == [
        "FAIL",
        "PASS",
    ]
    assert calibration["candidate_signature"] == V7_PASSING_CANDIDATE_SIGNATURE
    assert calibration["scope"]["split"] == "development"
    assert calibration["scope"]["holdout_truth_accessed"] is False
    assert calibration["scope"]["holdout_state_mutated"] is False
    assert calibration["scope"]["candidate_parameter_mutated"] is False
    assert calibration["scope"]["development_truth_may_be_aggregated"] is True
    assert V7_HOLDOUT_REPORT_PATH.exists()
    assert freeze["holdout_result"]["status"] == "PASS"
    assert freeze["holdout_result"]["consumed"] is True
    assert freeze["version_disposition"]["status"] == "HOLDOUT_PASS"


def test_v7_terminal_finalizer_check_is_evidence_only_and_passes():
    before = {
        path: path.read_bytes()
        for path in (
            V7_FREEZE_PATH,
            V7_STATE_PATH,
            V7_DEVELOPMENT_ATTEMPT_02_PATH,
            V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH,
            V7_HOLDOUT_REPORT_PATH,
        )
    }
    completed = subprocess.run(
        [
            sys.executable,
            str(HOLDOUT_FINALIZER_SCRIPT_PATH),
            "--check",
            "--candidate-commit",
            V7_CANDIDATE_COMMIT,
        ],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    result = json.loads(completed.stdout)
    assert result == {
        "candidate_signature": V7_PASSING_CANDIDATE_SIGNATURE,
        "dataset_id": "retrieval-eval-v7",
        "holdout_consumed": True,
        "holdout_status": "PASS",
        "report_raw_sha256": V7_HOLDOUT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": V7_HOLDOUT_REPORT_CANONICAL_SHA256,
        "stage6_offline_status": "OFFLINE_PASS",
        "stage7_offline_development": "ALLOWED",
        "status": "PASS",
    }
    assert {
        path: path.read_bytes()
        for path in (
            V7_FREEZE_PATH,
            V7_STATE_PATH,
            V7_DEVELOPMENT_ATTEMPT_02_PATH,
            V7_DEVELOPMENT_ATTEMPT_02_CALIBRATION_PATH,
            V7_HOLDOUT_REPORT_PATH,
        )
    } == before


def test_v7_terminal_finalizer_check_reads_frozen_candidate_blobs_not_worktree(
    monkeypatch: pytest.MonkeyPatch,
):
    """An immutable check must remain valid after later implementation work.

    ``--check`` validates the recorded v7 candidate, not whichever unrelated
    candidate happens to occupy the active worktree.  Write/dry-run continue
    to use the stricter live-tree guard before any terminal evidence mutation.
    """

    freeze = _read_json(V7_FREEZE_PATH)
    candidate = freeze["development_result"]["candidate_freeze"]

    def _unexpected_live_tree_check(_candidate_commit: str) -> None:
        pytest.fail("historical --check must not inspect the mutable worktree")

    monkeypatch.setattr(
        v7_holdout_once,
        "_assert_candidate_git_clean",
        _unexpected_live_tree_check,
    )

    v7_holdout_finalizer._assert_candidate_still_frozen(
        V7_CANDIDATE_COMMIT,
        candidate,
        frozen_check=True,
    )


def test_v7_pre_holdout_gate_receipt_binds_the_frozen_development_pass():
    receipt = _read_json(V7_PRE_HOLDOUT_GATES_PATH)
    freeze = _read_json(V7_FREEZE_PATH)
    pre_holdout_freeze = v7_holdout_finalizer._pre_holdout_freeze_view(freeze)
    dataset = _read_json(V7_DATASET_PATH)
    report = _read_json(V7_DEVELOPMENT_ATTEMPT_02_PATH)

    assert receipt["contract_version"] == (
        "knowledge.retrieval-eval-pre-holdout-gate-receipt.v1"
    )
    assert receipt["overall_status"] == "PASS"
    assert receipt["binding_correction"] == {
        "reason": (
            "The generic state-machine preflight expects "
            "development_result.report_sha256 to carry the report's raw "
            "SHA-256, while the first v7 development-freeze writer recorded "
            "its canonical JSON SHA-256 there."
        ),
        "correction": (
            "The append-only development evidence now stores the existing "
            "report raw SHA-256 in that compatibility field and retains "
            "report_canonical_json_sha256 separately."
        ),
        "holdout_reservation_created": False,
        "holdout_report_created": False,
        "holdout_truth_accessed": False,
    }
    assert {gate["id"] for gate in receipt["gates"]} == (
        v7_holdout_once.EXPECTED_GATE_IDS
    )
    assert all(gate["result"] == "PASS" for gate in receipt["gates"])
    assert receipt["candidate"] == {
        "commit": V7_CANDIDATE_COMMIT,
        "signature": V7_PASSING_CANDIDATE_SIGNATURE,
        "implementation_diff_from_commit": 0,
        "implementation_change_after_candidate_freeze_allowed": False,
    }
    assert receipt["frozen_identity"] == freeze["development_result"][
        "candidate_freeze"
    ]
    assert receipt["development_freeze"] == {
        "freeze_commit": "a3d055d2bb5af9143c46f6dff9d93aeb99c76a1f",
        "freeze_path": "retrieval-eval-v7.freeze.json",
        "freeze_raw_sha256": V7_PRE_HOLDOUT_FREEZE_RAW_SHA256,
        "freeze_canonical_json_sha256": V7_PRE_HOLDOUT_FREEZE_CANONICAL_SHA256,
        "state_path": "retrieval-eval-v7.state.json",
        "state_raw_sha256": V7_STATE_RAW_SHA256,
        "state_canonical_json_sha256": V7_STATE_CANONICAL_SHA256,
        "development_attempt": 2,
        "development_report_path": (
            "evidence/retrieval-eval-v7-development-attempt-02.json"
        ),
        "development_report_raw_sha256": V7_DEVELOPMENT_ATTEMPT_02_RAW_SHA256,
        "development_report_canonical_json_sha256": (
            V7_DEVELOPMENT_ATTEMPT_02_CANONICAL_SHA256
        ),
        "development_status": "PASS",
        "development_case_count": 180,
        "development_answerable_not_false_insufficient": "144/144",
        "development_no_answer_strict_abstention": "36/36",
        "development_gate_count": 22,
        "development_passed_gate_count": 22,
    }
    assert receipt["holdout_precondition"] == {
        "status": "NOT_RUN",
        "consumed": False,
        "reservation_exists": False,
        "report_exists": False,
        "one_time_execution_authorized_after_this_receipt": True,
    }
    assert V7_HOLDOUT_REPORT_PATH.exists()
    assert freeze["holdout_result"]["status"] == "PASS"

    v7_holdout_once._validate_gate_receipt(
        path=V7_PRE_HOLDOUT_GATES_PATH,
        dataset=dataset,
        freeze=pre_holdout_freeze,
        development_report=report,
        development_state_raw_sha256=V7_STATE_RAW_SHA256,
        candidate_commit=V7_CANDIDATE_COMMIT,
        candidate_signature=V7_PASSING_CANDIDATE_SIGNATURE,
        root_protection={"receipt": receipt["protected_root_tree"]},
        pre_holdout_freeze=pre_holdout_freeze,
    )


def test_v7_unique_holdout_pass_is_consumed_and_hash_bound():
    freeze = _read_json(V7_FREEZE_PATH)
    state = _read_json(V7_STATE_PATH)
    report = _read_json(V7_HOLDOUT_REPORT_PATH)
    result = freeze["holdout_result"]

    assert _sha256(V7_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V7_HOLDOUT_REPORT_RAW_SHA256
    )
    assert canonical_sha256(report) == V7_HOLDOUT_REPORT_CANONICAL_SHA256
    assert _sha256(V7_STATE_PATH.read_bytes()) == V7_FINAL_STATE_RAW_SHA256
    assert canonical_sha256(state) == V7_FINAL_STATE_CANONICAL_SHA256
    assert report["status"] == "PASS"
    assert report["split"] == "holdout"
    assert report["candidate_signature"] == V7_PASSING_CANDIDATE_SIGNATURE
    assert report["evaluation_definition_sha256"] == V7_EVALUATION_DEFINITION_SHA256
    assert report["evaluation_reservation"] == V7_HOLDOUT_RESERVATION_ID
    assert len(report["gates"]) == 21
    assert all(gate["passed"] for gate in report["gates"])
    assert report["metrics"] == {
        "case_count": 30,
        "answerable_count": 24,
        "answerable_not_insufficient_count": 24,
        "no_answer_count": 6,
        "no_answer_strict_abstention_count": 6,
        "dataset_selector_resolution_rate": 1.0,
        "returned_selector_resolution_rate": 1.0,
        "fallback_count": 0,
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "telemetry_asserted_count": 30,
        "index_build_seconds": 0.169,
        "latency_p95_ms": 99.776,
        "global": {
            "case_count": 24,
            "citation_accuracy": 0.958333,
            "mrr_at_5": 0.979167,
            "recall_at_3": 1.0,
        },
        "groups": {
            "exact_term": {
                "case_count": 6,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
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
                "mrr_at_5": 0.916667,
                "recall_at_3": 1.0,
            },
            "cross_chapter": {
                "case_count": 6,
                "citation_accuracy": 1.0,
                "mrr_at_5": 1.0,
                "recall_at_3": 1.0,
            },
        },
    }

    assert result == {
        "status": "PASS",
        "consumed": True,
        "candidate_signature_at_execution": V7_PASSING_CANDIDATE_SIGNATURE,
        "evaluation_definition_sha256": V7_EVALUATION_DEFINITION_SHA256,
        "development_attempt_number": 2,
        "reservation_id": V7_HOLDOUT_RESERVATION_ID,
        "report_path": "evidence/retrieval-eval-v7-holdout-once.json",
        "report_sha256": V7_HOLDOUT_REPORT_RAW_SHA256,
        "report_raw_sha256": V7_HOLDOUT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": V7_HOLDOUT_REPORT_CANONICAL_SHA256,
        "state_path": "retrieval-eval-v7.state.json",
        "state_sha256": V7_FINAL_STATE_RAW_SHA256,
        "state_canonical_json_sha256": V7_FINAL_STATE_CANONICAL_SHA256,
        "pre_holdout_gate_receipt_path": (
            "evidence/retrieval-eval-v7-pre-holdout-gates.json"
        ),
        "pre_holdout_gate_receipt_raw_sha256": (
            "807a3386eb907615161263a59e7297857335cfe2a9a5a0d9ff89913ffb0ad6b0"
        ),
        "pre_holdout_gate_receipt_canonical_json_sha256": (
            "5d7595b6ffdd1c71af974361ac517b42460145c1b2101cb994be7e3b37caa24f"
        ),
        "failed_gates": [],
        "no_answer_strict_abstention": "6/6",
        "answerable_not_false_insufficient": "24/24",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "fallback_count": 0,
        "index_build_seconds": 0.169,
        "cpu_latency_p95_ms": 99.776,
        "programmatic_gate_count": 21,
        "programmatic_passed_gate_count": 21,
    }
    assert state["holdout_status"] == "PASS"
    assert state["holdout_reservation"] == V7_HOLDOUT_RESERVATION_ID
    assert state["holdout_report_sha256"] == V7_HOLDOUT_REPORT_CANONICAL_SHA256
    assert state["holdout"]["status"] == "PASS"
    assert state["holdout"]["report_raw_sha256"] == V7_HOLDOUT_REPORT_RAW_SHA256
    assert freeze["development_result"]["holdout_status"] == "PASS"
    assert freeze["version_disposition"] == {
        "status": "HOLDOUT_PASS",
        "development": "PASS",
        "candidate": "FROZEN",
        "stage6_offline_status": "OFFLINE_PASS",
        "stage7_offline_development": "ALLOWED",
        "holdout": {
            "status": "PASS",
            "consumed": True,
            "reservation_id": V7_HOLDOUT_RESERVATION_ID,
            "report_path": "evidence/retrieval-eval-v7-holdout-once.json",
        },
    }


def test_v7_offline_acceptance_report_preserves_scope_and_formal_boundaries():
    report = V7_ACCEPTANCE_REPORT_PATH.read_text(encoding="utf-8")

    for expected in (
        "STAGE6=OFFLINE_PASS",
        "HOLDOUT=PASS",
        "STAGE7_OFFLINE_DEVELOPMENT=ALLOWED",
        "REAL_LLM=NOT_VERIFIED",
        "PHASE4_6_EXIT_GATE=FAIL",
        "TASK7_FORMAL_GATE=BLOCKED",
        V7_HOLDOUT_REPORT_RAW_SHA256,
        V7_HOLDOUT_REPORT_CANONICAL_SHA256,
        V7_FINAL_STATE_RAW_SHA256,
        V7_FINAL_STATE_CANONICAL_SHA256,
        V7_HOLDOUT_RESERVATION_ID,
        "1 个文档、5 个 canonical chunk",
        "synthetic/test",
    ):
        assert expected in report


def test_v7_keyword_baseline_is_bound_to_frozen_data_only():
    v7 = _read_json(V7_DATASET_PATH)
    freeze = _read_json(V7_FREEZE_PATH)
    baseline = _read_json(V7_BASELINE_PATH)

    assert freeze["keyword_baseline"] == {
        "strategy": "knowledge.keyword-baseline.v1",
        "path": "retrieval-eval-v7-keyword-baseline.json",
        "sha256": V7_BASELINE_SHA256,
        "status": "FROZEN",
    }
    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_id"] == "retrieval-eval-v7"
    assert baseline["dataset_version"] == "7"
    assert _sha256(V7_BASELINE_PATH.read_bytes()) == V7_BASELINE_SHA256
    assert baseline["dataset_sha256"] == V7_DATASET_SHA256
    for split, case_count, answerable_count, no_answer_count in (
        ("development", 180, 144, 36),
        ("holdout", 30, 24, 6),
    ):
        metrics = baseline["splits"][split]["metrics"]
        assert metrics["case_count"] == case_count
        assert metrics["answerable_count"] == answerable_count
        assert metrics["no_answer_count"] == no_answer_count
        assert metrics["runtime_network_dispatch_count"] == 0
        assert metrics["external_call_count"] == 0
        assert metrics["external_cost_usd"] == 0.0
        assert metrics["fallback_count"] == 0
    assert v7["source_authorizations"]


def test_v7_generator_check_is_read_only_and_passes():
    paths = (V7_DATASET_PATH, V7_FREEZE_PATH, V7_BASELINE_PATH)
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
    assert result["status"] == "PASS"
    assert result["dataset_sha256"] == V7_DATASET_SHA256
    assert result["initial_data_freeze_sha256"] == V7_INITIAL_DATA_FREEZE_SHA256
    assert result["current_freeze_sha256"] == _sha256(V7_FREEZE_PATH.read_bytes())
    assert result["baseline_sha256"] == V7_BASELINE_SHA256
    assert {path: path.read_bytes() for path in paths} == before


def test_v7_frozen_json_has_one_lf_and_no_bom():
    for path in (V7_DATASET_PATH, V7_FREEZE_PATH, V7_BASELINE_PATH):
        raw = path.read_bytes()
        assert raw.startswith(b"{")
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert raw.endswith(b"\n")
        assert not raw.endswith(b"\n\n")
        assert b"\r" not in raw
        assert canonical_sha256(_read_json(path))
