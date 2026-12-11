from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import (
    _materialization_terms_for_retrieval_config,
)
from app.services.knowledge_retrieval_service import (
    HYBRID_RETRIEVAL_CONFIG,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
    RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION,
    RetrievalDecisionSignalsV1,
    RetrievalDecisionSignalsV3,
)


def _v3_signals() -> RetrievalDecisionSignalsV3:
    return RetrievalDecisionSignalsV3(
        contract_version=RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION,
        positive_keyword_candidate_count=1,
        vector_candidate_count=2,
        max_vector_cosine=0.6,
        second_vector_cosine=0.4,
        top1_top2_vector_margin=0.2,
        vector_below_minimum=False,
        trusted_lexical_support=False,
        trusted_lexical_route=None,
        top_candidate_keyword_rank=1,
        top_candidate_vector_rank=1,
        top_candidate_keyword_score=1.0,
        top_candidate_vector_score=0.6,
        top_candidate_ascii_leaf_heading_anchor=True,
        semantic_only_ambiguous=False,
        meaningful_lexical_evidence=True,
        lexical_evidence_strength="complete-heading-token",
        weak_bigram_candidate_count=0,
        strong_lexical_candidate_count=1,
        query_strong_lexical_coverage=1.0,
        top_keyword_margin=0.75,
        keyword_vector_top1_agree=True,
        top_candidate_complete_heading_match=True,
        top_candidate_complete_materialized_technical_match=True,
        top_candidate_rare_cjk_gram_match_count=0,
        complete_technical_materialized_candidate_count=1,
        unique_matching_weak_bigram_count=0,
        generic_single_weak_lexical_ood=False,
        lexical_top1_guard_applied=True,
        lexical_top1_guard_policy_id=(
            "frozen-label-free-strong-lexical-top1-v1"
        ),
        query_aspect_count=2,
        selected_aspect_ids=("aspect-0", "aspect-1"),
        aspect_coverage_selection_applied=True,
        final_selection_policy_id=(
            "deterministic-top3-aspect-coverage-v1"
        ),
        semantic_dense_certified=False,
    )


def test_v3_payload_is_fixed_schema_and_privacy_safe():
    payload = DatabaseKnowledgeAuthority._retrieval_decision_signals_payload(
        _v3_signals()
    )

    assert payload is not None
    assert payload["contract_version"] == (
        "knowledge.retrieval-decision-signals.v3"
    )
    assert payload["selected_aspect_ids"] == ["aspect-0", "aspect-1"]
    assert "query_text" not in payload
    assert "selector" not in payload
    assert "required_points" not in payload
    assert "case_id" not in payload

    tampered = copy.deepcopy(payload)
    tampered["selected_aspect_ids"] = ["aspect with query text"]
    with pytest.raises(ValueError, match="retrieval_decision_signals_invalid"):
        DatabaseKnowledgeAuthority._validate_retrieval_decision_signals_v3_payload(
            tampered
        )


def test_v2_payload_remains_available_only_for_legacy_replay():
    legacy = RetrievalDecisionSignalsV1(
        positive_keyword_candidate_count=0,
        vector_candidate_count=0,
        max_vector_cosine=None,
        second_vector_cosine=None,
        top1_top2_vector_margin=None,
        vector_below_minimum=False,
        trusted_lexical_support=False,
        trusted_lexical_route=None,
        top_candidate_keyword_rank=None,
        top_candidate_vector_rank=None,
        top_candidate_keyword_score=None,
        top_candidate_vector_score=None,
        top_candidate_ascii_leaf_heading_anchor=False,
        semantic_only_ambiguous=False,
    )

    payload = DatabaseKnowledgeAuthority._retrieval_decision_signals_payload(
        legacy
    )

    assert payload == {
        "contract_version": "knowledge.retrieval-decision-signals.v2",
        "positive_keyword_candidate_count": 0,
        "vector_candidate_count": 0,
        "max_vector_cosine": None,
        "second_vector_cosine": None,
        "top1_top2_vector_margin": None,
        "vector_below_minimum": False,
        "trusted_lexical_support": False,
        "trusted_lexical_route": None,
        "top_candidate_keyword_rank": None,
        "top_candidate_vector_rank": None,
        "top_candidate_keyword_score": None,
        "top_candidate_vector_score": None,
        "top_candidate_ascii_leaf_heading_anchor": False,
        "semantic_only_ambiguous": False,
    }


def test_materialization_validation_uses_the_indexs_frozen_lexical_view():
    chunk = SimpleNamespace(
        document_title="DocumentOnly",
        heading="LeafOnly",
        heading_path=["DocumentOnly", "LeafOnly"],
        knowledge_tags=["TagOnly"],
        prerequisites=["PrerequisiteOnly"],
        content="BodyOnly",
    )

    legacy_terms = _materialization_terms_for_retrieval_config(
        chunk,
        retrieval_config=LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
    )
    v2_terms = _materialization_terms_for_retrieval_config(
        chunk,
        retrieval_config=HYBRID_RETRIEVAL_CONFIG,
    )

    assert {"documentonly", "tagonly", "prerequisiteonly"}.issubset(
        legacy_terms
    )
    assert "leafonly" in v2_terms
    assert "bodyonly" in v2_terms
    assert not {
        "documentonly",
        "tagonly",
        "prerequisiteonly",
    }.intersection(v2_terms)
