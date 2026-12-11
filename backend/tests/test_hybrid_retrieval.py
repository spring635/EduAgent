from __future__ import annotations

import copy
import hashlib
import json
import math
import struct
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import mock_orchestrator
from app.core.config import Settings
from app.db.base import Base
from app.models.knowledge import (
    DocumentVersion,
    IndexChunkMaterialization,
    IndexVersion,
    RetrievalRun,
    RetrievalRunHit,
)
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import (
    EMBEDDING_NONE_SIGNATURE,
    KEYWORD_BASELINE_CONFIG,
    KnowledgeIndexCASConflict,
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)
from app.services.markdown_knowledge_service import KnowledgeChunk
from app.services.knowledge_retrieval_service import (
    BGE_MODEL_REVISION,
    EMBEDDING_SIGNATURE_CONTRACT_VERSION,
    EmbeddingError,
    HYBRID_RETRIEVAL_CONFIG,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V2,
    LEGACY_HYBRID_RETRIEVAL_CONFIG_V3,
    HybridMaterialization,
    LocalBgeEmbeddingProvider,
    RRF_STABLE_TIE_BREAK,
    RetrievalRequestV1,
    VECTOR_REPRESENTATION,
    VECTOR_REPRESENTATION_SHA256,
    VECTOR_SCORE_SPACE,
    hybrid_rank,
    hybrid_rank_with_signals,
    normalized_retrieval_config,
    validate_embedding_retrieval_pair,
)
from app.services import knowledge_runtime_service
from app.services.knowledge_runtime_service import (
    database_knowledge_authority,
    search_knowledge,
)
from app.services import knowledge_retrieval_service


KNOWLEDGE_ROOT = (
    Path(__file__).resolve().parents[1] / "app" / "data" / "knowledge_base"
)


class DeterministicEmbedding:
    def __init__(self, *, fail_documents: bool = False, fail_query: bool = False):
        self.fail_documents = fail_documents
        self.fail_query = fail_query
        self.query_calls = 0

    @property
    def signature(self):
        return {
            "contract_version": EMBEDDING_SIGNATURE_CONTRACT_VERSION,
            "provider_role": "embedding",
            "mode": "local",
            "provider": "deterministic-test",
            "model": "retrieval-test-v1",
            "revision": "test-revision",
            "dimensions": 512,
            "pooling": "cls",
            "normalization": "l2",
            "dtype": "float32",
            "device": "cpu",
            "vector_score_space": VECTOR_SCORE_SPACE,
            "vector_representation": copy.deepcopy(
                VECTOR_REPRESENTATION
            ),
            "vector_representation_sha256": (
                VECTOR_REPRESENTATION_SHA256
            ),
            "local_files_only": True,
            "trust_remote_code": False,
        }

    def embed_documents(self, texts):
        if self.fail_documents:
            raise EmbeddingError("embedding_document_failed")
        return [self._vector(self._document_axis(text)) for text in texts]

    def embed_query(self, text):
        self.query_calls += 1
        if self.fail_query:
            raise EmbeddingError("embedding_query_failed")
        lowered = str(text).lower()
        if "fastapi" in lowered or "接口" in lowered:
            axis = 4
        elif "embedding" in lowered or "向量" in lowered:
            axis = 2
        elif "markdown" in lowered or "切分" in lowered:
            axis = 1
        elif "prompt" in lowered or "引用" in lowered:
            axis = 3
        else:
            axis = 0
        return self._vector(axis)

    @staticmethod
    def _document_axis(text):
        if "FastAPI 问答接口验收" in text:
            return 4
        if "Prompt 组装与引用" in text:
            return 3
        if "Embedding 与向量检索" in text:
            return 2
        if "Markdown 文档切分" in text:
            return 1
        return 0

    @staticmethod
    def _vector(axis):
        vector = [0.0] * 512
        vector[axis] = 1.0
        return vector


class PinnedLocalSignatureEmbedding(DeterministicEmbedding):
    def __init__(self, *, signature_overrides=None, **kwargs):
        super().__init__(**kwargs)
        self.signature_overrides = dict(signature_overrides or {})

    @property
    def signature(self):
        return {
            **dict(LocalBgeEmbeddingProvider(KNOWLEDGE_ROOT).signature),
            **self.signature_overrides,
        }


class SemanticOnlyQueryEmbedding(DeterministicEmbedding):
    def embed_query(self, _text):
        self.query_calls += 1
        return self._vector(2)


class FixedConfidenceEmbedding(DeterministicEmbedding):
    def __init__(self, similarity):
        super().__init__()
        self.similarity = float(similarity)

    def embed_documents(self, texts):
        return [self._vector(0) for _text in texts]

    def embed_query(self, _text):
        self.query_calls += 1
        vector = [0.0] * 512
        vector[0] = self.similarity
        vector[-1] = math.sqrt(1.0 - self.similarity**2)
        return vector


class SemanticMarginEmbedding(DeterministicEmbedding):
    def __init__(self, scores):
        super().__init__()
        self.scores = tuple(float(score) for score in scores)

    def embed_documents(self, texts):
        scores = (*self.scores, *((0.3,) * len(texts)))
        return [
            self._cosine_vector(scores[index])
            for index, _text in enumerate(texts)
        ]

    def embed_query(self, _text):
        self.query_calls += 1
        return self._vector(0)

    @staticmethod
    def _cosine_vector(cosine):
        vector = [0.0] * 512
        vector[0] = float(cosine)
        vector[-1] = math.sqrt(1.0 - float(cosine) ** 2)
        return vector


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.drop_all(engine)
    engine.dispose()


def _hybrid_authority(db, *, provider=None, data_scope="test"):
    provider = provider or DeterministicEmbedding()
    lifecycle = KnowledgeLifecycleService(db)
    bootstrap = lifecycle.bootstrap_legacy_manifest(
        KNOWLEDGE_ROOT,
        data_scope=data_scope,
    )
    built = lifecycle.build_index(
        bootstrap.knowledge_base_id,
        data_scope=data_scope,
        execution_mode=(
            "real_provider" if data_scope == "formal" else "mock"
        ),
        provider_role="embedding",
        embedding_provider=provider,
        retrieval_config=HYBRID_RETRIEVAL_CONFIG,
        build_request_key="hybrid-test",
    )
    assert built.status == "built"
    assert lifecycle.validate_index(built.index_version_id).valid
    lifecycle.activate_index(
        knowledge_base_id=bootstrap.knowledge_base_id,
        index_version_id=built.index_version_id,
        expected_revision=0,
        data_scope=data_scope,
        runtime_signature={
            "embedding": dict(provider.signature),
            "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
        },
    )
    authority = DatabaseKnowledgeAuthority(
        db,
        knowledge_base_id=bootstrap.knowledge_base_id,
        data_scope=data_scope,
        embedding_provider=provider,
        retrieval_config=HYBRID_RETRIEVAL_CONFIG,
        allow_keyword_fallback=True,
    )
    return lifecycle, bootstrap, built, authority, provider


def _ranking_chunk(
    name,
    *,
    source_path,
    heading=None,
    heading_path=None,
    content=None,
):
    resolved_heading = heading or f"Heading {name}"
    return KnowledgeChunk(
        chunk_id=f"chunk-{name}",
        chunk_version=f"version-{name}",
        identity_version="canonical-chunk-id.v1",
        document_title=f"Document {name}",
        heading=resolved_heading,
        source_path=source_path,
        domain="RAG",
        difficulty="beginner",
        knowledge_tags=[],
        prerequisites=[],
        excerpt=name,
        content=content or name,
        heading_path=heading_path or [resolved_heading],
        occurrence_index=1,
        parser_version="test-parser-v1",
        source_version="test-source-v1",
        source_sha256="a" * 64,
        content_sha256="b" * 64,
        knowledge_base_id="test-kb",
        knowledge_base_version="test-kb-v1",
        verification_status="verified",
        verification_reasons=[],
    )


def _ranking_vector(cosine):
    vector = [0.0] * 512
    vector[0] = float(cosine)
    vector[1] = math.sqrt(1.0 - float(cosine) ** 2)
    return tuple(vector)


def _ranking_materialization(chunk, *, terms, cosine):
    frequencies = dict(terms)
    return HybridMaterialization(
        chunk_id=chunk.chunk_id,
        chunk_version=chunk.chunk_version,
        document_length=sum(frequencies.values()),
        term_frequencies=frequencies,
        embedding_vector=_ranking_vector(cosine),
        embedding_sha256="c" * 64,
    )


def test_default_index_signature_remains_stage5_keyword_baseline(session_factory):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        built = lifecycle.build_index(bootstrap.knowledge_base_id)
        index = db.get(IndexVersion, built.index_version_id)
        assert index.embedding_signature == EMBEDDING_NONE_SIGNATURE
        assert index.retrieval_config == KEYWORD_BASELINE_CONFIG
        assert index.signature_payload["embedding"] == EMBEDDING_NONE_SIGNATURE
        assert index.signature_payload["retrieval"] == KEYWORD_BASELINE_CONFIG


def test_hybrid_config_freezes_confidence_and_exact_rrf_tie_break():
    assert HYBRID_RETRIEVAL_CONFIG["strategy"] == (
        "bm25-v2-exact-cosine-rrf-alias-phrase-v2"
    )
    assert HYBRID_RETRIEVAL_CONFIG["tokenizer"] == (
        "eduagent-retrieval-tokenizer-v2"
    )
    assert HYBRID_RETRIEVAL_CONFIG["lexical_materialization"] == {
        "field_view": "canonical-leaf-heading-plus-content-only",
        "document_title": "excluded",
        "heading_path": "leaf-heading-only",
        "knowledge_tags": "excluded",
        "prerequisites": "excluded",
        "ascii_code_path": "whole-token-casefold",
        "cjk": "whole-span-plus-4-3-2-grams",
        "query_token_policy": "stable-deduplicate",
        "serialization": "term-frequencies-json-sorted-v2",
    }
    assert HYBRID_RETRIEVAL_CONFIG["confidence"]["minimum"] == 0.475
    assert HYBRID_RETRIEVAL_CONFIG["confidence"][
        "semantic_only_ambiguity"
    ] == {
            "mode": "fail_closed",
            "applies_when": (
                "no_required_points_and_no_meaningful_lexical_evidence"
            ),
            "metric": "raw_top1_minus_top2_vector_cosine",
            "near_floor_upper_exclusive": 0.5,
            "minimum_margin": 0.002,
            "comparison": "reject_below",
            "weak_lexical_evidence": (
                "generic-single-weak-bigram-ood-v3-with-backticked-phrase-dense-exception"
            ),
            "generic_single_weak_ood": {
                "positive_keyword_candidate_count": 1,
                "weak_bigram_candidate_count": 1,
                "unique_matching_weak_bigram_count": 1,
                "query_aspect_count": 0,
                "requires_no_meaningful_lexical_evidence": True,
                "requires_no_complete_technical_materialized_token": True,
                "backticked_ascii_phrase_literal_dense_exception": {
                    "mode": (
                        "frozen-label-free-backticked-ascii-phrase-dense-ood-exception-v1"
                    ),
                    "evaluation_scope": "full_candidate_set_before_top_k",
                    "query_literal": "backtick-delimited-ascii-identifier-words",
                    "minimum_identifier_words": 2,
                    "maximum_identifier_words": 4,
                    "candidate_field": "canonical_leaf_heading_or_content",
                    "phrase_match": (
                        "ascii-whole-words-casefold-exact-whitespace-contiguous"
                    ),
                    "document_frequency": "exactly-one-canonical-chunk",
                    "positive_keyword_candidate_count": 1,
                    "raw_route_requirement": (
                        "single-positive-bm25-candidate-and-keyword-top1-and-vector-top1"
                    ),
                    "minimum_raw_cosine": 0.5,
                    "minimum_raw_margin": 0.002,
                    "effect": (
                        "exclude-only-from-generic-single-weak-lexical-ood-never-meaningful-"
                        "never-below-vector-floor"
                    ),
                },
            },
        }
    assert HYBRID_RETRIEVAL_CONFIG["confidence"][
        "trusted_lexical_support"
    ] == {
        "mode": "allow_below_vector_floor",
            "applies_when": (
                "no_required_points_and_meaningful_lexical_evidence"
            ),
        "evaluation_scope": "full_candidate_set_before_top_k",
        "routes": {
            "ascii_leaf_heading_anchor": {
                "query_forms": ["plain", "backtick"],
                "candidate_field": "leaf_heading",
                "match": "ascii_whole_token_casefold_exact_intersection",
                "maximum_keyword_rank": 3,
                "maximum_vector_rank": 3,
                "minimum_keyword_score_exclusive": 0.0,
            },
            "materialized_technical_token": {
                "query_forms": ["plain", "backtick"],
                "candidate_field": "canonical_leaf_heading_or_content",
                "match": "complete_ascii_code_path_casefold_exact",
                "maximum_keyword_rank": 1,
                "maximum_vector_rank": 2,
                "minimum_keyword_score_exclusive": 0.0,
            },
            "dual_route_near_floor": {
                "maximum_keyword_rank": 2,
                "maximum_vector_rank": 2,
                "minimum_keyword_score": 0.5,
                "minimum_vector_score": 0.45,
            },
        },
    }
    assert HYBRID_RETRIEVAL_CONFIG["fusion"]["stable_tie_break"] == (
        RRF_STABLE_TIE_BREAK
    )
    assert HYBRID_RETRIEVAL_CONFIG["lexical_ranking"][
        "meaningful_evidence"
    ]["backticked_ascii_code_alias"] == {
        "mode": "frozen-label-free-backticked-ascii-code-alias-v1",
        "evaluation_scope": "full_candidate_set_before_top_k",
        "query_literal": "backtick-delimited-ascii-identifier-words",
        "minimum_identifier_words": 2,
        "maximum_identifier_words": 4,
        "candidate_field": "canonical_leaf_heading_or_content",
        "canonical_token": "technical-token-with-separator",
        "separator_characters": "_./#+-",
        "match": "casefold-compact-exact-equality",
        "raw_route_requirement": "keyword-top1-and-vector-top1",
        "effect": "meaningful-evidence-only-never-below-vector-floor",
    }
    assert HYBRID_RETRIEVAL_CONFIG["confidence"]["semantic_only_ambiguity"][
        "generic_single_weak_ood"
    ]["backticked_ascii_phrase_literal_dense_exception"] == {
        "mode": (
            "frozen-label-free-backticked-ascii-phrase-dense-ood-exception-v1"
        ),
        "evaluation_scope": "full_candidate_set_before_top_k",
        "query_literal": "backtick-delimited-ascii-identifier-words",
        "minimum_identifier_words": 2,
        "maximum_identifier_words": 4,
        "candidate_field": "canonical_leaf_heading_or_content",
        "phrase_match": (
            "ascii-whole-words-casefold-exact-whitespace-contiguous"
        ),
        "document_frequency": "exactly-one-canonical-chunk",
        "positive_keyword_candidate_count": 1,
        "raw_route_requirement": (
            "single-positive-bm25-candidate-and-keyword-top1-and-vector-top1"
        ),
        "minimum_raw_cosine": 0.5,
        "minimum_raw_margin": 0.002,
        "effect": (
            "exclude-only-from-generic-single-weak-lexical-ood-never-meaningful-"
            "never-below-vector-floor"
        ),
    }
    assert HYBRID_RETRIEVAL_CONFIG["coverage_selection"][
        "aspect_support"
    ] == "unique-aspect-term-positive-bm25-v2"
    assert HYBRID_RETRIEVAL_CONFIG["coverage_selection"][
        "minimum_cjk_term_width"
    ] == 3
    assert normalized_retrieval_config(HYBRID_RETRIEVAL_CONFIG) == (
        HYBRID_RETRIEVAL_CONFIG
    )
    assert normalized_retrieval_config(
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V1
    ) == LEGACY_HYBRID_RETRIEVAL_CONFIG_V1
    assert normalized_retrieval_config(
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V2
    ) == LEGACY_HYBRID_RETRIEVAL_CONFIG_V2
    assert normalized_retrieval_config(
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V3
    ) == LEGACY_HYBRID_RETRIEVAL_CONFIG_V3


