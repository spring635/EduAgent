from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from dataclasses import fields
from pathlib import Path

from app.services.knowledge_term_policy import point_supported_by_blob
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.retrieval_evaluation_service import EvaluationQuery
from app.services.retrieval_evaluation_service import EvaluationOrderError
from app.services.retrieval_evaluation_service import FROZEN_GATE_POLICY
from app.services.retrieval_evaluation_service import SearchObservation
from app.services.retrieval_evaluation_service import evaluate_split
from app.services.retrieval_evaluation_service import load_evaluation_dataset
from app.services.retrieval_evaluation_service import (
    load_keyword_baseline_bundle,
)
from app.services.retrieval_evaluation_service import record_evaluation_state
from app.services.retrieval_evaluation_service import reserve_development
from app.services.retrieval_evaluation_service import reserve_holdout
from app.services.retrieval_evaluation_service import write_json
from app.services.retrieval_evaluation_service import EvaluationDataError

import pytest


DATA_DIR = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "data"
    / "retrieval_eval"
)
V1_DATASET_PATH = DATA_DIR / "retrieval-eval-v1.json"
V1_FREEZE_PATH = DATA_DIR / "retrieval-eval-v1.freeze.json"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V2_FREEZE_PATH = DATA_DIR / "retrieval-eval-v2.freeze.json"
V2_BASELINE_PATH = DATA_DIR / "retrieval-eval-v2-keyword-baseline.json"
V2_STATE_PATH = DATA_DIR / "retrieval-eval-v2.state.json"
V2_ATTEMPT_01_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v2-development-attempt-01.json"
)
V2_ATTEMPT_02_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v2-development-attempt-02.json"
)
V2_HOLDOUT_PATH = (
    DATA_DIR
    / "evidence"
    / "retrieval-eval-v2-holdout-once.json"
)
OPAQUE_ID_NAMESPACE = "retrieval-eval-v2-opaque-case-id-v1"
OPAQUE_ORDER_NAMESPACE = "retrieval-eval-v2-case-order-v1"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _without_punctuation_symbols_separators(value: str) -> str:
    return "".join(
        character
        for character in value
        if not (
            character.isspace()
            or unicodedata.category(character)[0] in {"P", "S", "Z"}
        )
    )


