from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import pytest

from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.canonical_hash_service import canonical_sha256
from app.services.knowledge_retrieval_service import (
    BGE_CODE_TOKEN_EMPHASIS_POLICY,
    BGE_DOCUMENT_SERIALIZATION_VERSION,
    BGE_MODEL_ID,
    BGE_MODEL_REVISION,
    BGE_MODEL_WEIGHTS_SHA256,
    BGE_QUERY_SERIALIZATION_VERSION,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
    VECTOR_REPRESENTATION_SHA256,
    VECTOR_SCORE_SPACE,
    normalized_retrieval_config,
)
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from app.services.retrieval_evaluation_service import (
    load_keyword_baseline_bundle,
)
from scripts import generate_retrieval_eval_v4


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "app" / "data" / "retrieval_eval"
V1_DATASET_PATH = DATA_DIR / "retrieval-eval-v1.json"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V3_FREEZE_PATH = DATA_DIR / "retrieval-eval-v3.freeze.json"
V3_STATE_PATH = DATA_DIR / "retrieval-eval-v3.state.json"
V3_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v3-holdout-once.json"
)
V4_DATASET_PATH = DATA_DIR / "retrieval-eval-v4.json"
V4_FREEZE_PATH = DATA_DIR / "retrieval-eval-v4.freeze.json"
V4_BASELINE_PATH = DATA_DIR / "retrieval-eval-v4-keyword-baseline.json"
V4_STATE_PATH = DATA_DIR / "retrieval-eval-v4.state.json"
V4_SBOM_PATH = DATA_DIR / "retrieval-sbom-v1.json"
V4_DEVELOPMENT_ATTEMPT_1_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-development-attempt-01.json"
)
V4_DEVELOPMENT_ATTEMPT_2_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-development-attempt-02.json"
)
V4_PRE_HOLDOUT_GATES_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-pre-holdout-gates.json"
)
V4_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-holdout-once.json"
)
GENERATOR_PATH = BACKEND_DIR / "scripts" / "generate_retrieval_eval_v4.py"

V3_DATASET_SHA256 = (
    "53a35bad532fdf12bdf3fc9f3d215612748d1d7b0e08cae2937cc8a2bded941b"
)
V3_FINAL_FREEZE_SHA256 = (
    "28383bcf18953fa323500fe03c81360cc8e19729e39ac45c03bb00021d7e852f"
)
V3_FINAL_STATE_SHA256 = (
    "bda8776c5784d0614eae027baa6947d71b37e230a33ad867ced67f26ed5e7f80"
)
V3_HOLDOUT_REPORT_SHA256 = (
    "bd5257b97f8c346d9a2d8f31a57f0eb33d09ddf1b2f4d51ed41c2b33cee3204f"
)
V4_DATASET_SHA256 = (
    "0be9491be2f2e3cf136c6c6e6cb0fc1f8afa7bbab95dc717ec827cb60405588c"
)
V4_BASELINE_SHA256 = (
    "ddff8d9f38e1e50b061384ca91456e3ed6985824a250bed7b73c779e9723c5c5"
)
V4_INITIAL_DATA_FREEZE_SHA256 = (
    "8bba6a25dd0674f73ac88ce8a904e109596c7841e440b8acc8e3fd781ba9c15f"
)
V4_EVALUATION_DEFINITION_SHA256 = (
    "8ee7da53c7a1110951edc69832d79dca503559559b9f0cc443fd2ced167fba82"
)
V4_PRE_REMEDIATION_CONFIG_SHA256 = (
    "66946722d5bf21a29a07547ddf71fa14160c5b447005920e3683b6e14436e5fe"
)
V4_ATTEMPT_1_CANDIDATE_SIGNATURE = (
    "sha256:bb3dd63122d37f53e8a68b3719fb9064b314b6b347540176b8cf73ddd8d272b7"
)
V4_CANDIDATE_SIGNATURE = (
    "sha256:f21f61a2d1aa3f8cb60ccfb79e282671689f29fc14734f7e94786506c7425fb3"
)
V4_ATTEMPT_1_REPORT_RAW_SHA256 = (
    "617d881f3fe33ab45cb8bed89db863fe66e80605f60250966d99eb09ecdf5969"
)
V4_ATTEMPT_1_REPORT_CANONICAL_SHA256 = (
    "bee39691957033705ac558662f9989ecd806562271d4260f2e74917761bc1c78"
)
V4_DEVELOPMENT_REPORT_RAW_SHA256 = (
    "25e262f1ec480ebf1da50569fc4a2cbceb2a26512c1036917b538282644548ae"
)
V4_DEVELOPMENT_REPORT_CANONICAL_SHA256 = (
    "a398f503a476572e720e0892253beb86739bcc482a936a3e00ba67f16d52a28c"
)
V4_DEVELOPMENT_STATE_RAW_SHA256 = (
    "80048321c646cb4bfabf3c39e46b83274859a766f81bad54d1d3b5a3d9e478c5"
)
V4_DEVELOPMENT_STATE_CANONICAL_SHA256 = (
    "bfe5de47b83a31280e423c9ff715a26665dee65a89509f727e07880acd1ae814"
)
V4_PRE_HOLDOUT_GATES_RAW_SHA256 = (
    "7a6277f820848f86b9399ac4a827f76687cdb0b4950b7fb6745781d90bee866d"
)
V4_PRE_HOLDOUT_GATES_CANONICAL_SHA256 = (
    "1bf063d74af4e1ceb98cb3a91af2c28aa8ebaca6217880bf1eb0c79a526cc78d"
)
V4_HOLDOUT_RESERVATION_ID = (
    "2668699eb5b6704eafd981f54a28d9e1dbadb896bc40c685f4ef2ea60ce356d4"
)
V4_HOLDOUT_REPORT_RAW_SHA256 = (
    "096f33dc1faa651c85f4a2e079e69c47e9675b9b2660dd6096985b983be4788c"
)
V4_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "5f3f539b047b2f319e4f45b8163a6a828bb704e5e14f0605930dc9da8796c11e"
)
V4_FINAL_STATE_RAW_SHA256 = (
    "4d3a1f415d88926978d29d8eb1394c9c83b69fdd9ebec247be98cccec8f7bb8b"
)
V4_FINAL_STATE_CANONICAL_SHA256 = (
    "a58b2be73a17a18320a979cbe51440b35a5c3f9517b841e09aaef8f8242701c7"
)
V4_CONFIG_SHA256 = (
    "bf89c7a118951b9bb547b9609730ecd930207c7f71457c9921f8b01f9cfa843c"
)
V4_INDEX_SIGNATURE_SHA256 = (
    "c7c6773aa2b04e18da68e389ef9306ac6ee36a9e3dbf307d6322a0c850880ac8"
)
V4_SBOM_SHA256 = (
    "1d63dc80897cc868c02f91ae405a237e5d524be443af12c41e415ac74eff5772"
)
V4_ID_NAMESPACE = "retrieval-eval-v4-opaque-case-id-v1"
V4_ORDER_NAMESPACE = "retrieval-eval-v4-case-order-v1"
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
V3_FAILED_GATES = [
    "exact_term_mrr_at_5_non_regression",
    "exact_term_citation_accuracy_non_regression",
    "code_symbol_mrr_at_5_non_regression",
    "code_symbol_recall_at_3_non_regression",
    "code_symbol_citation_accuracy_non_regression",
    "answerable_not_false_insufficient",
]
V4_ATTEMPT_1_FAILED_GATES = [
    "exact_term_mrr_at_5_non_regression",
    "exact_term_citation_accuracy_non_regression",
    "code_symbol_citation_accuracy_non_regression",
]


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _normalize_query(query: str) -> str:
    value = unicodedata.normalize("NFKC", query).lower()
    return "".join(
        character
        for character in value
        if not (
            character.isspace()
            or unicodedata.category(character)[0] in {"P", "S", "Z"}
        )
    )