def test_legacy_tokenizer_replay_preserves_pre_v2_path_tokenization():
    assert knowledge_retrieval_service._tokenize_retrieval_text_v1(
        "/v1/RAG"
    ) == ("v1", "rag")
    assert knowledge_retrieval_service.tokenize_retrieval_text("/v1/RAG") == (
        "/v1/rag",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("stable_tie_break", None),
        ("stable_tie_break", "vector-score-first"),
        ("algorithm", "weighted-sum"),
    ),
)
def test_hybrid_config_rejects_fusion_policy_drift(field, value):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    if value is None:
        config["fusion"].pop(field)
    else:
        config["fusion"][field] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize(
    ("path", "value"),
    (
        (("score_space",), "raw-bge-cls"),
        (("representation_sha256",), "0" * 64),
        (
            ("representation", "document_base_serialization"),
            "leaf-heading-only-v1",
        ),
        (
            ("representation", "anchor", "namespace"),
            "unfrozen-anchor-namespace",
        ),
        (
            ("representation", "anchor", "query_exclusions"),
            ["answer"],
        ),
        (
            ("representation", "anchor", "path_exclusion"),
            "global-token-value-exclusion",
        ),
        (
            ("representation", "composition", "anchor_weight"),
            0.250001,
        ),
        (
            ("representation", "composition", "operation"),
            "normalize-before-weighting",
        ),
    ),
)
def test_hybrid_config_rejects_each_vector_representation_drift(path, value):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    target = config["vector"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


def test_embedding_signature_rejects_partial_or_drifted_representation():
    signature = {
        "contract_version": EMBEDDING_SIGNATURE_CONTRACT_VERSION,
        "provider_role": "embedding",
        "dimensions": 512,
        "vector_score_space": knowledge_retrieval_service.VECTOR_SCORE_SPACE,
        "vector_representation": copy.deepcopy(
            knowledge_retrieval_service.VECTOR_REPRESENTATION
        ),
        "vector_representation_sha256": (
            knowledge_retrieval_service.VECTOR_REPRESENTATION_SHA256
        ),
    }
    assert knowledge_retrieval_service.normalized_embedding_signature(
        signature
    ) == signature

    drifts = []
    for field in (
        "vector_score_space",
        "vector_representation",
        "vector_representation_sha256",
    ):
        missing = copy.deepcopy(signature)
        missing.pop(field)
        drifts.append(missing)
    score_space = copy.deepcopy(signature)
    score_space["vector_score_space"] = "raw-bge-cls"
    drifts.append(score_space)
    representation = copy.deepcopy(signature)
    representation["vector_representation"]["composition"][
        "anchor_weight"
    ] = 0.5
    drifts.append(representation)
    representation_sha = copy.deepcopy(signature)
    representation_sha["vector_representation_sha256"] = "f" * 64
    drifts.append(representation_sha)
    dimensions = copy.deepcopy(signature)
    dimensions["dimensions"] = 256
    drifts.append(dimensions)

    for drifted in drifts:
        with pytest.raises(
            EmbeddingError,
            match="embedding_vector_representation_invalid",
        ):
            knowledge_retrieval_service.normalized_embedding_signature(
                drifted
            )


def test_embedding_signature_must_match_frozen_retrieval_score_space():
    signature = copy.deepcopy(DeterministicEmbedding().signature)
    normalized_signature, normalized_config = (
        validate_embedding_retrieval_pair(
            signature,
            HYBRID_RETRIEVAL_CONFIG,
        )
    )
    assert normalized_signature == signature
    assert normalized_config == HYBRID_RETRIEVAL_CONFIG

    signature.pop("vector_score_space")
    signature.pop("vector_representation")
    signature.pop("vector_representation_sha256")
    with pytest.raises(
        EmbeddingError,
        match="embedding_retrieval_representation_mismatch",
    ):
        validate_embedding_retrieval_pair(
            signature,
            HYBRID_RETRIEVAL_CONFIG,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("minimum", 0.474999),
        ("minimum", "0.475"),
        ("status", "RECALIBRATED"),
        ("near_floor_upper_exclusive", 0.500001),
        ("near_floor_upper_exclusive", "0.5"),
        ("minimum_margin", 0.001999),
        ("minimum_margin", "0.002"),
        ("comparison", "reject_at_or_below"),
        ("mode", "allow"),
    ),
)
def test_hybrid_config_rejects_confidence_policy_drift(field, value):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    if field in {"minimum", "status"}:
        config["confidence"][field] = value
    else:
        config["confidence"]["semantic_only_ambiguity"][field] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize(
    ("route", "field", "value"),
    (
        (None, "mode", "disabled"),
        (None, "applies_when", "any_query"),
        (None, "evaluation_scope", "returned_top_k"),
        (
            "ascii_leaf_heading_anchor",
            "query_forms",
            ["plain"],
        ),
        (
            "ascii_leaf_heading_anchor",
            "candidate_field",
            "heading_path",
        ),
        (
            "ascii_leaf_heading_anchor",
            "match",
            "substring",
        ),
        ("ascii_leaf_heading_anchor", "maximum_keyword_rank", True),
        ("ascii_leaf_heading_anchor", "maximum_vector_rank", 4),
        (
            "ascii_leaf_heading_anchor",
            "minimum_keyword_score_exclusive",
            0,
        ),
        ("dual_route_near_floor", "maximum_keyword_rank", 2.0),
        ("dual_route_near_floor", "maximum_vector_rank", False),
        ("dual_route_near_floor", "minimum_keyword_score", 0.499999),
        ("dual_route_near_floor", "minimum_vector_score", "0.45"),
    ),
)
def test_hybrid_config_rejects_trusted_lexical_policy_drift(
    route,
    field,
    value,
):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    trusted = config["confidence"]["trusted_lexical_support"]
    target = trusted if route is None else trusted["routes"][route]
    target[field] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize("mutation", ("missing", "extra"))
def test_hybrid_config_rejects_trusted_lexical_key_drift(mutation):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    route = config["confidence"]["trusted_lexical_support"]["routes"][
        "dual_route_near_floor"
    ]
    if mutation == "missing":
        route.pop("minimum_vector_score")
    else:
        route["unfrozen"] = True

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("minimum_identifier_words", 1),
        ("maximum_identifier_words", 5),
        ("candidate_field", "heading_path"),
        ("canonical_token", "any-ascii-token"),
        ("separator_characters", "_"),
        ("match", "substring"),
        ("raw_route_requirement", "keyword-top1-only"),
        ("effect", "allow-below-vector-floor"),
    ),
)
def test_hybrid_config_rejects_backticked_code_alias_policy_drift(field, value):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    config["lexical_ranking"]["meaningful_evidence"][
        "backticked_ascii_code_alias"
    ][field] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize("mutation", ("missing", "extra"))
def test_hybrid_config_rejects_backticked_code_alias_key_drift(mutation):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    alias_policy = config["lexical_ranking"]["meaningful_evidence"][
        "backticked_ascii_code_alias"
    ]
    if mutation == "missing":
        alias_policy.pop("effect")
    else:
        alias_policy["unfrozen"] = True

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("minimum_identifier_words", 1),
        ("maximum_identifier_words", 5),
        ("phrase_match", "substring"),
        ("document_frequency", "one-or-more-canonical-chunks"),
        ("positive_keyword_candidate_count", 2),
        ("raw_route_requirement", "keyword-top1-only"),
        ("minimum_raw_cosine", 0.499999),
        ("minimum_raw_margin", 0.001999),
        ("effect", "meaningful-lexical-evidence"),
    ),
)
def test_hybrid_config_rejects_backticked_phrase_dense_exception_drift(
    field,
    value,
):
    config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
    config["confidence"]["semantic_only_ambiguity"][
        "generic_single_weak_ood"
    ]["backticked_ascii_phrase_literal_dense_exception"][field] = value

    with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
        normalized_retrieval_config(config)