def _normalize_query(query: str) -> str:
    return _without_punctuation_symbols_separators(
        unicodedata.normalize("NFKC", query).lower()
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
        return _without_punctuation_symbols_separators(value)

    return normalize


def _trigrams(value: str) -> set[str]:
    if len(value) <= 3:
        return {value}
    return {value[index : index + 3] for index in range(len(value) - 2)}


def _jaccard(left: str, right: str) -> float:
    left_grams = _trigrams(_normalize_query(left))
    right_grams = _trigrams(_normalize_query(right))
    return len(left_grams & right_grams) / len(left_grams | right_grams)


def _logical_case_key(case: dict) -> str:
    return case["lineage"]["evaluator_case_key"]


def _opaque_case_id(logical_key: str) -> str:
    digest = _sha256(f"{OPAQUE_ID_NAMESPACE}\0{logical_key}")
    return f"v2-case-{digest[:16]}"


def _opaque_order_key(logical_key: str) -> str:
    return _sha256(f"{OPAQUE_ORDER_NAMESPACE}\0{logical_key}")


def test_v2_dataset_freeze_and_keyword_baseline_are_self_consistent():
    freeze = _read_json(V2_FREEZE_PATH)
    raw = _read_json(V2_DATASET_PATH)
    dataset = load_evaluation_dataset(
        V2_DATASET_PATH,
        freeze_path=V2_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V2_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V2_FREEZE_PATH,
    )

    assert dataset.dataset_id == "retrieval-eval-v2"
    assert dataset.dataset_version == "2"
    assert len(dataset.cases) == 90
    assert dataset.dataset_selector_resolution_rate == 1.0
    assert freeze["dataset_sha256"] == _sha256(V2_DATASET_PATH.read_bytes())
    assert freeze["dataset_bytes"] == len(V2_DATASET_PATH.read_bytes())
    assert freeze["gates"] == FROZEN_GATE_POLICY
    assert freeze["scope"]["data_scope"] == "test"
    assert freeze["scope"]["synthetic"] is True
    assert freeze["scope"]["formal_knowledge_quality_evidence"] is False
    assert freeze["scope"]["competition_scale_claim_allowed"] is False
    assert freeze["scope"]["cryptographic_seal_claim_allowed"] is False
    assert (
        freeze["scope"]["independent_third_party_blind_test_claim_allowed"]
        is False
    )
    assert freeze["partition_policy"]["groups_by_split"] == {
        "development": {
            "exact_term": 12,
            "code_symbol": 12,
            "semantic_paraphrase": 12,
            "cross_chapter": 12,
            "no_answer": 12,
        },
        "holdout": {
            "exact_term": 6,
            "code_symbol": 6,
            "semantic_paraphrase": 6,
            "cross_chapter": 6,
            "no_answer": 6,
        },
    }
    assert freeze["candidate_parameters"]["config_canonical_sha256"] == (
        "b5efbdebabb3648d5b2ead77a8931e365a053b7ddfe87a29643dd5b0d55b8169"
    )
    assert freeze["candidate_parameters"]["confidence_decision"] == {
        "metric": "max_vector_cosine",
        "comparison_value": "raw_unrounded_float",
        "reject_when": "value < 0.475",
        "accept_at_boundary": "value == 0.475",
        "reporting_rounding_must_not_affect_decision": True,
    }
    assert (
        freeze["candidate_parameters"]["low_confidence_calibration"][
            "candidate_minimum"
        ]
        == 0.475
    )
    assert {field.name for field in fields(EvaluationQuery)} == {
        "case_id",
        "query",
        "query_tags",
    }
    assert raw["field_semantics"]["candidate_input"].startswith(
        "The candidate receives only case_id, query and query_tags."
    )

    assert freeze["keyword_baseline"]["status"] == "FROZEN"
    assert freeze["keyword_baseline"]["sha256"] == _sha256(
        V2_BASELINE_PATH.read_bytes()
    )
    assert baseline["strategy"] == "knowledge.keyword-baseline.v1"
    assert baseline["dataset_sha256"] == dataset.sha256
    assert baseline["splits"]["development"]["metrics"]["case_count"] == 60
    assert baseline["splits"]["holdout"]["metrics"]["case_count"] == 30
    assert baseline["splits"]["development"]["metrics"][
        "runtime_network_dispatch_count"
    ] == 0
    assert baseline["splits"]["holdout"]["metrics"][
        "runtime_network_dispatch_count"
    ] == 0


def test_v2_development_attempt_one_failure_is_append_only_and_hash_bound():
    freeze = _read_json(V2_FREEZE_PATH)
    state = _read_json(V2_STATE_PATH)
    report = _read_json(V2_ATTEMPT_01_PATH)
    attempt = freeze["development_attempts"][0]

    assert attempt["attempt_number"] == 1
    assert attempt["status"] == "FAIL"
    assert attempt["candidate_signature"] == report["candidate_signature"]
    assert report["status"] == "FAIL"
    assert [
        gate["name"] for gate in report["gates"] if not gate["passed"]
    ] == attempt["failed_gates"]
    assert attempt["failed_gates"] == [
        "code_symbol_mrr_at_5_non_regression",
        "code_symbol_recall_at_3_non_regression",
        "code_symbol_citation_accuracy_non_regression",
    ]
    assert _sha256(V2_ATTEMPT_01_PATH.read_bytes()) == (
        attempt["report_sha256"]
    )
    canonical_report = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert _sha256(canonical_report) == (
        attempt["report_canonical_json_sha256"]
    )
    assert state["development_attempts"][0]["status"] == "FAIL"
    assert attempt["recording_recovery"]["evaluation_rerun"] is False


def test_v2_development_attempt_two_pass_freezes_candidate_and_evidence():
    freeze = _read_json(V2_FREEZE_PATH)
    state = _read_json(V2_STATE_PATH)
    report = _read_json(V2_ATTEMPT_02_PATH)
    attempt = freeze["development_attempts"][1]
    result = freeze["development_result"]

    assert [item["status"] for item in freeze["development_attempts"]] == [
        "FAIL",
        "PASS",
    ]
    assert attempt["attempt_number"] == 2
    assert attempt["candidate_signature"] == report["candidate_signature"]
    assert attempt["failed_gates"] == []
    assert result["status"] == "PASS"
    assert result["holdout_status"] == "FAIL"
    assert result["development_attempt_number"] == 2
    assert result["candidate_signature_at_execution"] == (
        attempt["candidate_signature"]
    )
    assert result["evaluation_definition_sha256"] == (
        "7aab5a0a94c18eadb76d61b8da2d85dc6f381db4ce8f409292d19f0a510c9463"
    )
    assert report["status"] == "PASS"
    assert all(gate["passed"] for gate in report["gates"])
    assert report["metrics"]["groups"]["code_symbol"] == {
        "case_count": 12,
        "mrr_at_5": 1.0,
        "recall_at_3": 1.0,
        "citation_accuracy": 1.0,
    }
    assert report["metrics"]["no_answer_strict_abstention_count"] == 12
    assert report["metrics"]["answerable_not_insufficient_count"] == 48
    assert _sha256(V2_ATTEMPT_02_PATH.read_bytes()) == (
        result["report_sha256"]
    )
    canonical_report = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert _sha256(canonical_report) == (
        result["report_canonical_json_sha256"]
    )
    assert result["state_sha256"] == (
        "148f62a39cb1de0f8a06277879326af76f0af88ddd75a9cfc18305aa48ee93ae"
    )
    assert state["development_status"] == "PASS"
    assert state["active_development_attempt"] == 2
    assert [item["status"] for item in state["development_attempts"]] == [
        "FAIL",
        "PASS",
    ]
    candidate = result["candidate_freeze"]
    assert candidate["query_serialization_version"] == (
        "eduagent-bge-query-v2"
    )
    assert candidate["query_code_token_emphasis"] == (
        "repeat-inline-code-literals-twice-v1"
    )
    assert _sha256(
        (DATA_DIR / candidate["dependency_sbom_path"]).read_bytes()
    ) == candidate["dependency_sbom_sha256"]
    assert len(candidate["active_index_signature_sha256"]) == 64


def test_v2_holdout_failure_is_consumed_once_and_hash_bound():
    freeze = _read_json(V2_FREEZE_PATH)
    state = _read_json(V2_STATE_PATH)
    report = _read_json(V2_HOLDOUT_PATH)
    result = freeze["holdout_result"]
    disposition = freeze["version_disposition"]

    assert result["status"] == "FAIL"
    assert result["consumed"] is True
    assert result["candidate_signature_at_execution"] == (
        freeze["development_result"]["candidate_signature_at_execution"]
    )
    assert result["development_attempt_number"] == 2
    assert result["failed_gates"] == ["no_answer_strict_abstention"]
    assert result["no_answer_strict_abstention"] == "5/6"
    assert result["answerable_not_false_insufficient"] == "24/24"
    assert result["runtime_network_dispatch_count"] == 0
    assert result["external_call_count"] == 0
    assert result["external_cost_usd"] == 0.0
    assert _sha256(V2_HOLDOUT_PATH.read_bytes()) == result["report_sha256"]
    canonical_report = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert _sha256(canonical_report) == (
        result["report_canonical_json_sha256"]
    )
    assert _sha256(V2_STATE_PATH.read_bytes()) == result["state_sha256"]
    assert report["status"] == "FAIL"
    assert [gate["name"] for gate in report["gates"] if not gate["passed"]] == [
        "no_answer_strict_abstention"
    ]
    assert report["metrics"]["no_answer_strict_abstention_count"] == 5
    assert report["metrics"]["answerable_not_insufficient_count"] == 24
    assert state["holdout_status"] == "FAIL"
    assert state["holdout"]["status"] == "FAIL"
    assert state["holdout"]["reservation_id"] == result["reservation_id"]
    assert disposition == {
        "status": "HOLDOUT_FAIL",
        "holdout": {
            "status": "FAIL",
            "consumed": True,
            "reservation_id": result["reservation_id"],
            "report_path": result["report_path"],
        },
    }


def test_v2_lineage_excludes_the_unconsumed_v1_holdout():
    v1 = _read_json(V1_DATASET_PATH)
    v1_freeze = _read_json(V1_FREEZE_PATH)
    v2 = _read_json(V2_DATASET_PATH)
    v2_freeze = _read_json(V2_FREEZE_PATH)
    development = [
        case for case in v2["cases"] if case["split"] == "development"
    ]
    inherited = [
        case
        for case in development
        if case["lineage"].get("source_dataset_id") == "retrieval-eval-v1"
    ]
    newly_authored = [
        case
        for case in development
        if case["lineage"].get("source_dataset_id") is None
    ]

    assert len(development) == 60
    assert len(inherited) == 30
    assert len(newly_authored) == 30
    assert {case["lineage"]["source_split"] for case in inherited} == {
        "development"
    }
    assert {
        case["lineage"]["source_case_id"] for case in inherited
    } == {
        case["case_id"]
        for case in v1["cases"]
        if case["split"] == "development"
    }
    assert not (
        {
            case["lineage"]["source_case_id"]
            for case in inherited
        }
        & {
            case["case_id"]
            for case in v1["cases"]
            if case["split"] == "holdout"
        }
    )
    assert v2["version_history"]["v1_evaluation_version_status"] == (
        "CLOSED_PRE_HOLDOUT"
    )
    assert v2["version_history"]["v1_holdout_disposition"] == (
        "BLOCKED_BEFORE_RESERVATION_UNCONSUMED_PUBLIC"
    )
    assert v2["version_history"]["v1_holdout_execution_claim"] == (
        "NOT_EXECUTED_AS_V1_CANDIDATE_HOLDOUT"
    )
    assert (
        v2["version_history"]["source_freeze_sha256"]
        == _sha256(V1_FREEZE_PATH.read_bytes())
    )
    assert v1_freeze["version_disposition"]["holdout"] == {
        "consumed": False,
        "execution_started": False,
        "report_created": False,
        "reservation_created": False,
        "status": "NOT_RUN",
    }
    prior = v2_freeze["prior_version_history"]["retrieval_eval_v1"]
    assert prior["evaluation_version_status"] == "CLOSED_PRE_HOLDOUT"
    assert prior["inherited_unconsumed_holdout_case_count"] == 0
    assert prior["blocker_report_sha256"] == (
        v1_freeze["version_disposition"]["blocker_report_sha256"]
    )


def test_v2_case_ids_and_order_are_stable_opaque_and_label_blind():
    raw = _read_json(V2_DATASET_PATH)
    freeze = _read_json(V2_FREEZE_PATH)
    cases = raw["cases"]
    case_ids = [case["case_id"] for case in cases]
    logical_keys = [_logical_case_key(case) for case in cases]

    assert len(case_ids) == len(set(case_ids)) == 90
    assert all(
        re.fullmatch(r"v2-case-[0-9a-f]{16}", case_id)
        for case_id in case_ids
    )
    assert case_ids == [
        _opaque_case_id(logical_key) for logical_key in logical_keys
    ]
    assert logical_keys == sorted(logical_keys, key=_opaque_order_key)
    assert not any(
        label in case_id
        for case_id in case_ids
        for label in (
            "development",
            "holdout",
            "exact",
            "code",
            "semantic",
            "cross",
            "noanswer",
            "answerable",
        )
    )
    for offset in range(0, 90, 15):
        window = cases[offset : offset + 15]
        assert {case["split"] for case in window} == {
            "development",
            "holdout",
        }
        assert {case["group"] for case in window} == {
            "exact_term",
            "code_symbol",
            "semantic_paraphrase",
            "cross_chapter",
            "no_answer",
        }

    policy = raw["opaque_case_identity_policy"]
    assert policy["id_namespace"] == OPAQUE_ID_NAMESPACE
    assert policy["order_namespace"] == OPAQUE_ORDER_NAMESPACE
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
    assert freeze["partition_policy"]["case_identity_policy"][
        "label_dimensions_in_candidate_visible_id"
    ] == []


def test_v2_rewritten_cases_are_directly_supported_and_cross_chunks_are_needed():
    raw = _read_json(V2_DATASET_PATH)
    by_key = {
        _logical_case_key(case): case for case in raw["cases"]
    }
    exact = by_key["v2-development-new-exact-02"]
    development_code = by_key["v2-development-new-code-02"]
    holdout_code = by_key["v2-holdout-code-02"]
    cross_prompt = by_key["v2-holdout-cross-01"]
    cross_identity = by_key["v2-holdout-cross-05"]

    assert exact["query"] == (
        "Markdown 知识文件按标题切分时，建议记录哪些定位字段与摘要信息？"
    )
    assert exact["required_points"] == [
        "Markdown",
        "切分",
        "文件路径",
        "片段序号",
        "标题",
        "摘要",
    ]
    assert development_code["query"] == "`Top-K` 召回审计需记录哪些字段？"
    assert holdout_code["query"] == (
        "`Top-K` 记录分别包括哪些召回片段、知识标签与缺失点？"
    )
    assert cross_prompt["canonical_selector_ids"] == [
        "rag-boundary",
        "prompt-citation",
    ]
    assert {"学习目标", "章节知识点", "上下文", "具体来源"} <= set(
        cross_prompt["required_points"]
    )
    assert cross_identity["canonical_selector_ids"] == [
        "prompt-citation",
        "markdown-chunking",
    ]
    assert {"知识覆盖率", "缺失点", "chunk id", "文件路径"} <= set(
        cross_identity["required_points"]
    )

    knowledge_base = MarkdownKnowledgeBase()
    chunks = {
        selector_id: knowledge_base.resolve_selector(selector)
        for selector_id, selector in raw["canonical_selectors"].items()
    }
    assert all(chunk is not None for chunk in chunks.values())

    def supports(selector_id: str, point: str) -> bool:
        chunk = chunks[selector_id]
        assert chunk is not None
        return point_supported_by_blob(
            point,
            f"{chunk.content} {chunk.excerpt}",
        )

    assert supports("prompt-citation", "学习目标")
    assert not supports("rag-boundary", "学习目标")
    assert supports("rag-boundary", "上下文")
    assert not supports("prompt-citation", "上下文")
    assert supports("prompt-citation", "知识覆盖率")
    assert not supports("markdown-chunking", "知识覆盖率")
    assert supports("markdown-chunking", "chunk id")
    assert not supports("prompt-citation", "chunk id")


def test_v2_new_queries_pass_frozen_hash_template_and_near_duplicate_audit():
    v1 = _read_json(V1_DATASET_PATH)
    v2 = _read_json(V2_DATASET_PATH)
    audit = v2["version_query_audit"]
    historical = v1["cases"]
    newly_authored = [
        case
        for case in v2["cases"]
        if case["lineage"].get("source_dataset_id") is None
    ]
    assert len(historical) == 60
    assert len(newly_authored) == 60
    assert sum(case["split"] == "development" for case in newly_authored) == 30
    assert sum(case["split"] == "holdout" for case in newly_authored) == 30

    terms = audit["template"]["terms"]
    assert audit["template"]["term_dictionary_sha256"] == _sha256(
        json.dumps(
            terms,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    normalize_template = _template_normalizer(terms)
    historical_hashes = {
        _sha256(_normalize_query(case["query"])) for case in historical
    }
    historical_templates = {
        _sha256(normalize_template(case["query"])) for case in historical
    }
    new_hashes = [
        _sha256(_normalize_query(case["query"])) for case in newly_authored
    ]
    new_templates = [
        _sha256(normalize_template(case["query"]))
        for case in newly_authored
    ]
    assert len(set(new_hashes)) == 60
    assert len(set(new_templates)) == 60
    assert not historical_hashes.intersection(new_hashes)
    assert not historical_templates.intersection(new_templates)

    audit_by_case = {
        item["case_id"]: item for item in audit["cases"]
    }
    assert set(audit_by_case) == {
        case["case_id"] for case in newly_authored
    }
    for case, query_hash, template_hash in zip(
        newly_authored,
        new_hashes,
        new_templates,
        strict=True,
    ):
        evidence = audit_by_case[case["case_id"]]
        assert evidence["split"] == case["split"]
        assert evidence["normalized_query_sha256"] == query_hash
        assert evidence["template_sha256"] == template_hash

    historical_pairs = []
    internal_pairs = []
    for index, case in enumerate(newly_authored):
        historical_pairs.extend(
            (
                _jaccard(case["query"], old_case["query"]),
                case["case_id"],
                old_case["case_id"],
            )
            for old_case in historical
        )
        internal_pairs.extend(
            (
                _jaccard(case["query"], prior_case["query"]),
                case["case_id"],
                prior_case["case_id"],
            )
            for prior_case in newly_authored[:index]
        )
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    policy = audit["near_duplicate"]
    threshold = policy["reject_at_or_above"]
    assert historical_maximum[0] < threshold
    assert internal_maximum[0] < threshold
    assert round(historical_maximum[0], 6) == (
        policy["maximum_historical_similarity"]
    )
    assert round(internal_maximum[0], 6) == (
        policy["maximum_internal_similarity"]
    )
    assert set(historical_maximum[1:]) == set(
        policy["maximum_historical_pair"]
    )
    assert set(internal_maximum[1:]) == set(
        policy["maximum_internal_pair"]
    )
    assert policy["status"] == "PASS"


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (
            lambda raw: raw["cases"].pop(
                next(
                    index
                    for index, case in enumerate(raw["cases"])
                    if case["lineage"].get("source_dataset_id")
                    == "retrieval-eval-v1"
                )
            ),
            "evaluation_vn_development_lineage_incomplete",
        ),
        (
            lambda raw: raw["cases"][0].__setitem__(
                "case_id",
                "v2-case-0000000000000000",
            ),
            "evaluation_v2_case_id_not_opaque",
        ),
        (
            lambda raw: raw["version_query_audit"]["cases"][0].__setitem__(
                "normalized_query_sha256",
                "0" * 64,
            ),
            "evaluation_v2_query_audit_evidence_mismatch",
        ),
        (
            lambda raw: raw["version_query_audit"]["near_duplicate"].__setitem__(
                "reject_at_or_above",
                0.56,
            ),
            "evaluation_v2_near_duplicate_policy_invalid",
        ),
    ],
)
def test_v2_loader_rejects_lineage_identity_and_query_audit_tampering(
    tmp_path,
    mutate,
    error,
):
    raw = _read_json(V2_DATASET_PATH)
    freeze = _read_json(V2_FREEZE_PATH)
    mutate(raw)
    dataset_path = tmp_path / V2_DATASET_PATH.name
    dataset_bytes = (
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    dataset_path.write_bytes(dataset_bytes)
    (tmp_path / V1_DATASET_PATH.name).write_bytes(V1_DATASET_PATH.read_bytes())
    (tmp_path / V1_FREEZE_PATH.name).write_bytes(V1_FREEZE_PATH.read_bytes())
    freeze["dataset_bytes"] = len(dataset_bytes)
    freeze["dataset_sha256"] = _sha256(dataset_bytes)
    freeze_path = tmp_path / V2_FREEZE_PATH.name
    (tmp_path / V2_BASELINE_PATH.name).write_bytes(
        V2_BASELINE_PATH.read_bytes()
    )
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )

    with pytest.raises(EvaluationDataError, match=error):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=MarkdownKnowledgeBase(),
        )