def _template_normalizer(terms: list[str]):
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


def _trigram_jaccard(left: str, right: str) -> float:
    def trigrams(value: str) -> set[str]:
        normalized = _normalize_query(value)
        if len(normalized) <= 3:
            return {normalized}
        return {
            normalized[index : index + 3]
            for index in range(len(normalized) - 2)
        }

    left_grams = trigrams(left)
    right_grams = trigrams(right)
    return len(left_grams & right_grams) / len(left_grams | right_grams)


def test_v4_initial_frozen_artifacts_load_and_bind_raw_hashes():
    _, generated_initial_freeze = (
        generate_retrieval_eval_v4.build_artifacts()
    )
    dataset = load_evaluation_dataset(
        V4_DATASET_PATH,
        freeze_path=V4_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V4_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V4_FREEZE_PATH,
    )
    freeze = _read_json(V4_FREEZE_PATH)

    assert dataset.dataset_id == "retrieval-eval-v4"
    assert dataset.dataset_version == "4"
    assert len(dataset.cases) == 150
    assert dataset.dataset_selector_resolution_rate == 1.0
    assert dataset.sha256 == V4_DATASET_SHA256
    assert (
        dataset.evaluation_definition_sha256
        == V4_EVALUATION_DEFINITION_SHA256
    )
    assert _sha256(
        generate_retrieval_eval_v4._json_bytes(generated_initial_freeze)
    ) == (
        V4_INITIAL_DATA_FREEZE_SHA256
    )
    assert generate_retrieval_eval_v4.V4_INITIAL_DATA_FREEZE_SHA256 == (
        V4_INITIAL_DATA_FREEZE_SHA256
    )
    assert _sha256(V4_BASELINE_PATH.read_bytes()) == V4_BASELINE_SHA256
    assert freeze["dataset_sha256"] == dataset.sha256
    assert freeze["dataset_bytes"] == len(V4_DATASET_PATH.read_bytes())
    assert freeze["keyword_baseline"] == {
        "strategy": "knowledge.keyword-baseline.v1",
        "path": "retrieval-eval-v4-keyword-baseline.json",
        "sha256": V4_BASELINE_SHA256,
        "status": "FROZEN",
    }
    assert baseline["dataset_sha256"] == dataset.sha256
    assert all(
        b"\r\n" not in path.read_bytes()
        for path in (V4_DATASET_PATH, V4_FREEZE_PATH, V4_BASELINE_PATH)
    )