@pytest.mark.parametrize(
    ("top_score", "second_score", "keyword", "ambiguous"),
    (
        (0.4801, 0.4795, False, True),
        (0.4800, 0.4780, False, False),
        (0.5000, 0.4995, False, False),
        (0.5190, 0.5185, False, False),
        (0.474999, 0.4745, False, False),
        # A merely positive BM25 score is not meaningful lexical evidence.
        (0.4801, 0.4795, True, True),
    ),
)
def test_semantic_only_ambiguity_uses_full_raw_candidate_set(
    top_score,
    second_score,
    keyword,
    ambiguous,
):
    first = _ranking_chunk("first", source_path="first.md")
    second = _ranking_chunk("second", source_path="second.md")
    query = "needle" if keyword else "unmatched"
    terms = {"needle": 1} if keyword else {"document": 1}
    ranked = hybrid_rank_with_signals(
        chunks=(first, second),
        materializations=(
            _ranking_materialization(
                first,
                terms=terms,
                cosine=top_score,
            ),
            _ranking_materialization(
                second,
                terms=terms,
                cosine=second_score,
            ),
        ),
        query=query,
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert len(ranked.hits) == 1
    assert ranked.decision_signals.vector_candidate_count == 2
    assert ranked.decision_signals.max_vector_cosine == pytest.approx(
        top_score,
        rel=0.0,
        abs=1e-12,
    )
    assert ranked.decision_signals.second_vector_cosine == pytest.approx(
        second_score,
        rel=0.0,
        abs=1e-12,
    )
    assert ranked.decision_signals.top1_top2_vector_margin == pytest.approx(
        top_score - second_score,
        rel=0.0,
        abs=1e-12,
    )
    assert ranked.decision_signals.vector_below_minimum is (
        top_score < 0.475
    )
    assert ranked.decision_signals.semantic_only_ambiguous is ambiguous


def test_weak_satellite_link_bigram_never_bypasses_fail_closed_with_top_k_one():
    """A shared ``链路`` bigram is audit data, not retrieval support."""

    linked = _ranking_chunk(
        "linked",
        source_path="linked.md",
        heading="Embedding Notes",
    )
    semantic_neighbor = _ranking_chunk(
        "neighbor",
        source_path="neighbor.md",
        heading="Semantic Notes",
    )
    unrelated = _ranking_chunk(
        "unrelated",
        source_path="unrelated.md",
        heading="Other Notes",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(linked, semantic_neighbor, unrelated),
        materializations=(
            _ranking_materialization(
                linked,
                terms={"\u94fe\u8def": 1},
                cosine=0.81,
            ),
            _ranking_materialization(
                semantic_neighbor,
                terms={"other": 1},
                cosine=0.80,
            ),
            _ranking_materialization(
                unrelated,
                terms={"other": 1},
                cosine=0.20,
            ),
        ),
        query=(
            "\u91cf\u5b50\u5bc6\u94a5\u5206\u53d1\u7684\u8bf1\u9a97\u6001"
            "\u534f\u8bae\u5728\u536b\u661f\u94fe\u8def\u5982\u4f55\u6821\u51c6"
        ),
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert len(ranked.hits) == 1  # immutable audit hit still exists
    assert ranked.decision_signals.vector_candidate_count == 3
    assert ranked.decision_signals.positive_keyword_candidate_count == 1
    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.weak_bigram_candidate_count == 1
    assert ranked.decision_signals.unique_matching_weak_bigram_count == 1
    assert ranked.decision_signals.generic_single_weak_lexical_ood is True
    assert ranked.decision_signals.semantic_dense_certified is True
    assert ranked.decision_signals.semantic_only_ambiguous is True


def _backticked_code_alias_rank(
    *,
    query: str,
    target_cosine: float,
    neighbor_cosine: float,
    config=None,
):
    target = _ranking_chunk(
        "alias-target",
        source_path="target.md",
        heading="Canonical Storage",
        content="Persist the canonical `chunk_id` beside generated output.",
    )
    neighbor = _ranking_chunk(
        "alias-neighbor",
        source_path="neighbor.md",
        heading="General Retrieval",
        content="Unrelated retrieval notes.",
    )
    return hybrid_rank_with_signals(
        chunks=(target, neighbor),
        materializations=(
            _ranking_materialization(
                target,
                terms={"chunk": 2, "id": 2, "key": 1},
                cosine=target_cosine,
            ),
            _ranking_materialization(
                neighbor,
                terms={"other": 1},
                cosine=neighbor_cosine,
            ),
        ),
        query=query,
        query_vector=_ranking_vector(1.0),
        top_k=1,
        config=config,
    )


def test_backticked_ascii_code_alias_requires_exact_canonical_dual_top1_match():
    ranked = _backticked_code_alias_rank(
        query="`chunk id`",
        target_cosine=0.4801,
        neighbor_cosine=0.4795,
    )

    assert ranked.hits[0].chunk.chunk_id == "chunk-alias-target"
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 1
    assert ranked.decision_signals.meaningful_lexical_evidence is True
    assert ranked.decision_signals.lexical_evidence_strength == (
        "strong_backticked_ascii_code_alias"
    )
    assert ranked.decision_signals.generic_single_weak_lexical_ood is False
    assert ranked.decision_signals.semantic_only_ambiguous is False


@pytest.mark.parametrize(
    "query",
    (
        "chunk id",
        "`chunk key`",
    ),
)
def test_backticked_ascii_code_alias_rejects_plain_or_nonmatching_alias(query):
    ranked = _backticked_code_alias_rank(
        query=query,
        target_cosine=0.4801,
        neighbor_cosine=0.4795,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == "none"
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_backticked_ascii_code_alias_requires_raw_bm25_and_vector_top1():
    ranked = _backticked_code_alias_rank(
        query="`chunk id`",
        target_cosine=0.4795,
        neighbor_cosine=0.4801,
    )

    assert ranked.hits[0].chunk.chunk_id == "chunk-alias-target"
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 2
    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_backticked_ascii_code_alias_never_opens_below_vector_floor_exception():
    ranked = _backticked_code_alias_rank(
        query="`chunk id`",
        target_cosine=0.46,
        neighbor_cosine=0.45,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is True
    assert ranked.decision_signals.vector_below_minimum is True
    assert ranked.decision_signals.trusted_lexical_support is False
    assert ranked.decision_signals.trusted_lexical_route is None


def test_legacy_v2_replay_does_not_apply_v7_backticked_code_alias_policy():
    ranked = _backticked_code_alias_rank(
        query="`chunk id`",
        target_cosine=0.4801,
        neighbor_cosine=0.4795,
        config=LEGACY_HYBRID_RETRIEVAL_CONFIG_V2,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.semantic_only_ambiguous is True


def _backticked_phrase_literal_rank(
    *,
    query: str,
    target_cosine: float,
    neighbor_cosine: float,
    neighbor_content: str = "Unrelated retrieval notes.",
    neighbor_terms=None,
    top_k: int = 1,
    config=None,
):
    target = _ranking_chunk(
        "phrase-target",
        source_path="target.md",
        heading="Canonical Storage",
        content="\u751f\u6210\u8bfe\u4ef6\u65f6\uff0c\u5e94\u4fdd\u7559\u4f7f\u7528\u8fc7\u7684 chunk id\u3002",
    )
    neighbor = _ranking_chunk(
        "phrase-neighbor",
        source_path="neighbor.md",
        heading="General Retrieval",
        content=neighbor_content,
    )
    return hybrid_rank_with_signals(
        chunks=(target, neighbor),
        materializations=(
            _ranking_materialization(
                target,
                terms={"chunk": 2, "id": 2, "\u8bfe\u4ef6": 1},
                cosine=target_cosine,
            ),
            _ranking_materialization(
                neighbor,
                terms=neighbor_terms or {"other": 1},
                cosine=neighbor_cosine,
            ),
        ),
        query=query,
        query_vector=_ranking_vector(1.0),
        top_k=top_k,
        config=config,
    )


def test_backticked_ascii_phrase_dense_exception_is_not_meaningful_lexical():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.5,
        neighbor_cosine=0.498,
        top_k=1,
    )

    assert ranked.hits[0].chunk.chunk_id == "chunk-phrase-target"
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 1
    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "backticked_ascii_phrase_literal_dense_exception"
    )
    assert ranked.decision_signals.trusted_lexical_support is False
    assert ranked.decision_signals.trusted_lexical_route is None
    assert ranked.decision_signals.generic_single_weak_lexical_ood is False
    assert ranked.decision_signals.semantic_only_ambiguous is False


@pytest.mark.parametrize(
    "query",
    (
        "chunk id \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        "`chunk identifier` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
    ),
)
def test_backticked_ascii_phrase_dense_exception_requires_exact_literal(query):
    ranked = _backticked_phrase_literal_rank(
        query=query,
        target_cosine=0.5,
        neighbor_cosine=0.498,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.generic_single_weak_lexical_ood is True
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_backticked_ascii_phrase_dense_exception_requires_unique_canonical_phrase():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.5,
        neighbor_cosine=0.498,
        neighbor_content="\u53e6\u4e00\u5904\u4e5f\u8bb0\u5f55\u4e86 chunk id\u3002",
        top_k=1,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.generic_single_weak_lexical_ood is True
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_backticked_ascii_phrase_dense_exception_requires_raw_dual_top1():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.498,
        neighbor_cosine=0.5,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.generic_single_weak_lexical_ood is True
    assert ranked.decision_signals.semantic_only_ambiguous is True


@pytest.mark.parametrize(
    ("target_cosine", "neighbor_cosine"),
    (
        (0.499999, 0.497999),
        (0.5, 0.498001),
    ),
)
def test_backticked_ascii_phrase_dense_exception_requires_frozen_dense_boundaries(
    target_cosine,
    neighbor_cosine,
):
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=target_cosine,
        neighbor_cosine=neighbor_cosine,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.generic_single_weak_lexical_ood is True
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_backticked_ascii_phrase_dense_exception_uses_complete_candidates_before_top_k():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.5,
        neighbor_cosine=0.498,
        neighbor_terms={"chunk": 1, "id": 1, "\u8bfe\u4ef6": 1},
        top_k=1,
    )

    assert len(ranked.hits) == 1
    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == "weak_bigram"
    assert ranked.decision_signals.semantic_only_ambiguous is False


def test_backticked_ascii_phrase_dense_exception_does_not_open_low_vector_route():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.474999,
        neighbor_cosine=0.45,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.vector_below_minimum is True
    assert ranked.decision_signals.trusted_lexical_support is False
    assert ranked.decision_signals.trusted_lexical_route is None


def test_legacy_v3_replay_does_not_apply_v7_phrase_dense_exception():
    ranked = _backticked_phrase_literal_rank(
        query="`chunk id` \u5e94\u600e\u6837\u968f\u8bfe\u4ef6\u4ea7\u7269\u4fdd\u5b58\u4ee5\u56de\u6307\u539f\u5207\u7247\uff1f",
        target_cosine=0.5,
        neighbor_cosine=0.498,
        config=LEGACY_HYBRID_RETRIEVAL_CONFIG_V3,
    )

    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.lexical_evidence_strength == (
        "weak_bigram_generic_ood"
    )
    assert ranked.decision_signals.semantic_only_ambiguous is True


def test_non_generic_weak_bigram_does_not_globally_block_dense_certification():
    """A second positive lexical route prevents the single-weak OOD rule."""

    vector_first = _ranking_chunk(
        "vector-first",
        source_path="a-vector.md",
        heading="General Notes",
    )
    weak_keyword = _ranking_chunk(
        "weak-keyword",
        source_path="b-weak.md",
        heading="Other Notes",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(vector_first, weak_keyword),
        materializations=(
            _ranking_materialization(
                vector_first,
                terms={"calibrate": 2},
                cosine=0.95,
            ),
            _ranking_materialization(
                weak_keyword,
                terms={"\u94fe\u8def": 1},
                cosine=0.80,
            ),
        ),
        query=(
            "calibrate \u91cf\u5b50\u5bc6\u94a5\u5206\u53d1\u5728\u536b\u661f"
            "\u94fe\u8def\u5982\u4f55\u6821\u51c6"
        ),
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert ranked.hits[0].chunk.chunk_id == vector_first.chunk_id
    assert ranked.decision_signals.lexical_evidence_strength == "none"
    assert ranked.decision_signals.weak_bigram_candidate_count == 1
    assert ranked.decision_signals.meaningful_lexical_evidence is False
    assert ranked.decision_signals.generic_single_weak_lexical_ood is False
    assert ranked.decision_signals.semantic_dense_certified is True
    assert ranked.decision_signals.semantic_only_ambiguous is False


@pytest.mark.parametrize(
    ("query", "content", "term"),
    (
        ("FastAPI", "Use `FastAPI` to expose the endpoint.", "fastapi"),
        ("`FastAPI`", "Use `FastAPI` to expose the endpoint.", "fastapi"),
        ("/v1/RAG", "The endpoint is `/v1/RAG`.", "/v1/rag"),
    ),
)
def test_complete_technical_materialized_match_is_meaningful_but_not_top1_guard(
    query,
    content,
    term,
):
    body_match = _ranking_chunk(
        "body-match",
        source_path="z-body.md",
        heading="General Notes",
        content=content,
    )
    vector_first = _ranking_chunk(
        "vector-first",
        source_path="a-vector.md",
        heading="Other Notes",
        content="Unrelated prose.",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(body_match, vector_first),
        materializations=(
            _ranking_materialization(body_match, terms={term: 1}, cosine=0.46),
            _ranking_materialization(vector_first, terms={"other": 1}, cosine=0.47),
        ),
        query=query,
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert ranked.hits[0].chunk.chunk_id == body_match.chunk_id
    assert ranked.decision_signals.top_candidate_complete_heading_match is False
    assert (
        ranked.decision_signals.top_candidate_complete_materialized_technical_match
        is True
    )
    assert ranked.decision_signals.meaningful_lexical_evidence is True
    assert ranked.decision_signals.lexical_evidence_strength == (
        "strong_materialized_technical"
    )
    assert ranked.decision_signals.lexical_top1_guard_applied is False
    assert ranked.decision_signals.trusted_lexical_route == (
        "materialized_technical_token"
    )


def test_aspect_coverage_requires_unique_aspect_specific_bm25_support():
    rag = _ranking_chunk("rag", source_path="a-rag.md", heading="RAG")
    common_only = _ranking_chunk(
        "common",
        source_path="b-common.md",
        heading="General",
    )
    fastapi = _ranking_chunk(
        "fastapi",
        source_path="c-fastapi.md",
        heading="FastAPI",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(rag, common_only, fastapi),
        materializations=(
            _ranking_materialization(rag, terms={"rag": 4}, cosine=0.95),
            _ranking_materialization(
                common_only,
                terms={"context": 4},
                cosine=0.90,
            ),
            _ranking_materialization(
                fastapi,
                terms={"fastapi": 4},
                cosine=0.80,
            ),
        ),
        query="RAG context \u4ee5\u53ca FastAPI context",
        query_vector=_ranking_vector(1.0),
        top_k=3,
    )

    assert [hit.chunk.chunk_id for hit in ranked.hits] == [
        rag.chunk_id,
        fastapi.chunk_id,
        common_only.chunk_id,
    ]
    assert ranked.decision_signals.selected_aspect_ids == (
        "aspect-1",
        "aspect-2",
    )
    assert ranked.decision_signals.aspect_coverage_selection_applied is True


@pytest.mark.parametrize("token", ("Embedding", "Prompt"))
def test_strong_leaf_heading_token_protects_historical_exact_term_at_top(token):
    target = _ranking_chunk(
        f"{token}-target",
        source_path="z-target.md",
        heading=f"{token} Guide",
    )
    raw_rrf_first = _ranking_chunk(
        f"{token}-raw-rrf-first",
        source_path="a-raw.md",
        heading="General Guide",
    )
    middle_one = _ranking_chunk(
        f"{token}-middle-one",
        source_path="b-middle.md",
    )
    middle_two = _ranking_chunk(
        f"{token}-middle-two",
        source_path="c-middle.md",
    )
    lower = token.casefold()
    ranked = hybrid_rank_with_signals(
        chunks=(target, raw_rrf_first, middle_one, middle_two),
        materializations=(
            _ranking_materialization(target, terms={lower: 3}, cosine=0.30),
            _ranking_materialization(
                raw_rrf_first,
                terms={lower: 1},
                cosine=0.98,
            ),
            _ranking_materialization(middle_one, terms={"other": 1}, cosine=0.90),
            _ranking_materialization(middle_two, terms={"other": 1}, cosine=0.80),
        ),
        query=token,
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert ranked.hits[0].chunk.chunk_id == target.chunk_id
    assert ranked.decision_signals.lexical_top1_guard_applied is True
    assert ranked.decision_signals.lexical_top1_guard_policy_id == (
        HYBRID_RETRIEVAL_CONFIG["lexical_ranking"]["strong_top1_protection"][
            "mode"
        ]
    )
    assert ranked.decision_signals.top_candidate_complete_heading_match is True
    assert ranked.decision_signals.meaningful_lexical_evidence is True


def test_strong_path_heading_match_requires_the_complete_path_token():
    path_heading = _ranking_chunk(
        "path-heading",
        source_path="path.md",
        heading="/v1/RAG",
    )

    assert knowledge_retrieval_service._technical_ascii_leaf_heading_match(
        "RAG", path_heading
    ) is False
    assert knowledge_retrieval_service._technical_ascii_leaf_heading_match(
        "/v1/RAG", path_heading
    ) is True


def test_compound_query_top_three_selects_new_aspect_coverage_before_raw_rrf():
    rag = _ranking_chunk("rag", source_path="a-rag.md", heading="RAG")
    generic = _ranking_chunk(
        "generic",
        source_path="b-generic.md",
        heading="General",
    )
    fastapi = _ranking_chunk(
        "fastapi",
        source_path="c-fastapi.md",
        heading="FastAPI",
    )
    markdown = _ranking_chunk(
        "markdown",
        source_path="d-markdown.md",
        heading="Markdown",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(rag, generic, fastapi, markdown),
        materializations=(
            _ranking_materialization(rag, terms={"rag": 4}, cosine=0.95),
            _ranking_materialization(
                generic,
                terms={"\u4ee5\u53ca": 3},
                cosine=0.90,
            ),
            _ranking_materialization(
                fastapi,
                terms={"fastapi": 2},
                cosine=0.80,
            ),
            _ranking_materialization(
                markdown,
                terms={"markdown": 1},
                cosine=0.70,
            ),
        ),
        query="RAG \u4ee5\u53ca Markdown \u518d\u5230 FastAPI",
        query_vector=_ranking_vector(1.0),
        top_k=3,
    )

    assert [hit.chunk.chunk_id for hit in ranked.hits] == [
        rag.chunk_id,
        fastapi.chunk_id,
        markdown.chunk_id,
    ]
    assert generic.chunk_id not in {hit.chunk.chunk_id for hit in ranked.hits}
    assert ranked.decision_signals.query_aspect_count == 3
    assert ranked.decision_signals.selected_aspect_ids == (
        "aspect-1",
        "aspect-2",
        "aspect-3",
    )
    assert ranked.decision_signals.aspect_coverage_selection_applied is True


def test_noncompound_query_preserves_raw_rrf_order_without_coverage_selection():
    first = _ranking_chunk("first", source_path="first.md")
    second = _ranking_chunk("second", source_path="second.md")
    ranked = hybrid_rank_with_signals(
        chunks=(first, second),
        materializations=(
            _ranking_materialization(first, terms={"needle": 2}, cosine=0.30),
            _ranking_materialization(second, terms={"needle": 1}, cosine=0.90),
        ),
        query="needle",
        query_vector=_ranking_vector(1.0),
        top_k=2,
    )

    assert [hit.chunk.chunk_id for hit in ranked.hits] == [
        first.chunk_id,
        second.chunk_id,
    ]
    assert ranked.decision_signals.query_aspect_count == 0
    assert ranked.decision_signals.aspect_coverage_selection_applied is False


@pytest.mark.parametrize("query", ("PROMPT context", "`Prompt` context"))
def test_ascii_leaf_heading_anchor_supports_plain_and_backtick_query(query):
    anchor = _ranking_chunk(
        "anchor",
        source_path="z-anchor.md",
        heading="Prompt Guide",
        heading_path=["RAG", "Prompt Guide"],
    )
    distractor = _ranking_chunk(
        "distractor",
        source_path="a-distractor.md",
        heading="Context Guide",
        heading_path=["RAG", "Context Guide"],
    )
    ranked = hybrid_rank_with_signals(
        chunks=(anchor, distractor),
        materializations=(
            _ranking_materialization(
                anchor,
                terms={"prompt": 3},
                cosine=0.46,
            ),
            _ranking_materialization(
                distractor,
                terms={"context": 1},
                cosine=0.47,
            ),
        ),
        query=query,
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert [hit.chunk.chunk_id for hit in ranked.hits] == [anchor.chunk_id]
    assert ranked.decision_signals.vector_candidate_count == 2
    assert ranked.decision_signals.vector_below_minimum is True
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 2
    assert (
        ranked.decision_signals.top_candidate_ascii_leaf_heading_anchor
        is True
    )
    assert ranked.decision_signals.trusted_lexical_support is True
    assert (
        ranked.decision_signals.trusted_lexical_route
        == "ascii_leaf_heading_anchor"
    )


def test_ascii_anchor_does_not_read_parent_heading_or_override_raw_bm25():
    parent_only = _ranking_chunk(
        "parent-only",
        source_path="a-parent.md",
        heading="Leaf Alpha",
        heading_path=["Prompt Parent", "Leaf Alpha"],
    )
    raw_bm25_first = _ranking_chunk(
        "raw-bm25-first",
        source_path="z-raw.md",
        heading="Other Leaf",
        heading_path=["Other Parent", "Other Leaf"],
    )
    ranked = hybrid_rank_with_signals(
        chunks=(parent_only, raw_bm25_first),
        materializations=(
            _ranking_materialization(
                parent_only,
                terms={"prompt": 1, "padding": 9},
                cosine=0.2,
            ),
            _ranking_materialization(
                raw_bm25_first,
                terms={"prompt": 3},
                cosine=0.47,
            ),
        ),
        query="Prompt",
        query_vector=_ranking_vector(1.0),
        top_k=2,
    )

    by_chunk = {hit.chunk.chunk_id: hit for hit in ranked.hits}
    assert by_chunk[raw_bm25_first.chunk_id].keyword_rank == 1
    assert by_chunk[parent_only.chunk_id].keyword_rank == 2
    assert ranked.hits[0].chunk.chunk_id == raw_bm25_first.chunk_id
    assert (
        ranked.decision_signals.top_candidate_ascii_leaf_heading_anchor
        is False
    )


def test_trusted_lexical_route_boundaries_are_exact():
    policy = LEGACY_HYBRID_RETRIEVAL_CONFIG_V1["confidence"][
        "trusted_lexical_support"
    ]
    common = {
        "vector_below_minimum": True,
        "has_required_points": False,
        "top_keyword_rank": 1,
        "top_keyword_score": 1e-12,
        "top_vector_rank": 2,
        "top_vector_score": 0.1,
        "top_ascii_leaf_heading_anchor": True,
        "policy": policy,
    }
    assert (
        knowledge_retrieval_service._trusted_lexical_route(**common)
        == "ascii_leaf_heading_anchor"
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**common, "top_keyword_score": 0.0}
        )
        is None
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**common, "top_keyword_rank": 2}
        )
        is None
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**common, "top_vector_rank": 3}
        )
        is None
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**common, "has_required_points": True}
        )
        is None
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**common, "vector_below_minimum": False}
        )
        is None
    )

    dual = {
        **common,
        "top_keyword_rank": 2,
        "top_keyword_score": 0.5,
        "top_vector_rank": 2,
        "top_vector_score": 0.45,
        "top_ascii_leaf_heading_anchor": False,
    }
    assert (
        knowledge_retrieval_service._trusted_lexical_route(**dual)
        == "dual_route_near_floor"
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**dual, "top_keyword_score": 0.499999}
        )
        is None
    )
    assert (
        knowledge_retrieval_service._trusted_lexical_route(
            **{**dual, "top_vector_score": 0.449999}
        )
        is None
    )