def test_v2_record_is_authoritatively_recomputed_and_lf_deterministic(
    tmp_path,
):
    context = _prepare_v2_development(tmp_path)
    report = context["report"]
    report_path = context["report_path"]
    write_json(report_path, report)
    first_bytes = report_path.read_bytes()
    mirror_path = tmp_path / "mirror.json"
    write_json(mirror_path, report)

    assert b"\r" not in first_bytes
    assert first_bytes.endswith(b"\n")
    assert first_bytes == mirror_path.read_bytes()
    with pytest.raises(ValueError):
        write_json(tmp_path / "non-finite.json", {"value": float("nan")})

    state = record_evaluation_state(
        context["state_path"],
        dataset=context["dataset"],
        candidate_signature=context["signature"],
        report=report,
        reservation_id=context["reservation_id"],
        baseline_split=context["development_baseline"],
        baseline_sha256=context["baseline_sha256"],
        index_build_seconds=context["index_build_seconds"],
        report_path=report_path,
    )
    attempt = state["development_attempts"][-1]
    assert attempt["status"] == "PASS"
    assert attempt["report_raw_sha256"] == _sha256(first_bytes)
    assert attempt["report_path"] == "evidence/development-attempt-1.json"
    assert b"\r" not in context["state_path"].read_bytes()