def test_v4_inherits_all_v3_query_and_truth_records_into_development():
    v3 = _read_json(V3_DATASET_PATH)
    v4 = _read_json(V4_DATASET_PATH)
    source_by_id = {case["case_id"]: case for case in v3["cases"]}
    inherited = [
        case
        for case in v4["cases"]
        if case["lineage"].get("source_dataset_id")
        == "retrieval-eval-v3"
    ]

    assert len(inherited) == 120
    assert {
        case["lineage"]["source_case_id"] for case in inherited
    } == set(source_by_id)
    for case in inherited:
        lineage = case["lineage"]
        source = source_by_id[lineage["source_case_id"]]
        assert case["split"] == "development"
        assert lineage["source_dataset_sha256"] == V3_DATASET_SHA256
        assert lineage["source_split"] == source["split"]
        assert lineage["query_and_truth_transformation"] == "none"
        assert all(case[field] == source[field] for field in TRUTH_FIELDS)


def test_v4_partition_truth_and_opaque_candidate_surface_are_frozen():
    raw = _read_json(V4_DATASET_PATH)
    freeze = _read_json(V4_FREEZE_PATH)
    counts = Counter(
        (case["split"], case["group"]) for case in raw["cases"]
    )
    new_cases = [
        case
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id") is None
    ]
    logical_keys = [
        case["lineage"]["evaluator_case_key"] for case in raw["cases"]
    ]

    assert counts == Counter(
        {
            **{("development", group): 24 for group in GROUPS},
            **{("holdout", group): 6 for group in GROUPS},
        }
    )
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {group: 24 for group in GROUPS},
        "holdout": {group: 6 for group in GROUPS},
    }
    assert len(new_cases) == 30
    assert Counter(case["group"] for case in new_cases) == Counter(
        {group: 6 for group in GROUPS}
    )
    assert all(case["split"] == "holdout" for case in new_cases)
    assert sum(
        not case["expected_knowledge_insufficient"] for case in new_cases
    ) == 24
    no_answer = [
        case for case in new_cases if case["group"] == "no_answer"
    ]
    assert all(
        case["expected_knowledge_insufficient"] is True
        and case["canonical_selector_ids"] == []
        and case["relevance_judgments"] == []
        for case in no_answer
    )
    assert all(case["query_tags"] == [] for case in new_cases)

    policy = raw["opaque_case_identity_policy"]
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
    assert logical_keys == sorted(
        logical_keys,
        key=lambda key: _sha256(f"{V4_ORDER_NAMESPACE}\0{key}"),
    )
    for case in raw["cases"]:
        logical_key = case["lineage"]["evaluator_case_key"]
        assert case["case_id"] == (
            "v4-case-"
            + _sha256(f"{V4_ID_NAMESPACE}\0{logical_key}")[:16]
        )
        assert re.fullmatch(r"v4-case-[0-9a-f]{16}", case["case_id"])
        assert case["split"] not in case["case_id"]
        assert case["group"] not in case["case_id"]


def test_v4_query_audit_independently_covers_all_recursive_history():
    raw = _read_json(V4_DATASET_PATH)
    audit = raw["version_query_audit"]
    historical = [
        case
        for path in (V1_DATASET_PATH, V2_DATASET_PATH, V3_DATASET_PATH)
        for case in _read_json(path)["cases"]
    ]
    new_cases = [
        case
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id") is None
    ]
    normalize_template = _template_normalizer(audit["template"]["terms"])
    historical_normalized = {
        _normalize_query(case["query"]) for case in historical
    }
    historical_templates = {
        normalize_template(case["query"]) for case in historical
    }
    new_normalized = [_normalize_query(case["query"]) for case in new_cases]
    new_templates = [normalize_template(case["query"]) for case in new_cases]
    historical_maximum = max(
        _trigram_jaccard(new_case["query"], historical_case["query"])
        for new_case in new_cases
        for historical_case in historical
    )
    internal_maximum = max(
        _trigram_jaccard(case["query"], prior["query"])
        for index, case in enumerate(new_cases)
        for prior in new_cases[:index]
    )

    assert len(historical) == 270
    assert audit["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
        "retrieval-eval-v3",
    ]
    assert audit["historical_case_count"] == 270
    assert audit["new_development_case_count"] == 0
    assert audit["new_holdout_case_count"] == 30
    assert len(new_normalized) == len(set(new_normalized)) == 30
    assert len(new_templates) == len(set(new_templates)) == 30
    assert historical_normalized.isdisjoint(new_normalized)
    assert historical_templates.isdisjoint(new_templates)
    assert historical_maximum < 0.55
    assert internal_maximum < 0.55
    assert round(historical_maximum, 6) == 0.409836
    assert round(internal_maximum, 6) == 0.122951
    assert audit["near_duplicate"] == {
        "algorithm": (
            "character-trigram Jaccard after normalized-query normalization"
        ),
        "reject_at_or_above": 0.55,
        "maximum_historical_similarity": 0.409836,
        "maximum_historical_pair": [
            "v4-case-239eb5206b4189e8",
            "v3-case-9ae19f0504a9e2ec",
        ],
        "maximum_internal_similarity": 0.122951,
        "maximum_internal_pair": [
            "v4-case-1ab39e2605e06c94",
            "v4-case-28cc3259c0b5d0a3",
        ],
        "status": "PASS",
    }