@pytest.mark.parametrize(
    ("tags", "trusted", "route"),
    (
        ((), True, "dual_route_near_floor"),
        (("required point",), False, None),
    ),
)
def test_dual_route_uses_full_candidate_ranks_before_top_k_and_required_points(
    tags,
    trusted,
    route,
):
    lexical = _ranking_chunk(
        "lexical",
        source_path="lexical.md",
        heading="Relevant Leaf",
    )
    vector_first = _ranking_chunk(
        "vector-first",
        source_path="vector.md",
        heading="Other Leaf",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(lexical, vector_first),
        materializations=(
            _ranking_materialization(
                lexical,
                terms={"needle": 1},
                cosine=0.45,
            ),
            _ranking_materialization(
                vector_first,
                terms={"other": 1},
                cosine=0.46,
            ),
        ),
        query="needle",
        tags=tags,
        query_vector=_ranking_vector(1.0),
        top_k=1,
        config=LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
    )

    assert len(ranked.hits) == 1
    assert ranked.hits[0].chunk.chunk_id == lexical.chunk_id
    assert ranked.decision_signals.vector_candidate_count == 2
    assert ranked.decision_signals.vector_below_minimum is True
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 2
    assert ranked.decision_signals.top_candidate_keyword_score == pytest.approx(
        math.log(2.0),
        rel=0.0,
        abs=1e-15,
    )
    assert (
        ranked.decision_signals.top_candidate_keyword_score
        != ranked.hits[0].keyword_score
    )
    assert ranked.decision_signals.top_candidate_vector_score == pytest.approx(
        0.45,
        rel=0.0,
        abs=1e-15,
    )
    assert (
        ranked.decision_signals.top_candidate_ascii_leaf_heading_anchor
        is False
    )
    assert ranked.decision_signals.trusted_lexical_support is trusted
    assert ranked.decision_signals.trusted_lexical_route == route