def test_v2_development_reservation_binds_split_to_frozen_baseline(tmp_path):
    dataset = load_evaluation_dataset(
        V2_DATASET_PATH,
        freeze_path=V2_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V2_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V2_FREEZE_PATH,
    )
    supplied_split = copy.deepcopy(baseline["splits"]["development"])
    supplied_split["metrics"]["case_count"] = 999
    with pytest.raises(
        EvaluationOrderError,
        match="evaluation_baseline_supplied_split_mismatch",
    ):
        reserve_development(
            tmp_path / "retrieval-eval-v2.state.json",
            dataset=dataset,
            candidate_signature="sha256:" + "1" * 64,
            baseline_sha256=_sha256(V2_BASELINE_PATH.read_bytes()),
            baseline_split=supplied_split,
            index_build_seconds=1.0,
            freeze_path=V2_FREEZE_PATH,
        )


def test_v2_development_reservation_rejects_tampered_baseline_artifact(
    tmp_path,
):
    dataset = load_evaluation_dataset(
        V2_DATASET_PATH,
        freeze_path=V2_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V2_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V2_FREEZE_PATH,
    )
    freeze_path = tmp_path / V2_FREEZE_PATH.name
    freeze_path.write_bytes(V2_FREEZE_PATH.read_bytes())
    baseline_path = tmp_path / V2_BASELINE_PATH.name
    baseline_path.write_bytes(V2_BASELINE_PATH.read_bytes() + b"\n")

    with pytest.raises(
        EvaluationOrderError,
        match="evaluation_baseline_artifact_mismatch",
    ):
        reserve_development(
            tmp_path / "retrieval-eval-v2.state.json",
            dataset=dataset,
            candidate_signature="sha256:" + "1" * 64,
            baseline_sha256=_sha256(V2_BASELINE_PATH.read_bytes()),
            baseline_split=baseline["splits"]["development"],
            index_build_seconds=1.0,
            freeze_path=freeze_path,
        )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda report: report["cases"].pop(),
        lambda report: report["cases"].append(copy.deepcopy(report["cases"][0])),
        lambda report: report["cases"].__setitem__(
            slice(0, 2),
            [report["cases"][1], report["cases"][0]],
        ),
        lambda report: report["cases"][0].__setitem__("mrr_at_5", 0.0),
        lambda report: report["metrics"]["global"].__setitem__("mrr_at_5", 0.0),
        lambda report: report["gates"][0].__setitem__("passed", False),
        lambda report: report.__setitem__("status", "FAIL"),
        lambda report: report["cases"][0].__setitem__("latency_ms", True),
        lambda report: report["cases"][0].__setitem__(
            "external_cost_usd",
            float("nan"),
        ),
    ],
)
def test_v2_record_rejects_case_population_derived_gate_status_and_types(
    tmp_path,
    mutate,
):
    context = _prepare_v2_development(tmp_path)
    report = copy.deepcopy(context["report"])
    mutate(report)
    try:
        write_json(context["report_path"], report)
    except ValueError:
        context["report_path"].parent.mkdir(parents=True, exist_ok=True)
        context["report_path"].write_bytes(
            (
                json.dumps(
                    report,
                    ensure_ascii=False,
                    sort_keys=True,
                    allow_nan=True,
                )
                + "\n"
            ).encode("utf-8")
        )

    with pytest.raises(EvaluationOrderError):
        record_evaluation_state(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            report=report,
            reservation_id=context["reservation_id"],
            baseline_split=context["development_baseline"],
            baseline_sha256=context["baseline_sha256"],
            index_build_seconds=context["index_build_seconds"],
            report_path=context["report_path"],
        )
    assert _read_json(context["state_path"])["development_status"] == "RESERVED"