def test_v4_binds_complete_consumed_v3_holdout_failure_evidence():
    raw = _read_json(V4_DATASET_PATH)
    freeze = _read_json(V4_FREEZE_PATH)
    v3_freeze = _read_json(V3_FREEZE_PATH)
    v3_state = _read_json(V3_STATE_PATH)
    v3_report = _read_json(V3_HOLDOUT_REPORT_PATH)
    history = raw["version_history"]
    frozen_history = freeze["prior_version_history"]["retrieval_eval_v3"]

    assert _sha256(V3_DATASET_PATH.read_bytes()) == V3_DATASET_SHA256
    assert _sha256(V3_FREEZE_PATH.read_bytes()) == V3_FINAL_FREEZE_SHA256
    assert _sha256(V3_STATE_PATH.read_bytes()) == V3_FINAL_STATE_SHA256
    assert _sha256(V3_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V3_HOLDOUT_REPORT_SHA256
    )
    assert v3_freeze["version_disposition"]["status"] == "HOLDOUT_FAIL"
    assert v3_freeze["holdout_result"]["status"] == "FAIL"
    assert v3_freeze["holdout_result"]["consumed"] is True
    assert v3_state["holdout_status"] == "FAIL"
    assert v3_state["holdout"]["report_raw_sha256"] == (
        V3_HOLDOUT_REPORT_SHA256
    )
    assert v3_report["status"] == "FAIL"
    assert v3_report["metrics"]["no_answer_strict_abstention_count"] == 6
    assert v3_report["metrics"]["answerable_not_insufficient_count"] == 22

    assert history["source_dataset_sha256"] == V3_DATASET_SHA256
    assert history["source_freeze_sha256"] == V3_FINAL_FREEZE_SHA256
    assert history["source_state_sha256"] == V3_FINAL_STATE_SHA256
    assert history["source_holdout_report_sha256"] == (
        V3_HOLDOUT_REPORT_SHA256
    )
    assert history["source_evaluation_version_status"] == "HOLDOUT_FAIL"
    assert history["source_holdout_disposition"] == "FAIL"
    assert history["source_holdout_consumed"] is True
    assert history["source_holdout_failed_gates"] == V3_FAILED_GATES
    assert history["source_holdout_no_answer_strict_abstention"] == "6/6"
    assert (
        history["source_holdout_answerable_not_false_insufficient"]
        == "22/24"
    )

    assert frozen_history["dataset_sha256"] == V3_DATASET_SHA256
    assert frozen_history["freeze_sha256"] == V3_FINAL_FREEZE_SHA256
    assert frozen_history["final_state_sha256"] == V3_FINAL_STATE_SHA256
    assert frozen_history["holdout_report_sha256"] == (
        V3_HOLDOUT_REPORT_SHA256
    )
    assert frozen_history["evaluation_version_status"] == "HOLDOUT_FAIL"
    assert frozen_history["holdout_status"] == "FAIL"
    assert frozen_history["holdout_consumed"] is True
    assert frozen_history["failed_gates"] == V3_FAILED_GATES
    assert frozen_history["no_answer_strict_abstention"] == "6/6"
    assert frozen_history["answerable_not_false_insufficient"] == "22/24"