@pytest.mark.parametrize(
    ("cosine", "below"),
    ((0.474999, True), (0.475, False)),
)
def test_vector_floor_signal_preserves_frozen_boundary(cosine, below):
    chunk = _ranking_chunk("floor", source_path="floor.md")
    ranked = hybrid_rank_with_signals(
        chunks=(chunk,),
        materializations=(
            _ranking_materialization(
                chunk,
                terms={"other": 1},
                cosine=cosine,
            ),
        ),
        query="unmatched",
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert ranked.decision_signals.vector_below_minimum is below
    assert ranked.decision_signals.top_candidate_keyword_score is None
    assert ranked.decision_signals.top_candidate_vector_score == pytest.approx(
        cosine,
        rel=0.0,
        abs=1e-15,
    )
    assert ranked.decision_signals.trusted_lexical_support is False
    assert ranked.decision_signals.trusted_lexical_route is None


def test_high_confidence_candidate_never_marks_trusted_lexical_exception():
    lexical = _ranking_chunk(
        "high-confidence-lexical",
        source_path="high-confidence-lexical.md",
        heading="Relevant Leaf",
    )
    vector_first = _ranking_chunk(
        "high-confidence-vector",
        source_path="high-confidence-vector.md",
        heading="Other Leaf",
    )
    ranked = hybrid_rank_with_signals(
        chunks=(lexical, vector_first),
        materializations=(
            _ranking_materialization(
                lexical,
                terms={"needle": 1},
                cosine=0.5,
            ),
            _ranking_materialization(
                vector_first,
                terms={"other": 1},
                cosine=0.51,
            ),
        ),
        query="needle",
        query_vector=_ranking_vector(1.0),
        top_k=1,
    )

    assert ranked.hits[0].chunk.chunk_id == lexical.chunk_id
    assert ranked.decision_signals.top_candidate_keyword_rank == 1
    assert ranked.decision_signals.top_candidate_vector_rank == 2
    assert ranked.decision_signals.vector_below_minimum is False
    assert ranked.decision_signals.trusted_lexical_support is False
    assert ranked.decision_signals.trusted_lexical_route is None


def test_raw_rrf_exact_tie_prefers_keyword_rank_before_vector_and_locator():
    keyword_first = _ranking_chunk("keyword-first", source_path="z-last.md")
    vector_first = _ranking_chunk("vector-first", source_path="a-first.md")
    materializations = (
        _ranking_materialization(
            keyword_first,
            terms={"needle": 2},
            cosine=0.8,
        ),
        _ranking_materialization(
            vector_first,
            terms={"needle": 1, "other": 1},
            cosine=0.9,
        ),
    )

    for chunks, rows in (
        ((keyword_first, vector_first), materializations),
        (
            (vector_first, keyword_first),
            tuple(reversed(materializations)),
        ),
    ):
        hits = hybrid_rank(
            chunks=chunks,
            materializations=rows,
            query="needle",
            query_vector=_ranking_vector(1.0),
            top_k=2,
        )

        assert [hit.chunk.chunk_id for hit in hits] == [
            keyword_first.chunk_id,
            vector_first.chunk_id,
        ]
        assert hits[0].rrf_score == hits[1].rrf_score
        assert hits[0].keyword_rank == 1
        assert hits[0].vector_rank == 2
        assert hits[1].keyword_rank == 2
        assert hits[1].vector_rank == 1
        assert hits[0].vector_score < hits[1].vector_score


def test_non_tied_rrf_score_remains_ahead_of_higher_vector_score():
    fused_first = _ranking_chunk("fused-first", source_path="z-last.md")
    vector_only = _ranking_chunk("vector-only", source_path="a-first.md")
    hits = hybrid_rank(
        chunks=(fused_first, vector_only),
        materializations=(
            _ranking_materialization(
                fused_first,
                terms={"needle": 1},
                cosine=0.2,
            ),
            _ranking_materialization(
                vector_only,
                terms={"other": 1},
                cosine=0.9,
            ),
        ),
        query="needle",
        query_vector=_ranking_vector(1.0),
        top_k=2,
    )

    assert hits[0].chunk.chunk_id == fused_first.chunk_id
    assert hits[0].rrf_score > hits[1].rrf_score
    assert hits[0].vector_score < hits[1].vector_score


def test_empty_keyword_rank_uses_canonical_locator_for_stable_vector_order():
    canonical_first = _ranking_chunk(
        "z-identity",
        source_path="a-canonical-source.md",
    )
    identity_first = _ranking_chunk(
        "a-identity",
        source_path="z-canonical-source.md",
    )
    materializations = (
        _ranking_materialization(
            canonical_first,
            terms={"other": 1},
            cosine=0.8,
        ),
        _ranking_materialization(
            identity_first,
            terms={"other": 1},
            cosine=0.8,
        ),
    )

    for chunks, rows in (
        ((canonical_first, identity_first), materializations),
        (
            (identity_first, canonical_first),
            tuple(reversed(materializations)),
        ),
    ):
        hits = hybrid_rank(
            chunks=chunks,
            materializations=rows,
            query="needle",
            query_vector=_ranking_vector(1.0),
            top_k=2,
        )

        assert [hit.chunk.chunk_id for hit in hits] == [
            canonical_first.chunk_id,
            identity_first.chunk_id,
        ]
        assert [hit.keyword_rank for hit in hits] == [None, None]
        assert [hit.vector_rank for hit in hits] == [1, 2]
        assert hits[0].vector_score == pytest.approx(0.8)
        assert hits[1].vector_score == pytest.approx(0.8)


def test_raw_rrf_difference_wins_when_persisted_scores_round_to_same_value():
    count = 100
    chunks = [
        _ranking_chunk(
            f"rank-{rank:03d}",
            source_path=f"rank-{rank:03d}.md",
        )
        for rank in range(1, count + 1)
    ]
    vector_rank_by_keyword_rank = {
        rank: rank for rank in range(1, count + 1)
    }
    vector_rank_by_keyword_rank[71] = 95
    vector_rank_by_keyword_rank[95] = 71
    vector_rank_by_keyword_rank[74] = 91
    vector_rank_by_keyword_rank[91] = 74
    materializations = []
    for keyword_rank, chunk in enumerate(chunks, start=1):
        needle_frequency = count - keyword_rank + 1
        terms = {"needle": needle_frequency}
        if keyword_rank > 1:
            terms["other"] = keyword_rank - 1
        vector_rank = vector_rank_by_keyword_rank[keyword_rank]
        cosine = 1.0 - vector_rank / (count + 1)
        materializations.append(
            _ranking_materialization(
                chunk,
                terms=terms,
                cosine=cosine,
            )
        )

    hits = hybrid_rank(
        chunks=chunks,
        materializations=materializations,
        query="needle",
        query_vector=_ranking_vector(1.0),
        top_k=count,
    )
    by_keyword_rank = {hit.keyword_rank: hit for hit in hits}
    lower_raw = by_keyword_rank[71]
    higher_raw = by_keyword_rank[74]
    lower_raw_score = 1.0 / (60 + 71) + 1.0 / (60 + 95)
    higher_raw_score = 1.0 / (60 + 74) + 1.0 / (60 + 91)

    assert lower_raw.vector_rank == 95
    assert higher_raw.vector_rank == 91
    assert higher_raw_score > lower_raw_score
    assert round(higher_raw_score, 8) == round(lower_raw_score, 8)
    assert higher_raw.rrf_score == lower_raw.rrf_score
    assert higher_raw.final_rank < lower_raw.final_rank


def test_non_tied_rrf_is_not_overridden_by_better_keyword_tie_break():
    raw_first = _ranking_chunk(
        "raw-first",
        source_path="z-canonical-source.md",
    )
    keyword_first = _ranking_chunk(
        "keyword-first",
        source_path="a-canonical-source.md",
    )
    third = _ranking_chunk("third", source_path="m-canonical-source.md")
    hits = hybrid_rank(
        chunks=(raw_first, keyword_first, third),
        materializations=(
            _ranking_materialization(
                raw_first,
                terms={"needle": 2, "other": 1},
                cosine=0.9,
            ),
            _ranking_materialization(
                keyword_first,
                terms={"needle": 3},
                cosine=0.1,
            ),
            _ranking_materialization(
                third,
                terms={"needle": 1, "other": 2},
                cosine=0.5,
            ),
        ),
        query="needle",
        query_vector=_ranking_vector(1.0),
        top_k=3,
    )

    assert hits[0].chunk.chunk_id == raw_first.chunk_id
    assert hits[0].keyword_rank == 2
    assert hits[0].vector_rank == 1
    assert hits[1].chunk.chunk_id == keyword_first.chunk_id
    assert hits[1].keyword_rank == 1
    assert hits[1].vector_rank == 3
    assert hits[0].rrf_score > hits[1].rrf_score


def test_formal_hybrid_index_records_and_allows_only_pinned_local_provenance(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        provider = PinnedLocalSignatureEmbedding()
        built = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="formal-pinned-local-bge",
        )
        assert lifecycle.validate_index(built.index_version_id).valid
        activated = lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=built.index_version_id,
            expected_revision=0,
            runtime_signature={
                "embedding": dict(provider.signature),
                "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        index = db.get(IndexVersion, activated.index_version_id)
        assert index.execution_mode == "real_provider"
        assert index.provider_role == "embedding"
        assert index.embedding_signature["mode"] == "local"
        assert index.embedding_signature["device"] == "cpu"

        unpinned = DeterministicEmbedding()
        rejected = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=unpinned,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="formal-unpinned-embedding",
        )
        assert lifecycle.validate_index(rejected.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_index_provenance_forbidden",
        ):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=rejected.index_version_id,
                expected_revision=activated.revision,
                runtime_signature={
                    "embedding": dict(unpinned.signature),
                    "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
                },
            )

        disguised_offline = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            embedding_provider=unpinned,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="formal-unpinned-disguised-offline",
        )
        assert lifecycle.validate_index(
            disguised_offline.index_version_id
        ).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_index_provenance_forbidden",
        ):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=disguised_offline.index_version_id,
                expected_revision=activated.revision,
                runtime_signature={
                    "embedding": dict(unpinned.signature),
                    "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
                },
            )


def test_formal_hybrid_rejects_retrieval_config_drift(session_factory):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        provider = PinnedLocalSignatureEmbedding()
        drifted_config = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
        drifted_config["confidence"]["minimum"] = 0.45
        with pytest.raises(EmbeddingError, match="retrieval_config_invalid"):
            lifecycle.build_index(
                bootstrap.knowledge_base_id,
                execution_mode="real_provider",
                provider_role="embedding",
                embedding_provider=provider,
                retrieval_config=drifted_config,
                build_request_key="formal-drift-retrieval-confidence",
            )


@pytest.mark.parametrize(
    ("field", "drifted_value"),
    (
        ("pooling", "mean"),
        ("normalization", "none"),
        ("query_instruction", ""),
        ("document_serialization_version", "eduagent-bge-document-v1"),
        ("query_code_token_emphasis", "code-emphasis-v2"),
        ("weights_bytes", 95827647),
        ("snapshot_file_count", 8),
        ("dependency_version_policy", "unlocked"),
    ),
)
def test_formal_hybrid_rejects_each_semantic_signature_drift(
    session_factory,
    field,
    drifted_value,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        provider = PinnedLocalSignatureEmbedding(
            signature_overrides={field: drifted_value}
        )
        built = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key=f"formal-drift-{field}",
        )
        assert lifecycle.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_index_provenance_forbidden",
        ):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=0,
                runtime_signature={
                    "embedding": dict(provider.signature),
                    "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
                },
            )


def test_local_bge_snapshot_validation_checks_every_frozen_file(
    tmp_path,
    monkeypatch,
):
    snapshot = tmp_path / BGE_MODEL_REVISION
    snapshot.mkdir()
    frozen = {
        "config.json": b'{"model_type":"bert"}',
        "model.safetensors": b"test-only-weights",
        "tokenizer.json": b'{"version":"1.0"}',
    }
    for name, content in frozen.items():
        (snapshot / name).write_bytes(content)
    frozen_manifest = {
        name: (len(content), hashlib.sha256(content).hexdigest())
        for name, content in frozen.items()
    }
    monkeypatch.setattr(
        knowledge_retrieval_service,
        "_BGE_SNAPSHOT_FILES",
        frozen_manifest,
    )
    monkeypatch.setattr(
        knowledge_retrieval_service,
        "BGE_SNAPSHOT_MANIFEST_SHA256",
        knowledge_retrieval_service._snapshot_manifest_sha256(
            frozen_manifest
        ),
    )
    provider = LocalBgeEmbeddingProvider(snapshot)
    provider._validate_local_snapshot()

    with monkeypatch.context() as drift:
        drift.setitem(
            knowledge_retrieval_service._BGE_SNAPSHOT_FILES,
            "unfrozen.json",
            (2, hashlib.sha256(b"{}").hexdigest()),
        )
        with pytest.raises(
            EmbeddingError,
            match="embedding_model_snapshot_manifest_mismatch",
        ):
            provider._validate_local_snapshot()

    (snapshot / "tokenizer.json").write_bytes(b'{"version":"tampered"}')
    with pytest.raises(
        EmbeddingError,
        match="embedding_model_snapshot_(size|hash)_mismatch",
    ):
        provider._validate_local_snapshot()