def test_v2_record_rejects_failing_observations_with_forged_pass_gates(tmp_path):
    context = _prepare_v2_development(tmp_path)
    report = copy.deepcopy(context["report"])
    answerable = next(
        case
        for case in report["cases"]
        if not case["expected_knowledge_insufficient"]
    )
    answerable["returned_chunk_ids"] = []
    answerable["knowledge_insufficient"] = True
    assert report["status"] == "PASS"
    assert all(gate["passed"] for gate in report["gates"])
    write_json(context["report_path"], report)

    with pytest.raises(
        EvaluationOrderError,
        match="evaluation_report_not_authoritatively_recomputed",
    ):
        record_evaluation_state(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            report=report,
            reservation_id=context["reservation_id"],
            baseline_split=context["development_baseline"],
            baseline_sha256=context["baseline_sha256"],
            index_build_seconds=context["index_build_seconds"],
            report_path=context["report_path"],
        )


def test_v2_holdout_preflight_binds_frozen_evidence_state_and_cas(tmp_path):
    context = _prepare_v2_development(tmp_path)
    write_json(context["report_path"], context["report"])
    state = record_evaluation_state(
        context["state_path"],
        dataset=context["dataset"],
        candidate_signature=context["signature"],
        report=context["report"],
        reservation_id=context["reservation_id"],
        baseline_split=context["development_baseline"],
        baseline_sha256=context["baseline_sha256"],
        index_build_seconds=context["index_build_seconds"],
        report_path=context["report_path"],
    )
    state_bytes = context["state_path"].read_bytes()
    state_sha256 = _sha256(state_bytes)
    freeze_path = tmp_path / V2_FREEZE_PATH.name
    freeze = _read_json(V2_FREEZE_PATH)
    (tmp_path / V2_BASELINE_PATH.name).write_bytes(
        V2_BASELINE_PATH.read_bytes()
    )
    attempt = state["development_attempts"][-1]
    freeze["development_result"] = {
        "status": "PASS",
        "holdout_status": "NOT_RUN",
        "candidate_signature_at_execution": context["signature"],
        "evaluation_definition_sha256": (
            context["dataset"].evaluation_definition_sha256
        ),
        "development_attempt_number": 1,
        "report_path": attempt["report_path"],
        "report_sha256": attempt["report_raw_sha256"],
        "report_canonical_json_sha256": (
            attempt["report_canonical_json_sha256"]
        ),
        "state_path": context["state_path"].name,
        "state_sha256": state_sha256,
    }
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )

    with pytest.raises(
        EvaluationOrderError,
        match="evaluation_state_cas_mismatch",
    ):
        reserve_holdout(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            baseline_sha256=context["baseline_sha256"],
            baseline_split=context["holdout_baseline"],
            index_build_seconds=context["index_build_seconds"],
            freeze_path=freeze_path,
            expected_state_sha256="0" * 64,
        )

    reserved = reserve_holdout(
        context["state_path"],
        dataset=context["dataset"],
        candidate_signature=context["signature"],
        baseline_sha256=context["baseline_sha256"],
        baseline_split=context["holdout_baseline"],
        index_build_seconds=context["index_build_seconds"],
        freeze_path=freeze_path,
        expected_state_sha256=state_sha256,
    )
    assert reserved["holdout_status"] == "RESERVED"
    with pytest.raises(
        EvaluationOrderError,
        match="holdout_already_consumed_requires_next_dataset_version",
    ):
        reserve_holdout(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            baseline_sha256=context["baseline_sha256"],
            baseline_split=context["holdout_baseline"],
            index_build_seconds=context["index_build_seconds"],
            freeze_path=freeze_path,
            expected_state_sha256=_sha256(context["state_path"].read_bytes()),
        )


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("report_sha256", "0" * 64, "holdout_frozen_artifact_hash_mismatch"),
        (
            "report_canonical_json_sha256",
            "0" * 64,
            "holdout_frozen_artifact_hash_mismatch",
        ),
        ("state_sha256", "0" * 64, "holdout_frozen_artifact_hash_mismatch"),
        ("report_path", "../escape.json", "development_report_path_unsafe"),
    ],
)
def test_v2_holdout_preflight_rejects_frozen_hash_and_path_tampering(
    tmp_path,
    field,
    value,
    error,
):
    context, freeze_path, state_sha256 = _prepare_v2_holdout_freeze(tmp_path)
    freeze = _read_json(freeze_path)
    freeze["development_result"][field] = value
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )

    with pytest.raises(EvaluationOrderError, match=error):
        reserve_holdout(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            baseline_sha256=context["baseline_sha256"],
            baseline_split=context["holdout_baseline"],
            index_build_seconds=context["index_build_seconds"],
            freeze_path=freeze_path,
            expected_state_sha256=state_sha256,
        )


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (
            lambda state: state["development_attempts"][-1].__setitem__(
                "baseline_sha256",
                "0" * 64,
            ),
            "holdout_state_binding_mismatch",
        ),
        (
            lambda state: (
                state["development_attempts"][-1].__setitem__(
                    "report_canonical_json_sha256",
                    "0" * 64,
                ),
                state["development_attempts"][-1].__setitem__(
                    "report_sha256",
                    "0" * 64,
                ),
                state.__setitem__("development_report_sha256", "0" * 64),
            ),
            "holdout_development_evidence_binding_mismatch",
        ),
        (
            lambda state: state.__setitem__(
                "evaluation_definition_sha256",
                "0" * 64,
            ),
            "dataset_or_evaluation_definition_changed_requires_retrieval_eval_v2",
        ),
    ],
)
def test_v2_holdout_preflight_rejects_internal_state_binding_tampering(
    tmp_path,
    mutate,
    error,
):
    context, freeze_path, _ = _prepare_v2_holdout_freeze(tmp_path)
    state = _read_json(context["state_path"])
    mutate(state)
    write_json(context["state_path"], state)
    state_sha256 = _sha256(context["state_path"].read_bytes())
    freeze = _read_json(freeze_path)
    freeze["development_result"]["state_sha256"] = state_sha256
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )

    with pytest.raises(EvaluationOrderError, match=error):
        reserve_holdout(
            context["state_path"],
            dataset=context["dataset"],
            candidate_signature=context["signature"],
            baseline_sha256=context["baseline_sha256"],
            baseline_split=context["holdout_baseline"],
            index_build_seconds=context["index_build_seconds"],
            freeze_path=freeze_path,
            expected_state_sha256=state_sha256,
        )