def test_v4_candidate_reference_gates_and_initial_state_are_fail_closed():
    v3_freeze = _read_json(V3_FREEZE_PATH)
    _, freeze = generate_retrieval_eval_v4.build_artifacts()
    candidate = freeze["candidate_parameters"]

    assert freeze["gates"] == v3_freeze["gates"]
    assert candidate["strategy"] == "bm25-exact-cosine-rrf"
    assert candidate["keyword"] == {
        "algorithm": "pure-python-bm25",
        "k1": 1.2,
        "b": 0.75,
    }
    assert candidate["vector"]["algorithm"] == "exact-cosine"
    assert candidate["fusion"]["algorithm"] == "RRF"
    assert candidate["fusion"]["k"] == 60
    assert candidate["config_canonical_sha256"] == (
        V4_PRE_REMEDIATION_CONFIG_SHA256
    )
    assert candidate["config_reference_status"] == (
        "PRE_REMEDIATION_ONLY_NOT_V4_CANDIDATE_FREEZE"
    )
    assert candidate["candidate_binding"]["status"] == (
        "PENDING_FIRST_AUTHORITATIVE_V4_DEVELOPMENT"
    )
    assert candidate["candidate_binding"]["input_fields"] == [
        "case_id",
        "query",
        "query_tags",
    ]
    assert candidate["semantic_only_ambiguity"] == {
        "mode": "fail_closed",
        "applies_when": (
            "no_required_points_and_no_positive_bm25_candidate"
        ),
        "metric": "raw_top1_minus_top2_vector_cosine",
        "raw_max_cosine_lower_inclusive": 0.475,
        "raw_max_cosine_upper_exclusive": 0.5,
        "minimum_margin": 0.002,
        "comparison": "reject_below",
    }
    assert freeze["development_attempts"] == []
    assert freeze["development_result"] == {
        "status": "NOT_RUN",
        "holdout_status": "NOT_RUN",
        "candidate_signature_at_execution": None,
        "report_path": None,
    }
    assert freeze["holdout_result"] == {
        "status": "NOT_RUN",
        "consumed": False,
        "candidate_signature_at_execution": None,
        "report_path": None,
    }
    assert freeze["version_disposition"] == {
        "status": "OPEN_DEVELOPMENT",
        "holdout": {"status": "NOT_RUN", "consumed": False},
    }