def test_local_bge_signature_binds_all_frozen_preprocessing_inputs(
    tmp_path,
    monkeypatch,
):
    locked = knowledge_retrieval_service.BGE_LOCKED_DEPENDENCIES

    def installed_version(distribution):
        version = locked[distribution]
        return f"{version}+cu126" if distribution == "torch" else version

    monkeypatch.setattr(
        knowledge_retrieval_service.importlib_metadata,
        "version",
        installed_version,
    )
    provider = LocalBgeEmbeddingProvider(tmp_path)
    signature = dict(provider.signature)

    assert signature["max_length"] == knowledge_retrieval_service.BGE_MAX_LENGTH
    assert signature["document_serialization_version"] == (
        knowledge_retrieval_service.BGE_DOCUMENT_SERIALIZATION_VERSION
    )
    assert signature["query_serialization_version"] == (
        knowledge_retrieval_service.BGE_QUERY_SERIALIZATION_VERSION
    )
    assert signature["query_code_token_emphasis"] == (
        knowledge_retrieval_service.BGE_CODE_TOKEN_EMPHASIS_POLICY
    )
    assert signature["vector_score_space"] == (
        knowledge_retrieval_service.VECTOR_SCORE_SPACE
    )
    assert signature["vector_representation"] == (
        knowledge_retrieval_service.VECTOR_REPRESENTATION
    )
    assert signature["vector_representation_sha256"] == hashlib.sha256(
        json.dumps(
            knowledge_retrieval_service.VECTOR_REPRESENTATION,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    assert signature["snapshot_manifest_sha256"] == (
        knowledge_retrieval_service._snapshot_manifest_sha256(
            knowledge_retrieval_service._BGE_SNAPSHOT_FILES
        )
    )
    assert signature["snapshot_file_count"] == len(
        knowledge_retrieval_service._BGE_SNAPSHOT_FILES
    )
    assert signature["dependencies"] == locked
    assert (
        signature["dependency_version_policy"]
        == "exact-public-version-local-build-suffix-allowed"
    )

    drift_cases = (
        ("BGE_MAX_LENGTH", 256),
        ("BGE_DOCUMENT_SERIALIZATION_VERSION", "document-v2"),
        ("BGE_QUERY_SERIALIZATION_VERSION", "query-v2"),
        ("BGE_CODE_TOKEN_EMPHASIS_POLICY", "code-emphasis-v2"),
    )
    for name, value in drift_cases:
        with monkeypatch.context() as drift:
            drift.setattr(knowledge_retrieval_service, name, value)
            assert dict(provider.signature) != signature


def test_document_serialization_v3_uses_v2_canonical_lexical_field_view():
    chunk = _ranking_chunk(
        "serialization",
        source_path="serialization.md",
        heading="Prompt 组装",
        heading_path=["RAG pipeline", "Prompt 组装"],
        content="Use retrieved context to assemble the final prompt.",
    )

    class CapturingEmbedding:
        def __init__(self):
            self.documents = []

        @property
        def signature(self):
            return {
                "contract_version": EMBEDDING_SIGNATURE_CONTRACT_VERSION,
                "provider_role": "embedding",
                "dimensions": 512,
            }

        def embed_documents(self, texts):
            self.documents = list(texts)
            return [tuple([1.0] + [0.0] * 511) for _text in texts]

    provider = CapturingEmbedding()
    legacy_lexical_text = knowledge_retrieval_service.embedding_text(chunk)
    lexical_text = knowledge_retrieval_service.lexical_materialization_text(
        chunk
    )
    serialized = knowledge_retrieval_service.serialize_embedding_document(
        chunk
    )
    rows = knowledge_retrieval_service.materialize_chunks(
        chunks=(chunk,),
        provider=provider,
    )

    assert (
        knowledge_retrieval_service.BGE_DOCUMENT_SERIALIZATION_VERSION
        == "eduagent-bge-document-v3"
    )
    assert serialized == "\n".join(
        ("Prompt 组装", chunk.content)
    )
    assert provider.documents == [serialized]
    assert provider.documents == [lexical_text]
    assert legacy_lexical_text != lexical_text
    expected_frequencies = dict(
        sorted(
            Counter(
                knowledge_retrieval_service.tokenize_retrieval_text(
                    lexical_text
                )
            ).items()
        )
    )
    assert rows[0].term_frequencies == expected_frequencies
    assert rows[0].document_length == len(
        knowledge_retrieval_service.tokenize_retrieval_text(lexical_text)
    )
    assert json.dumps(
        rows[0].term_frequencies,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8") == json.dumps(
        expected_frequencies,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def test_retrieval_anchor_components_freeze_query_and_document_boundaries():
    query = (
        "POST /ask CONNECT DELETE GET HEAD OPTIONS PATCH PUT TRACE "
        "Prompt.context RAG rag RAG BM25 answer context evidence handler "
        "question response retrieval prompt"
    )

    assert knowledge_retrieval_service.retrieval_anchor_components(
        query,
        source="query",
    ) == (
        "prompt.context",
        "rag",
        "rag",
        "bm25",
    )
    assert knowledge_retrieval_service.retrieval_anchor_components(
        "POST Prompt.context prompt RAG RAG ._+",
        source="document",
    ) == (
        "prompt.context",
        "prompt",
        "rag",
        "rag",
    )
    assert knowledge_retrieval_service.retrieval_anchor_components(
        "post /ask answer context evidence handler question response retrieval",
        source="query",
    ) == ()
    with pytest.raises(
        EmbeddingError,
        match="embedding_anchor_source_invalid",
    ):
        knowledge_retrieval_service.retrieval_anchor_components(
            "RAG",
            source="label",
        )


def test_retrieval_anchor_path_exclusion_uses_exact_spans():
    assert knowledge_retrieval_service.retrieval_anchor_components(
        "(`/FastAPI`) `/v1/RAG` /RAG 与 RAG 原理 FastAPI",
        source="query",
    ) == ("rag", "fastapi")


def test_retrieval_anchor_vector_has_frozen_sha_golden_and_collision_rules():
    rag_digest = hashlib.sha256(
        b"eduagent-retrieval-anchor-feature-v1\0rag"
    ).digest()
    prompt_digest = hashlib.sha256(
        b"eduagent-retrieval-anchor-feature-v1\0prompt.context"
    ).digest()
    assert rag_digest.hex() == (
        "352bf8a20c566b767c91e7917734b05e62fcad5fec3a7fab5cd8c9a951b23a64"
    )
    assert int.from_bytes(rag_digest[:4], "big") % 512 == 162
    assert rag_digest[4] & 1 == 0
    assert int.from_bytes(prompt_digest[:4], "big") % 512 == 384
    assert prompt_digest[4] & 1 == 1

    combined = knowledge_retrieval_service.retrieval_anchor_vector(
        ("rag", "prompt.context")
    )
    expected = knowledge_retrieval_service._float32(1.0 / math.sqrt(2.0))
    assert combined[162] == -expected
    assert combined[384] == expected
    assert math.sqrt(sum(value * value for value in combined)) == pytest.approx(
        1.0
    )
    assert all(
        struct.unpack("<f", struct.pack("<f", value))[0] == value
        for value in combined
    )

    duplicate = knowledge_retrieval_service.retrieval_anchor_vector(
        ("rag", "rag")
    )
    assert duplicate[162] == -1.0
    assert sum(value != 0.0 for value in duplicate) == 1
    assert not any(
        knowledge_retrieval_service.retrieval_anchor_vector(())
    )
    # These frozen components collide at index 328 with opposite signs.
    assert not any(
        knowledge_retrieval_service.retrieval_anchor_vector(
            ("token26", "token36")
        )
    )


def test_retrieval_vector_composition_is_float32_weighted_then_l2():
    base = [0.0] * 512
    base[0] = 1.0
    composed = knowledge_retrieval_service.compose_retrieval_vector(
        base,
        ("rag",),
    )
    magnitude = math.sqrt(1.0 + 0.25**2)
    assert composed[0] == knowledge_retrieval_service._float32(
        1.0 / magnitude
    )
    assert composed[162] == knowledge_retrieval_service._float32(
        -0.25 / magnitude
    )
    assert math.sqrt(sum(value * value for value in composed)) == pytest.approx(
        1.0
    )
    assert all(
        struct.unpack("<f", struct.pack("<f", value))[0] == value
        for value in composed
    )
    assert knowledge_retrieval_service.compose_retrieval_vector(
        base,
        (),
    ) == tuple(base)

def test_local_bge_composes_document_and_query_exactly_once(
    tmp_path,
    monkeypatch,
):
    provider = LocalBgeEmbeddingProvider(tmp_path)
    base = [1.0] + [0.0] * 511
    captured = []

    def fake_embed(texts):
        captured.append(list(texts))
        return [list(base) for _text in texts]

    monkeypatch.setattr(provider, "_embed", fake_embed)
    expected_once = knowledge_retrieval_service.compose_retrieval_vector(
        base,
        ("rag",),
    )
    expected_twice = knowledge_retrieval_service.compose_retrieval_vector(
        expected_once,
        ("rag",),
    )

    assert provider.embed_documents(["RAG\nbody"]) == [list(expected_once)]
    assert provider.embed_query("RAG") == list(expected_once)
    assert expected_once != expected_twice
    assert captured == [
        ["RAG\nbody"],
        [knowledge_retrieval_service.BGE_QUERY_INSTRUCTION + "RAG"],
    ]


def test_inline_code_query_preprocessing_is_literal_only_and_deterministic(
    tmp_path,
    monkeypatch,
):
    query = "`Embedding` 与 `vector store` 配合时依据什么找到相近内容？"
    tokens = knowledge_retrieval_service.tokenize_retrieval_query(query)

    assert (
        knowledge_retrieval_service.BGE_QUERY_SERIALIZATION_VERSION
        == "eduagent-bge-query-v2"
    )
    assert "embedding" in tokens
    assert "vector" in tokens
    assert "store" in tokens
    assert "依据" not in tokens
    assert "内容" not in tokens
    assert knowledge_retrieval_service.serialize_embedding_query(query) == (
        "Embedding vector store Embedding vector store " + query
    )
    plain = "怎样按照含义接近程度找到对应内容？"
    assert knowledge_retrieval_service.serialize_embedding_query(plain) == plain
    assert (
        knowledge_retrieval_service.tokenize_retrieval_query(plain)
        == knowledge_retrieval_service.tokenize_retrieval_text(plain)
    )

    captured = []
    provider = LocalBgeEmbeddingProvider(tmp_path)
    base_vector = [1.0] + [0.0] * 511
    monkeypatch.setattr(
        provider,
        "_embed",
        lambda texts: captured.append(list(texts)) or [base_vector],
    )
    expected = knowledge_retrieval_service.compose_retrieval_vector(
        base_vector,
        knowledge_retrieval_service.retrieval_anchor_components(
            query,
            source="query",
        ),
    )
    assert provider.embed_query(query) == list(expected)
    assert captured == [[
        knowledge_retrieval_service.BGE_QUERY_INSTRUCTION
        + "Embedding vector store Embedding vector store "
        + query
    ]]


def test_local_bge_dependency_public_version_drift_fails_before_load_or_build(
    tmp_path,
    monkeypatch,
    session_factory,
):
    locked = knowledge_retrieval_service.BGE_LOCKED_DEPENDENCIES

    def installed_version(distribution):
        version = locked[distribution]
        return f"{version}+cu126" if distribution == "torch" else version

    monkeypatch.setattr(
        knowledge_retrieval_service.importlib_metadata,
        "version",
        installed_version,
    )
    provider = LocalBgeEmbeddingProvider(tmp_path)
    assert provider.signature["dependencies"]["torch"] == "2.9.1"

    def drifted_version(distribution):
        if distribution == "transformers":
            return "4.57.4"
        return installed_version(distribution)

    monkeypatch.setattr(
        knowledge_retrieval_service.importlib_metadata,
        "version",
        drifted_version,
    )
    with pytest.raises(
        EmbeddingError,
        match="embedding_dependency_version_mismatch",
    ):
        _ = provider.signature

    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        with pytest.raises(
            EmbeddingError,
            match="embedding_dependency_version_mismatch",
        ):
            lifecycle.build_index(
                bootstrap.knowledge_base_id,
                embedding_provider=provider,
                retrieval_config=HYBRID_RETRIEVAL_CONFIG,
                build_request_key="dependency-drift",
            )

    provider._tokenizer = object()
    provider._model = object()
    with pytest.raises(
        EmbeddingError,
        match="embedding_dependency_version_mismatch",
    ):
        provider._load()


def test_hybrid_build_materializes_valid_vectors_and_tamper_fails_closed(
    session_factory,
):
    with session_factory() as db:
        lifecycle, _bootstrap, built, _authority, _provider = _hybrid_authority(db)
        rows = list(
            db.scalars(
                select(IndexChunkMaterialization).where(
                    IndexChunkMaterialization.index_version_id
                    == built.index_version_id
                )
            )
        )
        assert len(rows) == 5
        assert all(row.embedding_dimensions == 512 for row in rows)
        assert all(len(row.embedding_vector) == 2048 for row in rows)
        tampered = bytearray(rows[0].embedding_vector)
        tampered[0] ^= 1
        db.execute(
            text(
                "UPDATE index_chunk_materialization "
                "SET embedding_vector = :vector WHERE id = :row_id"
            ),
            {"vector": bytes(tampered), "row_id": rows[0].id},
        )
        db.expire_all()
        result = lifecycle.validate_index(built.index_version_id)
        assert result.valid is False
        assert result.failure_code in {
            "index_materialization_vector_invalid",
            "index_materialization_hash_mismatch",
        }


def test_build_failure_never_activates_and_hybrid_activation_requires_runtime(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(
            KNOWLEDGE_ROOT,
            data_scope="test",
        )
        provider = DeterministicEmbedding(fail_documents=True)
        failed = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="mock",
            provider_role="embedding",
            embedding_provider=provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="failed-hybrid",
        )
        assert failed.status == "failed"
        with pytest.raises(KnowledgeLifecycleError):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=failed.index_version_id,
                expected_revision=0,
                data_scope="test",
                runtime_signature={
                    "embedding": dict(provider.signature),
                    "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
                },
            )

        good = DeterministicEmbedding()
        built = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="mock",
            provider_role="embedding",
            embedding_provider=good,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="good-hybrid",
        )
        assert lifecycle.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="runtime_embedding_signature_mismatch",
        ):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=0,
                data_scope="test",
            )


def test_keyword_to_hybrid_to_keyword_rollback_keeps_cas_history(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(
            KNOWLEDGE_ROOT,
            data_scope="test",
        )
        keyword = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
        )
        assert lifecycle.validate_index(keyword.index_version_id).valid
        first = lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=keyword.index_version_id,
            expected_revision=0,
            data_scope="test",
        )
        provider = DeterministicEmbedding()
        hybrid = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="mock",
            provider_role="embedding",
            embedding_provider=provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="hybrid-candidate",
        )
        assert lifecycle.validate_index(hybrid.index_version_id).valid
        second = lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=hybrid.index_version_id,
            expected_revision=first.revision,
            data_scope="test",
            runtime_signature={
                "embedding": dict(provider.signature),
                "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        rolled_back = lifecycle.rollback_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            target_index_version_id=keyword.index_version_id,
            expected_revision=second.revision,
            data_scope="test",
        )
        assert rolled_back.index_version_id == keyword.index_version_id
        assert rolled_back.revision == 3