class _PerfectV2Searcher:
    def __init__(self, dataset):
        self._cases = {case.case_id: case for case in dataset.cases}

    def search(self, query):
        case = self._cases[query.case_id]
        return SearchObservation(
            chunk_ids=case.relevant_chunk_ids,
            knowledge_insufficient=case.expected_knowledge_insufficient,
            latency_ms=10.0,
            strategy="bm25-exact-cosine-rrf",
            telemetry_asserted=True,
        )


def _prepare_v2_development(tmp_path):
    dataset = load_evaluation_dataset(
        V2_DATASET_PATH,
        freeze_path=V2_FREEZE_PATH,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    baseline = load_keyword_baseline_bundle(
        V2_BASELINE_PATH,
        dataset=dataset,
        freeze_path=V2_FREEZE_PATH,
    )
    baseline_sha256 = _sha256(V2_BASELINE_PATH.read_bytes())
    signature = "sha256:" + "1" * 64
    index_build_seconds = 2.0
    state_path = tmp_path / "retrieval-eval-v2.state.json"
    development_baseline = baseline["splits"]["development"]
    reserved = reserve_development(
        state_path,
        dataset=dataset,
        candidate_signature=signature,
        baseline_sha256=baseline_sha256,
        baseline_split=development_baseline,
        index_build_seconds=index_build_seconds,
        freeze_path=V2_FREEZE_PATH,
    )
    report = evaluate_split(
        dataset,
        split="development",
        searcher=_PerfectV2Searcher(dataset),
        evaluation_kind="candidate",
        baseline_split=development_baseline,
        index_build_seconds=index_build_seconds,
    )
    report.update(
        {
            "candidate_signature": signature,
            "state_contract_version": reserved["contract_version"],
            "evaluation_definition_sha256": (
                dataset.evaluation_definition_sha256
            ),
            "development_attempt_number": 1,
            "evaluation_reservation": reserved["development_reservation"],
            "baseline_sha256": baseline_sha256,
        }
    )
    return {
        "dataset": dataset,
        "signature": signature,
        "index_build_seconds": index_build_seconds,
        "state_path": state_path,
        "report_path": tmp_path / "evidence" / "development-attempt-1.json",
        "report": report,
        "reservation_id": reserved["development_reservation"],
        "baseline_sha256": baseline_sha256,
        "development_baseline": development_baseline,
        "holdout_baseline": baseline["splits"]["holdout"],
    }


def _prepare_v2_holdout_freeze(tmp_path):
    context = _prepare_v2_development(tmp_path)
    write_json(context["report_path"], context["report"])
    state = record_evaluation_state(
        context["state_path"],
        dataset=context["dataset"],
        candidate_signature=context["signature"],
        report=context["report"],
        reservation_id=context["reservation_id"],
        baseline_split=context["development_baseline"],
        baseline_sha256=context["baseline_sha256"],
        index_build_seconds=context["index_build_seconds"],
        report_path=context["report_path"],
    )
    state_sha256 = _sha256(context["state_path"].read_bytes())
    attempt = state["development_attempts"][-1]
    freeze = _read_json(V2_FREEZE_PATH)
    freeze["development_result"] = {
        "status": "PASS",
        "holdout_status": "NOT_RUN",
        "candidate_signature_at_execution": context["signature"],
        "evaluation_definition_sha256": (
            context["dataset"].evaluation_definition_sha256
        ),
        "development_attempt_number": 1,
        "report_path": attempt["report_path"],
        "report_sha256": attempt["report_raw_sha256"],
        "report_canonical_json_sha256": (
            attempt["report_canonical_json_sha256"]
        ),
        "state_path": context["state_path"].name,
        "state_sha256": state_sha256,
    }
    freeze_path = tmp_path / V2_FREEZE_PATH.name
    (tmp_path / V2_BASELINE_PATH.name).write_bytes(
        V2_BASELINE_PATH.read_bytes()
    )
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    return context, freeze_path, state_sha256


@pytest.mark.parametrize("source_holdout_consumed", [False, True])
def test_v3_runtime_lineage_supports_closed_or_failed_predecessor(
    tmp_path,
    source_holdout_consumed,
):
    dataset_path, freeze_path, raw = _build_v3_fixture(
        tmp_path,
        source_holdout_consumed=source_holdout_consumed,
    )
    loaded = load_evaluation_dataset(
        dataset_path,
        freeze_path=freeze_path,
        knowledge_base=MarkdownKnowledgeBase(),
    )
    inherited = [
        case
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id")
        == "retrieval-eval-v2"
    ]
    new_development = [
        case
        for case in raw["cases"]
        if case["split"] == "development"
        and case["lineage"].get("source_dataset_id") is None
    ]

    assert loaded.dataset_id == "retrieval-eval-v3"
    assert len(loaded.cases) == 120
    assert len(inherited) == (90 if source_holdout_consumed else 60)
    assert len(new_development) == (0 if source_holdout_consumed else 30)
    assert raw["version_query_audit"]["historical_case_count"] == 150
    assert raw["version_query_audit"]["historical_dataset_ids"] == [
        "retrieval-eval-v1",
        "retrieval-eval-v2",
    ]
    assert all(
        re.fullmatch(r"v3-case-[0-9a-f]{16}", case["case_id"])
        for case in raw["cases"]
    )


def test_v3_runtime_lineage_rejects_inherited_truth_changes(tmp_path):
    dataset_path, freeze_path, raw = _build_v3_fixture(
        tmp_path,
        source_holdout_consumed=True,
    )
    inherited = next(
        case
        for case in raw["cases"]
        if case["lineage"].get("source_dataset_id")
        == "retrieval-eval-v2"
    )
    inherited["query"] += " 被篡改"
    _rewrite_dataset_and_freeze(dataset_path, freeze_path, raw)

    with pytest.raises(
        EvaluationDataError,
        match="evaluation_vn_inherited_truth_changed",
    ):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=MarkdownKnowledgeBase(),
        )