def test_v4_development_pass_evidence_and_candidate_freeze_are_hash_bound():
    freeze = _read_json(V4_FREEZE_PATH)
    state = _read_json(V4_STATE_PATH)
    attempt_1 = _read_json(V4_DEVELOPMENT_ATTEMPT_1_PATH)
    report = _read_json(V4_DEVELOPMENT_ATTEMPT_2_PATH)
    result = freeze["development_result"]
    candidate_freeze = result["candidate_freeze"]

    assert freeze["initial_data_freeze_sha256"] == (
        V4_INITIAL_DATA_FREEZE_SHA256
    )
    assert freeze["development_attempts"] == [
        {
            "attempt_number": 1,
            "status": "FAIL",
            "candidate_signature": V4_ATTEMPT_1_CANDIDATE_SIGNATURE,
            "report_path": (
                "evidence/retrieval-eval-v4-development-attempt-01.json"
            ),
            "report_sha256": V4_ATTEMPT_1_REPORT_RAW_SHA256,
            "report_canonical_json_sha256": (
                V4_ATTEMPT_1_REPORT_CANONICAL_SHA256
            ),
            "failed_gates": V4_ATTEMPT_1_FAILED_GATES,
        },
        {
            "attempt_number": 2,
            "status": "PASS",
            "candidate_signature": V4_CANDIDATE_SIGNATURE,
            "report_path": (
                "evidence/retrieval-eval-v4-development-attempt-02.json"
            ),
            "report_sha256": V4_DEVELOPMENT_REPORT_RAW_SHA256,
            "report_canonical_json_sha256": (
                V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
            ),
            "failed_gates": [],
        },
    ]
    assert result == {
        "status": "PASS",
        "holdout_status": "FAIL",
        "candidate_signature_at_execution": V4_CANDIDATE_SIGNATURE,
        "evaluation_definition_sha256": V4_EVALUATION_DEFINITION_SHA256,
        "development_attempt_number": 2,
        "report_path": (
            "evidence/retrieval-eval-v4-development-attempt-02.json"
        ),
        "report_sha256": V4_DEVELOPMENT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": (
            V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
        ),
        "state_path": "retrieval-eval-v4.state.json",
        "state_sha256": V4_DEVELOPMENT_STATE_RAW_SHA256,
        "failed_gates": [],
        "candidate_freeze": {
            "retrieval_config_canonical_sha256": V4_CONFIG_SHA256,
            "embedding_model": BGE_MODEL_ID,
            "embedding_revision": BGE_MODEL_REVISION,
            "embedding_weights_sha256": BGE_MODEL_WEIGHTS_SHA256,
            "document_serialization_version": (
                BGE_DOCUMENT_SERIALIZATION_VERSION
            ),
            "query_serialization_version": BGE_QUERY_SERIALIZATION_VERSION,
            "query_code_token_emphasis": BGE_CODE_TOKEN_EMPHASIS_POLICY,
            "vector_score_space": VECTOR_SCORE_SPACE,
            "vector_representation_sha256": (
                VECTOR_REPRESENTATION_SHA256
            ),
            "dependency_sbom_path": "retrieval-sbom-v1.json",
            "dependency_sbom_sha256": V4_SBOM_SHA256,
            "active_index_signature_sha256": V4_INDEX_SIGNATURE_SHA256,
            "evaluation_definition_sha256": (
                V4_EVALUATION_DEFINITION_SHA256
            ),
        },
    }
    assert candidate_freeze["retrieval_config_canonical_sha256"] == (
        canonical_sha256(
            normalized_retrieval_config(LEGACY_HYBRID_RETRIEVAL_CONFIG_V1)
        )
    )

    assert _sha256(V4_DEVELOPMENT_ATTEMPT_1_PATH.read_bytes()) == (
        V4_ATTEMPT_1_REPORT_RAW_SHA256
    )
    assert _sha256(V4_DEVELOPMENT_ATTEMPT_2_PATH.read_bytes()) == (
        V4_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert _sha256(V4_STATE_PATH.read_bytes()) == V4_FINAL_STATE_RAW_SHA256
    assert _sha256(V4_SBOM_PATH.read_bytes()) == V4_SBOM_SHA256
    assert canonical_sha256(attempt_1) == V4_ATTEMPT_1_REPORT_CANONICAL_SHA256
    assert canonical_sha256(report) == V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
    assert canonical_sha256(state) == V4_FINAL_STATE_CANONICAL_SHA256

    assert attempt_1["status"] == "FAIL"
    assert attempt_1["candidate_signature"] == V4_ATTEMPT_1_CANDIDATE_SIGNATURE
    assert [gate["name"] for gate in attempt_1["gates"] if not gate["passed"]] == (
        V4_ATTEMPT_1_FAILED_GATES
    )
    state_attempt_1, state_attempt_2 = state["development_attempts"]
    for frozen_attempt, state_attempt, source_report, source_path, raw_sha256, canonical_sha256_value in (
        (
            freeze["development_attempts"][0],
            state_attempt_1,
            attempt_1,
            V4_DEVELOPMENT_ATTEMPT_1_PATH,
            V4_ATTEMPT_1_REPORT_RAW_SHA256,
            V4_ATTEMPT_1_REPORT_CANONICAL_SHA256,
        ),
        (
            freeze["development_attempts"][1],
            state_attempt_2,
            report,
            V4_DEVELOPMENT_ATTEMPT_2_PATH,
            V4_DEVELOPMENT_REPORT_RAW_SHA256,
            V4_DEVELOPMENT_REPORT_CANONICAL_SHA256,
        ),
    ):
        assert frozen_attempt["candidate_signature"] == source_report[
            "candidate_signature"
        ]
        assert state_attempt["candidate_signature"] == source_report[
            "candidate_signature"
        ]
        assert frozen_attempt["report_path"] == state_attempt["report_path"]
        assert frozen_attempt["report_path"] == (
            f"evidence/{source_path.name}"
        )
        assert frozen_attempt["report_sha256"] == raw_sha256
        assert state_attempt["report_raw_sha256"] == raw_sha256
        assert frozen_attempt["report_canonical_json_sha256"] == (
            canonical_sha256_value
        )
        assert state_attempt["report_canonical_json_sha256"] == (
            canonical_sha256_value
        )
        assert state_attempt["reservation_id"] == source_report[
            "evaluation_reservation"
        ]
        assert state_attempt["baseline_sha256"] == V4_BASELINE_SHA256
        assert source_report["baseline_sha256"] == V4_BASELINE_SHA256

    assert report["status"] == "PASS"
    assert report["split"] == "development"
    assert report["development_attempt_number"] == 2
    assert report["candidate_signature"] == V4_CANDIDATE_SIGNATURE
    assert report["contract_version"] == "knowledge.retrieval-eval-report.v1"
    assert report["state_contract_version"] == "knowledge.retrieval-eval-state.v2"
    assert report["evaluation_kind"] == "candidate"
    assert report["dataset_id"] == "retrieval-eval-v4"
    assert report["dataset_version"] == "4"
    assert report["dataset_sha256"] == V4_DATASET_SHA256
    assert report["evaluation_definition_sha256"] == (
        V4_EVALUATION_DEFINITION_SHA256
    )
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

    metrics = report["metrics"]
    assert metrics["case_count"] == 120
    assert metrics["answerable_count"] == 96
    assert metrics["answerable_not_insufficient_count"] == 96
    assert metrics["no_answer_count"] == 24
    assert metrics["no_answer_strict_abstention_count"] == 24
    assert metrics["dataset_selector_resolution_rate"] == 1.0
    assert metrics["returned_selector_resolution_rate"] == 1.0
    assert metrics["fallback_count"] == 0
    assert metrics["runtime_network_dispatch_count"] == 0
    assert metrics["external_call_count"] == 0
    assert metrics["external_cost_usd"] == 0.0
    assert metrics["telemetry_asserted_count"] == 120
    assert metrics["index_build_seconds"] <= 60
    assert metrics["latency_p95_ms"] <= 500
    assert metrics["global"] == {
        "case_count": 96,
        "citation_accuracy": 0.927083,
        "mrr_at_5": 0.963542,
        "recall_at_3": 0.984375,
    }
    assert {
        group: values["case_count"] for group, values in metrics["groups"].items()
    } == {
        "exact_term": 24,
        "code_symbol": 24,
        "semantic_paraphrase": 24,
        "cross_chapter": 24,
    }

    assert state["development_status"] == "PASS"
    assert state["active_development_attempt"] == 2
    assert state["candidate_signature"] == V4_CANDIDATE_SIGNATURE
    assert state["development_report_sha256"] == (
        V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )
    assert len(state["development_attempts"]) == 2
    assert state_attempt_1["status"] == "FAIL"
    assert state_attempt_2["status"] == "PASS"
    assert state_attempt_2["report_raw_sha256"] == (
        V4_DEVELOPMENT_REPORT_RAW_SHA256
    )
    assert state_attempt_2["report_canonical_json_sha256"] == (
        V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
    )


def test_v4_pre_holdout_gate_receipt_binds_the_frozen_development_pass():
    receipt = _read_json(V4_PRE_HOLDOUT_GATES_PATH)
    freeze = _read_json(V4_FREEZE_PATH)

    assert _sha256(V4_PRE_HOLDOUT_GATES_PATH.read_bytes()) == (
        V4_PRE_HOLDOUT_GATES_RAW_SHA256
    )
    assert canonical_sha256(receipt) == V4_PRE_HOLDOUT_GATES_CANONICAL_SHA256
    assert receipt["contract_version"] == (
        "knowledge.retrieval-eval-pre-holdout-gate-receipt.v1"
    )
    assert receipt["overall_status"] == "PASS"
    assert len(receipt["gates"]) == 9
    assert all(gate["result"] == "PASS" for gate in receipt["gates"])

    assert receipt["candidate"] == {
        "commit": "a4227e9daa7aacee0bd25b8e54de97f26ea14c01",
        "signature": V4_CANDIDATE_SIGNATURE,
        "implementation_diff_from_commit": 0,
        "implementation_change_after_candidate_freeze_allowed": False,
    }
    assert receipt["evaluation"] == {
        "dataset_id": "retrieval-eval-v4",
        "dataset_version": "4",
        "dataset_sha256": V4_DATASET_SHA256,
        "baseline_path": "retrieval-eval-v4-keyword-baseline.json",
        "baseline_sha256": V4_BASELINE_SHA256,
        "evaluation_definition_sha256": V4_EVALUATION_DEFINITION_SHA256,
    }
    assert receipt["development_freeze"] == {
        "freeze_commit": "69fa4b66683f0735dc772bc59ac368bf465d270f",
        "freeze_path": "retrieval-eval-v4.freeze.json",
        "freeze_raw_sha256": "89aea99d3299652f28d97120887b048ad8bbbf987f5d12f46b29b6f6d1af0ab5",
        "freeze_canonical_json_sha256": "ae4820f78f79a8f93381b192df73e717985133a4bfcf117def14d0b7f3c8f99d",
        "state_path": "retrieval-eval-v4.state.json",
        "state_raw_sha256": V4_DEVELOPMENT_STATE_RAW_SHA256,
        "state_canonical_json_sha256": V4_DEVELOPMENT_STATE_CANONICAL_SHA256,
        "development_attempt": 2,
        "development_report_path": (
            "evidence/retrieval-eval-v4-development-attempt-02.json"
        ),
        "development_report_raw_sha256": V4_DEVELOPMENT_REPORT_RAW_SHA256,
        "development_report_canonical_json_sha256": (
            V4_DEVELOPMENT_REPORT_CANONICAL_SHA256
        ),
        "development_status": "PASS",
        "development_case_count": 120,
        "development_answerable_not_false_insufficient": "96/96",
        "development_no_answer_strict_abstention": "24/24",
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


def test_v4_unique_holdout_failure_is_consumed_and_hash_bound():
    freeze = _read_json(V4_FREEZE_PATH)
    report = _read_json(V4_HOLDOUT_REPORT_PATH)
    state = _read_json(V4_STATE_PATH)
    result = freeze["holdout_result"]
    failed_gate_names = [
        gate["name"] for gate in report["gates"] if not gate["passed"]
    ]

    assert freeze["development_result"]["holdout_status"] == "FAIL"
    assert result == {
        "status": "FAIL",
        "consumed": True,
        "candidate_signature_at_execution": V4_CANDIDATE_SIGNATURE,
        "evaluation_definition_sha256": V4_EVALUATION_DEFINITION_SHA256,
        "development_attempt_number": 2,
        "reservation_id": V4_HOLDOUT_RESERVATION_ID,
        "report_path": "evidence/retrieval-eval-v4-holdout-once.json",
        "report_sha256": V4_HOLDOUT_REPORT_RAW_SHA256,
        "report_canonical_json_sha256": V4_HOLDOUT_REPORT_CANONICAL_SHA256,
        "state_path": "retrieval-eval-v4.state.json",
        "state_sha256": V4_FINAL_STATE_RAW_SHA256,
        "failed_gates": ["five_chunk_index_build"],
        "no_answer_strict_abstention": "6/6",
        "answerable_not_false_insufficient": "24/24",
        "runtime_network_dispatch_count": 0,
        "external_call_count": 0,
        "external_cost_usd": 0.0,
        "index_build_seconds": 66.036,
        "cpu_latency_p95_ms": 101.24,
    }
    assert freeze["version_disposition"] == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": V4_HOLDOUT_RESERVATION_ID,
            "report_path": "evidence/retrieval-eval-v4-holdout-once.json",
        },
    }

    assert _sha256(V4_HOLDOUT_REPORT_PATH.read_bytes()) == (
        V4_HOLDOUT_REPORT_RAW_SHA256
    )
    assert canonical_sha256(report) == V4_HOLDOUT_REPORT_CANONICAL_SHA256
    assert report["status"] == "FAIL"
    assert report["split"] == "holdout"
    assert report["candidate_signature"] == V4_CANDIDATE_SIGNATURE
    assert report["evaluation_definition_sha256"] == (
        V4_EVALUATION_DEFINITION_SHA256
    )
    assert report["evaluation_reservation"] == V4_HOLDOUT_RESERVATION_ID
    assert failed_gate_names == ["five_chunk_index_build"]

    metrics = report["metrics"]
    assert metrics["case_count"] == 30
    assert metrics["answerable_count"] == 24
    assert metrics["answerable_not_insufficient_count"] == 24
    assert metrics["no_answer_count"] == 6
    assert metrics["no_answer_strict_abstention_count"] == 6
    assert metrics["dataset_selector_resolution_rate"] == 1.0
    assert metrics["returned_selector_resolution_rate"] == 1.0
    assert metrics["fallback_count"] == 0
    assert metrics["runtime_network_dispatch_count"] == 0
    assert metrics["external_call_count"] == 0
    assert metrics["external_cost_usd"] == 0.0
    assert metrics["telemetry_asserted_count"] == 30
    assert metrics["index_build_seconds"] == 66.036
    assert metrics["latency_p95_ms"] == 101.24

    assert _sha256(V4_STATE_PATH.read_bytes()) == V4_FINAL_STATE_RAW_SHA256
    assert canonical_sha256(state) == V4_FINAL_STATE_CANONICAL_SHA256
    assert state["holdout_status"] == "FAIL"
    assert state["holdout_reservation"] == V4_HOLDOUT_RESERVATION_ID
    assert state["holdout"] == {
        "baseline_sha256": V4_BASELINE_SHA256,
        "baseline_split_canonical_sha256": (
            "8d5ea68c12158f2a35f5d044a9be3dc77db9df8a6b615521bbd994651f86e1f1"
        ),
        "candidate_signature": V4_CANDIDATE_SIGNATURE,
        "development_attempt_number": 2,
        "index_build_seconds": 66.036,
        "prior_state_sha256": V4_DEVELOPMENT_STATE_CANONICAL_SHA256,
        "report_canonical_json_sha256": V4_HOLDOUT_REPORT_CANONICAL_SHA256,
        "report_path": "evidence/retrieval-eval-v4-holdout-once.json",
        "report_raw_sha256": V4_HOLDOUT_REPORT_RAW_SHA256,
        "report_sha256": V4_HOLDOUT_REPORT_CANONICAL_SHA256,
        "reservation_id": V4_HOLDOUT_RESERVATION_ID,
        "status": "FAIL",
    }