def test_vector_representation_drift_forces_rebuild_and_cas_activation(
    session_factory,
):
    class LegacyRepresentationEmbedding(PinnedLocalSignatureEmbedding):
        @property
        def signature(self):
            signature = dict(super().signature)
            signature.pop("vector_score_space")
            signature.pop("vector_representation")
            signature.pop("vector_representation_sha256")
            signature["document_serialization_version"] = (
                "eduagent-bge-document-v2"
            )
            return signature

    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(
            KNOWLEDGE_ROOT,
            data_scope="test",
        )
        old_provider = LegacyRepresentationEmbedding()
        current_provider = PinnedLocalSignatureEmbedding()
        with pytest.raises(
            EmbeddingError,
            match="embedding_retrieval_representation_mismatch",
        ):
            lifecycle.build_index(
                bootstrap.knowledge_base_id,
                data_scope="test",
                execution_mode="real_provider",
                provider_role="embedding",
                embedding_provider=old_provider,
                retrieval_config=HYBRID_RETRIEVAL_CONFIG,
                build_request_key="legacy-representation-rejected",
            )

        old_provider = PinnedLocalSignatureEmbedding(
            signature_overrides={
                "document_serialization_version": (
                    "eduagent-bge-document-v2"
                )
            }
        )
        old = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=old_provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="old-document-serialization",
        )
        current = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=current_provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="current-document-serialization",
        )
        assert lifecycle.validate_index(old.index_version_id).valid
        assert lifecycle.validate_index(current.index_version_id).valid
        old_index = db.get(IndexVersion, old.index_version_id)
        current_index = db.get(IndexVersion, current.index_version_id)
        assert old_index.signature_sha256 != current_index.signature_sha256
        assert old_index.version_key != current_index.version_key

        activated_old = lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=old.index_version_id,
            expected_revision=0,
            data_scope="test",
            runtime_signature={
                "embedding": dict(old_provider.signature),
                "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        drifted = lifecycle.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            runtime_signature={
                "embedding": dict(current_provider.signature),
                "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        assert drifted.usable is False
        assert "runtime_embedding_signature_mismatch" in drifted.reasons
        assert "index_needs_reindex" in drifted.reasons

        with pytest.raises(KnowledgeIndexCASConflict):
            lifecycle.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=current.index_version_id,
                expected_revision=0,
                data_scope="test",
                runtime_signature={
                    "embedding": dict(current_provider.signature),
                    "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
                },
            )
        activated_current = lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=current.index_version_id,
            expected_revision=activated_old.revision,
            data_scope="test",
            runtime_signature={
                "embedding": dict(current_provider.signature),
                "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        assert activated_current.index_version_id == current.index_version_id
        assert activated_current.revision == 2

        config_drift = copy.deepcopy(HYBRID_RETRIEVAL_CONFIG)
        config_drift["vector"]["representation_sha256"] = "0" * 64
        retrieval_drift = lifecycle.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            runtime_signature={
                "embedding": dict(current_provider.signature),
                "retrieval": config_drift,
            },
        )
        assert retrieval_drift.usable is False
        assert "runtime_retrieval_config_mismatch" in retrieval_drift.reasons
        assert "index_needs_reindex" in retrieval_drift.reasons


def test_legacy_representation_index_is_marked_for_rebuild(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(
            KNOWLEDGE_ROOT,
            data_scope="test",
        )
        provider = PinnedLocalSignatureEmbedding()
        built = lifecycle.build_index(
            bootstrap.knowledge_base_id,
            data_scope="test",
            execution_mode="real_provider",
            provider_role="embedding",
            embedding_provider=provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            build_request_key="representation-rebuild-status",
        )
        assert lifecycle.validate_index(built.index_version_id).valid
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=built.index_version_id,
            expected_revision=0,
            data_scope="test",
            runtime_signature={
                "embedding": dict(provider.signature),
                "retrieval": copy.deepcopy(HYBRID_RETRIEVAL_CONFIG),
            },
        )

        index = db.get(IndexVersion, built.index_version_id)
        legacy_signature = copy.deepcopy(index.embedding_signature)
        legacy_signature.pop("vector_score_space")
        legacy_signature.pop("vector_representation")
        legacy_signature.pop("vector_representation_sha256")
        document_versions = [
            db.get(DocumentVersion, version_id)
            for version_id in bootstrap.document_version_ids
        ]
        rebuilt = lifecycle.build_index_signature(
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            document_versions=document_versions,
            embedding_signature=legacy_signature,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
        )
        db.execute(
            text(
                "UPDATE index_version SET "
                "embedding_signature = :embedding_signature, "
                "signature_payload = :signature_payload, "
                "signature_sha256 = :signature_sha256, "
                "source_set_sha256 = :source_set_sha256 "
                "WHERE id = :index_id"
            ),
            {
                "embedding_signature": json.dumps(legacy_signature),
                "signature_payload": json.dumps(rebuilt.payload),
                "signature_sha256": rebuilt.sha256,
                "source_set_sha256": rebuilt.source_set_sha256,
                "index_id": built.index_version_id,
            },
        )
        db.expire_all()
        index = db.get(IndexVersion, built.index_version_id)

        status = lifecycle.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            runtime_signature={
                "embedding": legacy_signature,
                "retrieval": copy.deepcopy(HYBRID_RETRIEVAL_CONFIG),
            },
        )
        assert (
            "index_embedding_retrieval_representation_mismatch"
            in status.reasons
        )
        assert "index_needs_reindex" in status.reasons
        assert index.status == "needs_reindex"