def test_v3_runtime_audit_uses_recursive_history_and_rejects_chain_tampering(
    tmp_path,
):
    dataset_path, freeze_path, raw = _build_v3_fixture(
        tmp_path,
        source_holdout_consumed=True,
    )
    raw["version_query_audit"]["historical_dataset_ids"] = [
        "retrieval-eval-v2"
    ]
    _rewrite_dataset_and_freeze(dataset_path, freeze_path, raw)

    with pytest.raises(
        EvaluationDataError,
        match="evaluation_vn_query_audit_chain_invalid",
    ):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=MarkdownKnowledgeBase(),
        )


def test_v3_rejects_passed_or_identity_mismatched_predecessor_freeze(
    tmp_path,
):
    dataset_path, freeze_path, raw = _build_v3_fixture(
        tmp_path,
        source_holdout_consumed=True,
    )
    source_freeze_path = tmp_path / V2_FREEZE_PATH.name
    source_freeze = _read_json(source_freeze_path)
    source_freeze["version_disposition"] = {
        "status": "HOLDOUT_PASS",
        "holdout": {"status": "PASS", "consumed": True},
    }
    source_freeze_path.write_bytes(
        (
            json.dumps(source_freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    raw["version_history"]["source_freeze_sha256"] = _sha256(
        source_freeze_path.read_bytes()
    )
    _rewrite_dataset_and_freeze(dataset_path, freeze_path, raw)
    with pytest.raises(
        EvaluationDataError,
        match="evaluation_vn_source_disposition_invalid",
    ):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=MarkdownKnowledgeBase(),
        )

    source_freeze["version_disposition"] = {
        "status": "HOLDOUT_FAIL",
        "holdout": {"status": "FAIL", "consumed": True},
    }
    source_freeze["dataset_sha256"] = "0" * 64
    source_freeze_path.write_bytes(
        (
            json.dumps(source_freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    raw["version_history"]["source_freeze_sha256"] = _sha256(
        source_freeze_path.read_bytes()
    )
    _rewrite_dataset_and_freeze(dataset_path, freeze_path, raw)
    with pytest.raises(
        EvaluationDataError,
        match="evaluation_vn_lineage_source_freeze_identity_invalid",
    ):
        load_evaluation_dataset(
            dataset_path,
            freeze_path=freeze_path,
            knowledge_base=MarkdownKnowledgeBase(),
        )


def _build_v3_fixture(tmp_path, *, source_holdout_consumed):
    v1_raw = _read_json(V1_DATASET_PATH)
    v2_raw = _read_json(V2_DATASET_PATH)
    (tmp_path / V1_DATASET_PATH.name).write_bytes(V1_DATASET_PATH.read_bytes())
    (tmp_path / V1_FREEZE_PATH.name).write_bytes(V1_FREEZE_PATH.read_bytes())
    v2_path = tmp_path / V2_DATASET_PATH.name
    v2_path.write_bytes(V2_DATASET_PATH.read_bytes())
    v2_freeze = _read_json(V2_FREEZE_PATH)
    v2_freeze["version_disposition"] = {
        "status": (
            "HOLDOUT_FAIL"
            if source_holdout_consumed
            else "CLOSED_PRE_HOLDOUT"
        ),
        "holdout": {
            "status": "FAIL" if source_holdout_consumed else "NOT_RUN",
            "consumed": source_holdout_consumed,
        },
    }
    v2_freeze_path = tmp_path / V2_FREEZE_PATH.name
    v2_freeze_path.write_bytes(
        (
            json.dumps(v2_freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    source_sha256 = _sha256(v2_path.read_bytes())
    source_freeze_sha256 = _sha256(v2_freeze_path.read_bytes())

    source_cases = [
        case
        for case in v2_raw["cases"]
        if case["split"] == "development" or source_holdout_consumed
    ]
    cases = [
        _v3_inherited_case(
            case,
            source_sha256=source_sha256,
        )
        for case in source_cases
    ]
    if not source_holdout_consumed:
        cases.extend(
            _v3_new_case(case, split="development", sequence=index)
            for index, case in enumerate(
                (
                    case
                    for case in v2_raw["cases"]
                    if case["split"] == "holdout"
                ),
                start=1,
            )
        )
    cases.extend(
        _v3_new_case(case, split="holdout", sequence=100 + index)
        for index, case in enumerate(
            (
                case
                for case in v2_raw["cases"]
                if case["split"] == "holdout"
            ),
            start=1,
        )
    )
    _assign_v3_opaque_ids_and_order(cases)
    historical = [*v1_raw["cases"], *v2_raw["cases"]]
    new_cases = [
        case
        for case in cases
        if case["lineage"].get("source_dataset_id") is None
    ]

    raw = copy.deepcopy(v2_raw)
    raw.update(
        {
            "dataset_id": "retrieval-eval-v3",
            "dataset_version": "3",
            "description": "Synthetic runtime-only v3 governance fixture.",
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v2",
                "source_dataset_sha256": source_sha256,
                "source_freeze_sha256": source_freeze_sha256,
                "source_case_count": 90,
                "source_development_case_count": 60,
                "source_holdout_case_count": 30,
                "source_evaluation_version_status": (
                    "HOLDOUT_FAIL"
                    if source_holdout_consumed
                    else "CLOSED_PRE_HOLDOUT"
                ),
                "source_holdout_disposition": (
                    "FAIL" if source_holdout_consumed else "NOT_RUN"
                ),
                "source_holdout_consumed": source_holdout_consumed,
                "inherited_source_development_case_count": 60,
                "inherited_source_holdout_case_count": (
                    30 if source_holdout_consumed else 0
                ),
                "new_development_case_count": (
                    0 if source_holdout_consumed else 30
                ),
                "new_holdout_case_count": 30,
            },
            "version_query_audit": _build_v3_query_audit(
                new_cases,
                historical,
                v1_sha256=_sha256(V1_DATASET_PATH.read_bytes()),
                v2_sha256=source_sha256,
            ),
            "opaque_case_identity_policy": {
                **v2_raw["opaque_case_identity_policy"],
                "id_format": (
                    "v3-case-<first 16 lowercase hex chars of SHA-256>"
                ),
                "id_namespace": "retrieval-eval-v3-opaque-case-id-v1",
                "order_namespace": "retrieval-eval-v3-case-order-v1",
            },
        }
    )
    dataset_path = tmp_path / "retrieval-eval-v3.json"
    dataset_bytes = (
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    dataset_path.write_bytes(dataset_bytes)
    freeze = copy.deepcopy(v2_freeze)
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v3",
            "dataset_version": "3",
            "dataset_path": dataset_path.name,
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": _sha256(dataset_bytes),
            "scope": {
                **freeze["scope"],
                "query_case_count": 120,
                "cumulative_public_development_case_count": 90,
                "newly_authored_development_case_count": (
                    0 if source_holdout_consumed else 30
                ),
                "new_programmatic_holdout_case_count": 30,
            },
            "partition_policy": {
                **freeze["partition_policy"],
                "development_case_count": 90,
                "holdout_case_count": 30,
                "groups_by_split": {
                    "development": {group: 18 for group in GROUPS_FOR_TEST},
                    "holdout": {group: 6 for group in GROUPS_FOR_TEST},
                },
            },
            "development_attempts": [],
            "development_result": {
                "status": "NOT_RUN",
                "holdout_status": "NOT_RUN",
                "candidate_signature_at_execution": None,
                "report_path": None,
            },
            "keyword_baseline": {
                "strategy": "knowledge.keyword-baseline.v1",
                "path": "retrieval-eval-v3-keyword-baseline.json",
                "sha256": "0" * 64,
                "status": "FROZEN",
            },
        }
    )
    freeze_path = tmp_path / "retrieval-eval-v3.freeze.json"
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
    return dataset_path, freeze_path, raw


GROUPS_FOR_TEST = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)


def _v3_inherited_case(case, *, source_sha256):
    inherited = copy.deepcopy(case)
    inherited["split"] = "development"
    inherited["lineage"] = {
        "source_dataset_id": "retrieval-eval-v2",
        "source_dataset_sha256": source_sha256,
        "source_split": case["split"],
        "source_case_id": case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": f"v3-inherited-{case['case_id']}",
    }
    return inherited


def _v3_new_case(case, *, split, sequence):
    result = copy.deepcopy(case)
    unique_block = "".join(
        chr(0x3400 + sequence * 48 + offset)
        for offset in range(40)
    )
    result["split"] = split
    result["query"] = (
        f"{unique_block} 场景资料核验："
        + "、".join(result["required_points"])
    )
    result["lineage"] = {
        "derivation": "new synthetic v3 query",
        "prior_dataset_case_id": None,
        "prior_query_reuse": False,
        "evaluator_case_key": f"v3-new-{split}-{sequence}",
    }
    return result


def _assign_v3_opaque_ids_and_order(cases):
    id_namespace = "retrieval-eval-v3-opaque-case-id-v1"
    order_namespace = "retrieval-eval-v3-case-order-v1"
    for case in cases:
        logical_key = case["lineage"]["evaluator_case_key"]
        case["case_id"] = (
            "v3-case-"
            + _sha256(f"{id_namespace}\0{logical_key}")[:16]
        )
    cases.sort(
        key=lambda case: _sha256(
            f"{order_namespace}\0"
            f"{case['lineage']['evaluator_case_key']}"
        )
    )


def _build_v3_query_audit(
    new_cases,
    historical_cases,
    *,
    v1_sha256,
    v2_sha256,
):
    v2_audit = _read_json(V2_DATASET_PATH)["version_query_audit"]
    terms = v2_audit["template"]["terms"]
    normalize_template = _template_normalizer(terms)
    evidence = []
    historical_pairs = []
    internal_pairs = []
    for index, case in enumerate(new_cases):
        per_historical = [
            (_jaccard(case["query"], old["query"]), old["case_id"])
            for old in historical_cases
        ]
        maximum = max(item[0] for item in per_historical)
        maximum_case_id = next(
            case_id
            for similarity, case_id in per_historical
            if similarity == maximum
        )
        evidence.append(
            {
                "case_id": case["case_id"],
                "split": case["split"],
                "normalized_query_sha256": _sha256(
                    _normalize_query(case["query"])
                ),
                "template_sha256": _sha256(
                    normalize_template(case["query"])
                ),
                "maximum_historical_trigram_jaccard": round(maximum, 6),
                "maximum_historical_case_id": maximum_case_id,
            }
        )
        historical_pairs.extend(
            (similarity, case["case_id"], historical_case_id)
            for similarity, historical_case_id in per_historical
        )
        internal_pairs.extend(
            (
                _jaccard(case["query"], prior["query"]),
                case["case_id"],
                prior["case_id"],
            )
            for prior in new_cases[:index]
        )
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    assert historical_maximum[0] < 0.55
    assert internal_maximum[0] < 0.55
    audit = copy.deepcopy(v2_audit)
    audit.update(
        {
            "historical_dataset_id": "retrieval-eval-v2",
            "historical_dataset_sha256": v2_sha256,
            "historical_dataset_ids": [
                "retrieval-eval-v1",
                "retrieval-eval-v2",
            ],
            "historical_dataset_sha256_by_id": {
                "retrieval-eval-v1": v1_sha256,
                "retrieval-eval-v2": v2_sha256,
            },
            "historical_case_count": len(historical_cases),
            "new_development_case_count": sum(
                case["split"] == "development" for case in new_cases
            ),
            "new_holdout_case_count": sum(
                case["split"] == "holdout" for case in new_cases
            ),
            "cases": evidence,
        }
    )
    audit["near_duplicate"].update(
        {
            "maximum_historical_similarity": round(
                historical_maximum[0],
                6,
            ),
            "maximum_historical_pair": list(historical_maximum[1:]),
            "maximum_internal_similarity": round(internal_maximum[0], 6),
            "maximum_internal_pair": list(internal_maximum[1:]),
        }
    )
    return audit


def _rewrite_dataset_and_freeze(dataset_path, freeze_path, raw):
    dataset_bytes = (
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    dataset_path.write_bytes(dataset_bytes)
    freeze = _read_json(freeze_path)
    freeze["dataset_bytes"] = len(dataset_bytes)
    freeze["dataset_sha256"] = _sha256(dataset_bytes)
    freeze_path.write_bytes(
        (
            json.dumps(freeze, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
    )