def test_v4_keyword_baseline_is_frozen_without_external_dispatch():
    baseline = _read_json(V4_BASELINE_PATH)
    development = baseline["splits"]["development"]["metrics"]
    holdout = baseline["splits"]["holdout"]["metrics"]

    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_sha256"] == V4_DATASET_SHA256
    assert development["case_count"] == 120
    assert development["answerable_count"] == 96
    assert development["no_answer_count"] == 24
    assert development["dataset_selector_resolution_rate"] == 1.0
    assert holdout["case_count"] == 30
    assert holdout["answerable_count"] == 24
    assert holdout["no_answer_count"] == 6
    assert holdout["dataset_selector_resolution_rate"] == 1.0
    for metrics in (development, holdout):
        assert metrics["runtime_network_dispatch_count"] == 0
        assert metrics["external_call_count"] == 0
        assert metrics["external_cost_usd"] == 0.0
        assert metrics["fallback_count"] == 0


def test_v4_generator_check_is_read_only_and_passes():
    before = {
        path: path.read_bytes()
        for path in (V4_DATASET_PATH, V4_FREEZE_PATH, V4_BASELINE_PATH)
    }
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
        "baseline_sha256": V4_BASELINE_SHA256,
        "current_freeze_sha256": _sha256(V4_FREEZE_PATH.read_bytes()),
        "dataset_sha256": V4_DATASET_SHA256,
        "initial_data_freeze_sha256": V4_INITIAL_DATA_FREEZE_SHA256,
        "status": "PASS",
    }
    assert {
        path: path.read_bytes()
        for path in (V4_DATASET_PATH, V4_FREEZE_PATH, V4_BASELINE_PATH)
    } == before


@pytest.mark.parametrize(
    "path",
    (V4_DATASET_PATH, V4_FREEZE_PATH, V4_BASELINE_PATH),
)
def test_v4_frozen_json_has_one_lf_and_no_bom(path: Path):
    raw = path.read_bytes()

    assert raw.startswith(b"{")
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.endswith(b"\n")
    assert not raw.endswith(b"\n\n")
    assert b"\r" not in raw