def test_required_points_do_not_change_ranking_but_do_change_support_decision(
    session_factory,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority, _provider = _hybrid_authority(db)
        supported = authority.search_with_trace(
            RetrievalRequestV1(
                query="FastAPI",
                required_points=("接口",),
                top_k=5,
                purpose="evaluation",
                subject_type="eval_case",
                subject_id="supported",
            )
        )
        missing = authority.search_with_trace(
            RetrievalRequestV1(
                query="FastAPI",
                required_points=("量子纠错",),
                top_k=5,
                purpose="evaluation",
                subject_type="eval_case",
                subject_id="missing",
            )
        )
        assert [hit.chunk.chunk_id for hit in supported.hits] == [
            hit.chunk.chunk_id for hit in missing.hits
        ]
        assert supported.result.knowledge_insufficient is False
        assert supported.result.retrieved_chunks
        assert missing.result.knowledge_insufficient is True
        assert missing.result.retrieved_chunks == []
        assert missing.hits
        assert missing.hits[0].vector_score == pytest.approx(1.0)
        assert "missing_required_points" in (
            missing.result.insufficiency_reasons
        )
        assert missing.safety_reason_code != "ok"
        stored = db.get(RetrievalRun, missing.retrieval_run_id)
        assert stored.truth_dimensions["knowledge_insufficient"] is True
        assert stored.truth_dimensions["insufficiency_reason_codes"] == (
            missing.result.insufficiency_reasons
        )
        assert stored.safety_reason_code == missing.safety_reason_code


@pytest.mark.parametrize(
    ("similarity", "knowledge_insufficient", "safety_reason_code"),
    (
        (0.475, False, "retrieval_supported"),
        (0.474999999, True, "retrieval_low_confidence"),
        (0.474999, True, "retrieval_low_confidence"),
    ),
)
def test_frozen_vector_confidence_boundary(
    session_factory,
    similarity,
    knowledge_insufficient,
    safety_reason_code,
):
    with session_factory() as db:
        provider = FixedConfidenceEmbedding(similarity)
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        trace = authority.search_with_trace(
            RetrievalRequestV1(
                query="FastAPI",
                required_points=("接口",),
                top_k=5,
                purpose="evaluation",
                subject_type="eval_case",
                subject_id=f"confidence-{similarity}",
            )
        )

        assert trace.hits
        assert max(
            hit.vector_score
            for hit in trace.hits
            if hit.vector_score is not None
        ) == pytest.approx(similarity)
        assert (
            trace.result.knowledge_insufficient
            is knowledge_insufficient
        )
        assert trace.safety_reason_code == safety_reason_code
        traced_vector_scores = [
            hit.vector_score
            for hit in trace.hits
            if hit.vector_score is not None
        ]
        assert traced_vector_scores
        assert max(traced_vector_scores) == pytest.approx(
            similarity,
            rel=0.0,
            abs=1e-12,
        )
        stored_hits = db.scalars(
            select(RetrievalRunHit)
            .where(
                RetrievalRunHit.retrieval_run_id
                == trace.retrieval_run_id
            )
            .order_by(RetrievalRunHit.final_rank)
        ).all()
        stored_vector_scores = [
            hit.vector_score
            for hit in stored_hits
            if hit.vector_score is not None
        ]
        assert stored_vector_scores
        assert max(stored_vector_scores) == pytest.approx(
            similarity,
            rel=0.0,
            abs=1e-12,
        )
        if knowledge_insufficient:
            assert trace.result.retrieved_chunks == []
            assert "retrieval_low_confidence" in (
                trace.result.insufficiency_reasons
            )
            assert max(traced_vector_scores) < 0.475
            assert max(stored_vector_scores) < 0.475
        else:
            assert trace.result.retrieved_chunks


def test_trusted_lexical_low_vector_result_persists_full_signals_and_replays(
    session_factory,
):
    with session_factory() as db:
        provider = FixedConfidenceEmbedding(0.474999)
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        request = RetrievalRequestV1(
            query="FastAPI",
            required_points=(),
            top_k=1,
            purpose="evaluation",
            subject_type="eval_case",
            subject_id="trusted-lexical-replay",
        )

        first = authority.search_with_trace(request)
        replay = authority.search_with_trace(request)

        assert first.result.knowledge_insufficient is False
        assert first.result.retrieved_chunks
        assert first.safety_reason_code == (
            "retrieval_supported_by_trusted_lexical"
        )
        assert replay.safety_reason_code == first.safety_reason_code
        assert replay.result.retrieved_chunks
        assert replay.retrieval_run_id == first.retrieval_run_id
        assert provider.query_calls == 1
        assert len(first.hits) == len(replay.hits) == 1

        signals = first.truth_dimensions["retrieval_decision_signals"]
        assert signals["contract_version"] == (
            "knowledge.retrieval-decision-signals.v3"
        )
        assert signals["vector_candidate_count"] == 5
        assert signals["max_vector_cosine"] == pytest.approx(0.474999)
        assert signals["vector_below_minimum"] is True
        assert signals["trusted_lexical_support"] is True
        assert signals["trusted_lexical_route"] == (
            "ascii_leaf_heading_anchor"
        )
        assert signals["top_candidate_keyword_rank"] == 1
        assert signals["top_candidate_vector_rank"] <= 2
        assert signals["top_candidate_keyword_score"] > 0
        assert signals["top_candidate_vector_score"] == pytest.approx(
            0.474999
        )
        assert signals["top_candidate_ascii_leaf_heading_anchor"] is True
        assert signals["meaningful_lexical_evidence"] is True
        assert signals["lexical_evidence_strength"] == "strong_heading"
        assert signals["top_candidate_complete_heading_match"] is True
        assert replay.truth_dimensions == first.truth_dimensions

        stored = db.get(RetrievalRun, first.retrieval_run_id)
        assert stored.safety_reason_code == first.safety_reason_code
        assert stored.truth_dimensions == first.truth_dimensions
        assert len(stored.truth_dimensions["support_decision_sha256"]) == 64
        stored_hits = db.scalars(
            select(RetrievalRunHit).where(
                RetrievalRunHit.retrieval_run_id == first.retrieval_run_id
            )
        ).all()
        assert len(stored_hits) == 1


@pytest.mark.parametrize(
    "tamper_target",
    ("decision_signals", "top_hit", "query_hash"),
)
def test_trusted_lexical_replay_tamper_fails_closed_without_second_embedding(
    session_factory,
    tamper_target,
):
    with session_factory() as db:
        provider = FixedConfidenceEmbedding(0.474999)
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        request = RetrievalRequestV1(
            query="FastAPI",
            required_points=(),
            top_k=1,
            purpose="evaluation",
            subject_type="eval_case",
            subject_id=f"trusted-lexical-tamper-{tamper_target}",
        )
        first = authority.search_with_trace(request)
        assert first.result.knowledge_insufficient is False

        if tamper_target == "decision_signals":
            stored = db.get(RetrievalRun, first.retrieval_run_id)
            truth = copy.deepcopy(stored.truth_dimensions)
            truth["retrieval_decision_signals"][
                "top_candidate_ascii_leaf_heading_anchor"
            ] = False
            db.execute(
                text(
                    "UPDATE retrieval_run SET truth_dimensions = :truth "
                    "WHERE id = :run_id"
                ),
                {
                    "truth": json.dumps(
                        truth,
                        ensure_ascii=True,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    "run_id": first.retrieval_run_id,
                },
            )
        elif tamper_target == "top_hit":
            db.execute(
                text(
                    "UPDATE retrieval_run_hit SET keyword_rank = 2 "
                    "WHERE retrieval_run_id = :run_id AND final_rank = 1"
                ),
                {"run_id": first.retrieval_run_id},
            )
        else:
            db.execute(
                text(
                    "UPDATE retrieval_run SET query_sha256 = :query_sha256 "
                    "WHERE id = :run_id"
                ),
                {
                    "query_sha256": "0" * 64,
                    "run_id": first.retrieval_run_id,
                },
            )
        db.expire_all()

        replay = authority.search_with_trace(request)

        assert replay.retrieval_run_id == first.retrieval_run_id
        assert provider.query_calls == 1
        assert replay.result.knowledge_insufficient is True
        assert replay.result.retrieved_chunks == []
        assert replay.hits
        assert replay.safety_reason_code == "retrieval_support_policy_drift"
        assert replay.truth_dimensions["replay_fail_closed_reason_code"] == (
            "retrieval_support_policy_drift"
        )


def test_ambiguous_semantic_only_result_fails_closed_with_audit_hits_and_replay(
    session_factory,
):
    with session_factory() as db:
        provider = SemanticMarginEmbedding((0.4801, 0.4795, 0.4, 0.35, 0.3))
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        request = RetrievalRequestV1(
            query="unmatched-semantic-request",
            required_points=(),
            top_k=1,
            purpose="evaluation",
            subject_type="eval_case",
            subject_id="ambiguous-semantic-only",
        )

        first = authority.search_with_trace(request)
        replay = authority.search_with_trace(request)

        assert first.result.knowledge_insufficient is True
        assert first.result.retrieved_chunks == []
        assert first.result.insufficiency_reasons == [
            "retrieval_semantic_only_ambiguous"
        ]
        assert first.safety_reason_code == (
            "retrieval_semantic_only_ambiguous"
        )
        assert len(first.hits) == 1
        assert first.hits[0].keyword_rank is None
        assert first.hits[0].vector_score == pytest.approx(0.4801)
        stored_hits = db.scalars(
            select(RetrievalRunHit).where(
                RetrievalRunHit.retrieval_run_id == first.retrieval_run_id
            )
        ).all()
        assert len(stored_hits) == 1
        assert stored_hits[0].vector_score == pytest.approx(0.4801)
        assert replay.retrieval_run_id == first.retrieval_run_id
        assert replay.result.knowledge_insufficient is True
        assert replay.result.insufficiency_reasons == (
            first.result.insufficiency_reasons
        )
        assert replay.hits[0].vector_score == pytest.approx(0.4801)
        assert provider.query_calls == 1


def test_required_points_do_not_use_semantic_only_ambiguity_reason(
    session_factory,
):
    with session_factory() as db:
        provider = SemanticMarginEmbedding((0.4801, 0.4795, 0.4, 0.35, 0.3))
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        request = RetrievalRequestV1(
            query="unmatched-semantic-request",
            required_points=("量子纠错",),
            top_k=1,
            purpose="evaluation",
            subject_type="eval_case",
            subject_id="ambiguous-with-required-points",
        )
        trace = authority.search_with_trace(request)
        replay = authority.search_with_trace(request)

        assert trace.result.knowledge_insufficient is True
        assert "missing_required_points" in trace.result.insufficiency_reasons
        assert "retrieval_semantic_only_ambiguous" not in (
            trace.result.insufficiency_reasons
        )
        assert trace.hits
        assert trace.truth_dimensions["retrieval_decision_signals"][
            "semantic_only_ambiguous"
        ] is False
        assert replay.result.insufficiency_reasons == (
            trace.result.insufficiency_reasons
        )
        assert replay.safety_reason_code == trace.safety_reason_code
        assert provider.query_calls == 1


def test_semantic_query_without_labels_returns_verified_canonical_evidence(
    session_factory,
):
    with session_factory() as db:
        provider = SemanticOnlyQueryEmbedding()
        _lifecycle, _bootstrap, _built, authority, _provider = (
            _hybrid_authority(db, provider=provider)
        )
        trace = authority.search_with_trace(
            RetrievalRequestV1(
                query="把文字转换成数字后按含义接近程度查找资料",
                required_points=(),
                top_k=5,
                purpose="evaluation",
                subject_type="eval_case",
                subject_id="semantic-label-free",
            )
        )

        assert trace.result.coverage == 0
        assert trace.result.knowledge_insufficient is False
        assert trace.result.retrieved_chunks
        assert all(
            chunk.verification_status == "verified"
            for chunk in trace.result.retrieved_chunks
        )
        assert trace.result.supported_required_points == []
        assert trace.result.missing_required_points == []
        assert (
            trace.result.retrieval_support_mode
            == "canonical-semantic-candidate"
        )
        stored = db.get(RetrievalRun, trace.retrieval_run_id)
        assert stored.truth_dimensions["support_mode"] == (
            "canonical-semantic-candidate"
        )


def test_trace_is_private_zero_external_and_replayed_without_second_embedding(
    session_factory,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority, provider = _hybrid_authority(db)
        request = RetrievalRequestV1(
            query="FastAPI",
            required_points=("接口",),
            top_k=5,
            purpose="generation",
            subject_type="generation_task",
            subject_id="42",
        )
        first = authority.search_with_trace(request)
        second = authority.search_with_trace(request)
        assert first.retrieval_run_id == second.retrieval_run_id
        assert provider.query_calls == 1
        assert first.runtime_network_dispatch_count == 0
        assert first.external_call_count == 0
        assert first.external_cost_usd == 0
        assert db.scalar(select(func.count()).select_from(RetrievalRun)) == 1
        assert (
            db.scalar(select(func.count()).select_from(RetrievalRunHit))
            == len(first.hits)
        )
        assert "query" not in RetrievalRun.__table__.columns
        stored = db.get(RetrievalRun, first.retrieval_run_id)
        assert stored.query_sha256 != request.query
        assert request.query not in str(stored.truth_dimensions)
        assert stored.truth_dimensions["knowledge_insufficient"] is False
        assert len(stored.truth_dimensions["support_decision_sha256"]) == 64


def test_retrieval_replay_fails_closed_if_support_decision_drifts(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority, provider = (
            _hybrid_authority(db)
        )
        request = RetrievalRequestV1(
            query="FastAPI",
            required_points=("接口",),
            top_k=5,
            purpose="generation",
            subject_type="generation_task",
            subject_id="support-drift",
        )
        first = authority.search_with_trace(request)
        assert first.result.knowledge_insufficient is False
        original = authority._support_decision_payload

        def changed_support_decision(result):
            return {**original(result), "simulated_policy_drift": True}

        monkeypatch.setattr(
            authority,
            "_support_decision_payload",
            changed_support_decision,
        )
        replay = authority.search_with_trace(request)

        assert replay.retrieval_run_id == first.retrieval_run_id
        assert provider.query_calls == 1
        assert replay.result.knowledge_insufficient is True
        assert replay.result.retrieved_chunks == []
        assert replay.safety_reason_code == "retrieval_support_policy_drift"
        assert replay.truth_dimensions["replay_fail_closed_reason_code"] == (
            "retrieval_support_policy_drift"
        )


def test_generation_retrieval_creates_one_run_and_downstream_reuses_output(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority, provider = (
            _hybrid_authority(db)
        )
        settings = Settings(
            knowledge_retrieval_mode="hybrid",
            embedding_provider="local_bge",
            embedding_model_path="test-double-not-loaded",
        )
        real_search_knowledge = mock_orchestrator.search_knowledge
        search_calls = 0

        def hybrid_search(*args, **kwargs):
            nonlocal search_calls
            search_calls += 1
            return real_search_knowledge(
                *args,
                **{**kwargs, "settings": settings},
            )

        monkeypatch.setattr(
            mock_orchestrator,
            "database_knowledge_authority",
            lambda _db: authority,
        )
        monkeypatch.setattr(
            mock_orchestrator,
            "search_knowledge",
            hybrid_search,
        )
        task = SimpleNamespace(
            id=901,
            user_id=1,
            generation_options={},
        )
        goal = SimpleNamespace(
            user_id=1,
            raw_input="FastAPI 接口如何使用 RAG 检索",
            domain="RAG",
            topic="FastAPI",
            target_depth="项目实践",
        )
        context = {"diagnosis": {"weaknesses": []}}

        frozen = mock_orchestrator._run_retrieval(
            db,
            task,
            goal,
            context,
        )
        context["retrieval"] = frozen

        assert search_calls == 1
        assert provider.query_calls == 1
        assert frozen["retrieved_chunks"]
        assert db.scalar(select(func.count()).select_from(RetrievalRun)) == 1
        assert (
            db.scalar(select(func.count()).select_from(RetrievalRunHit)) > 0
        )

        def reject_second_retrieval(*_args, **_kwargs):
            raise AssertionError("downstream stage attempted a second retrieval")

        monkeypatch.setattr(
            mock_orchestrator,
            "search_knowledge",
            reject_second_retrieval,
        )
        chapter_refs = (
            mock_orchestrator._attach_knowledge_references_to_chapter_refs(
                [
                    {
                        "chapter_id": "chapter-1",
                        "key_points": ["知识库问答"],
                    }
                ],
                retrieval=context["retrieval"],
                authority=authority,
            )
        )
        assessment = {"quiz_questions": [{"question_id": "q-1"}]}
        mock_orchestrator._apply_knowledge_references_to_assessment(
            assessment,
            chapter_refs[0],
        )
        review = mock_orchestrator._audit_course_preview(
            goal=goal,
            context={
                **context,
                "planning": {"modules": []},
                "course_generation": {
                    "chapter_contents": [
                        {
                            "order": 1,
                            "title": "FastAPI",
                            "knowledge_references": chapter_refs[0][
                                "knowledge_references"
                            ],
                            "used_chunk_ids": chapter_refs[0][
                                "used_chunk_ids"
                            ],
                        }
                    ]
                },
            },
        )

        assert chapter_refs[0]["used_chunk_ids"]
        assert assessment.get("used_chunk_ids", []) == chapter_refs[0][
            "used_chunk_ids"
        ]
        assert isinstance(review, dict)
        assert search_calls == 1
        assert provider.query_calls == 1
        assert db.scalar(select(func.count()).select_from(RetrievalRun)) == 1


def test_formal_query_embedding_failure_is_fail_closed_and_audited(
    session_factory,
):
    with session_factory() as db:
        good = PinnedLocalSignatureEmbedding()
        _lifecycle, _bootstrap, _built, _authority, _provider = _hybrid_authority(
            db,
            provider=good,
            data_scope="formal",
        )
        failing = PinnedLocalSignatureEmbedding(fail_query=True)
        authority = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id="eduagent-rag-demo",
            data_scope="formal",
            embedding_provider=failing,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            allow_keyword_fallback=True,
        )
        trace = authority.search_with_trace(
            RetrievalRequestV1(
                query="FastAPI",
                required_points=("接口",),
                purpose="generation",
                subject_type="generation_task",
                subject_id="failed-query",
                allow_keyword_fallback=True,
            )
        )
        assert trace.hybrid_success is False
        assert trace.fallback_used is False
        assert trace.safety_reason_code == "embedding_query_failed"
        assert trace.result.knowledge_insufficient is True
        assert trace.result.retrieved_chunks == []
        stored = db.get(RetrievalRun, trace.retrieval_run_id)
        assert stored.status == "failed"
        assert stored.external_call_count == 0


def test_runtime_dependency_drift_reaches_traced_fail_closed_result(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _hybrid_authority(db, data_scope="test")
        settings = Settings(
            knowledge_retrieval_mode="hybrid",
            embedding_provider="local_bge",
            embedding_model_path="test-double-not-loaded",
        )

        def fail_runtime_configuration(*_args, **_kwargs):
            raise EmbeddingError("embedding_dependency_version_mismatch")

        monkeypatch.setattr(
            knowledge_runtime_service,
            "_configured_retrieval_runtime",
            fail_runtime_configuration,
        )
        authority = database_knowledge_authority(
            db,
            data_scope="test",
            bootstrap_if_missing=False,
            detect_source_drift=False,
            settings=settings,
        )
        result = search_knowledge(
            authority,
            query="FastAPI",
            required_points=(),
            top_k=5,
            purpose="generation",
            subject_type="generation_task",
            subject_id="dependency-drift",
            settings=settings,
        )

        assert result.knowledge_insufficient is True
        assert result.retrieved_chunks == []
        assert result.insufficiency_reasons[0] == (
            "embedding_dependency_version_mismatch"
        )
        assert (
            result.retrieval_safety_reason_code
            == "embedding_dependency_version_mismatch"
        )
        stored = db.scalar(select(RetrievalRun))
        assert stored is not None
        assert stored.status == "failed"
        assert (
            stored.safety_reason_code
            == "embedding_dependency_version_mismatch"
        )
        assert stored.external_call_count == 0


def test_test_scope_allows_one_explicit_keyword_fallback(session_factory):
    with session_factory() as db:
        good = DeterministicEmbedding()
        _lifecycle, bootstrap, _built, _authority, _provider = _hybrid_authority(
            db,
            provider=good,
            data_scope="test",
        )
        failing = DeterministicEmbedding(fail_query=True)
        authority = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            embedding_provider=failing,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            allow_keyword_fallback=True,
        )
        trace = authority.search_with_trace(
            RetrievalRequestV1(
                query="FastAPI",
                required_points=("接口",),
                purpose="evaluation",
                subject_type="eval_case",
                subject_id="fallback",
                allow_keyword_fallback=True,
            )
        )
        assert trace.fallback_used is True
        assert trace.hybrid_success is False
        assert trace.strategy == "bm25-keyword-fallback"
        assert trace.safety_reason_code == "keyword_fallback_used"
        assert trace.result.knowledge_insufficient is False
        assert trace.result.retrieved_chunks
        stored = db.get(RetrievalRun, trace.retrieval_run_id)
        assert stored.status == "completed"
        assert stored.fallback_reason_code == "embedding_query_failed"

        wrapped = search_knowledge(
            authority,
            query="FastAPI",
            required_points=("接口",),
            top_k=5,
            purpose="evaluation",
            subject_type="eval_case",
            subject_id="fallback-public-projection",
            settings=Settings(
                knowledge_retrieval_mode="hybrid",
                embedding_provider="local_bge",
                embedding_model_path="test-double-not-loaded",
                retrieval_allow_keyword_fallback=True,
            ),
        )
        output = wrapped.to_output()
        assert output["fallback_used"] is True
        assert output["retrieval_trace"] == {
            "strategy": "bm25-keyword-fallback",
            "fallback_used": True,
            "hybrid_success": False,
            "safety_reason_code": "keyword_fallback_used",
            "support_mode": "canonical-required-points",
        }
