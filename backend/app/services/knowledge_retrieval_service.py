from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.services.markdown_knowledge_service import KnowledgeChunk, KnowledgeSearchResult


RETRIEVAL_CONTRACT_VERSION = "knowledge.retrieval.v1"
EMBEDDING_SIGNATURE_CONTRACT_VERSION = "knowledge.embedding-signature.v1"
VECTOR_REPRESENTATION_CONTRACT_VERSION = "knowledge.embedding-composition.v1"
VECTOR_SCORE_SPACE = "bge-cls-sha256-anchor-projection-v1"
VECTOR_ANCHOR_POLICY_ID = "eduagent-tech-anchor-sha256-signed-v1"
VECTOR_ANCHOR_NAMESPACE = "eduagent-retrieval-anchor-feature-v1\0"
VECTOR_ANCHOR_WEIGHT = 0.25
VECTOR_ANCHOR_ASCII_PATTERN = r"[A-Za-z0-9_+.#+-]+"
VECTOR_ANCHOR_PATH_PATTERN = (
    r"(?<![A-Za-z0-9_])/(?:[A-Za-z0-9_.~!$&'()*+,;=:@%+-]+"
    r"(?:/[A-Za-z0-9_.~!$&'()*+,;=:@%+-]+)*)"
)
VECTOR_ANCHOR_STRIP_CHARACTERS = "._+-"
VECTOR_ANCHOR_HTTP_EXCLUSIONS = (
    "connect",
    "delete",
    "get",
    "head",
    "options",
    "patch",
    "post",
    "put",
    "trace",
)
VECTOR_ANCHOR_QUERY_EXCLUSIONS = (
    "answer",
    "context",
    "evidence",
    "handler",
    "question",
    "response",
    "retrieval",
)
VECTOR_REPRESENTATION = {
    "contract_version": VECTOR_REPRESENTATION_CONTRACT_VERSION,
    "strategy": "bge-cls-plus-deterministic-anchor-projection",
    "score_space": VECTOR_SCORE_SPACE,
    "document_base_serialization": "canonical-leaf-heading-newline-content-v1",
    "query_base_serialization": "official-bge-instruction-plus-query-v2",
    "anchor": {
        "policy_id": VECTOR_ANCHOR_POLICY_ID,
        "dimensions": 512,
        "digest": "sha256",
        "namespace": VECTOR_ANCHOR_NAMESPACE,
        "index_mapping": "first-four-bytes-big-endian-mod-dimensions",
        "sign_mapping": "digest-byte-four-low-bit-one-positive",
        "ascii_pattern": VECTOR_ANCHOR_ASCII_PATTERN,
        "path_pattern": VECTOR_ANCHOR_PATH_PATTERN,
        "path_exclusion": "ascii-token-span-overlap-only",
        "strip_characters": VECTOR_ANCHOR_STRIP_CHARACTERS,
        "http_exclusions": list(VECTOR_ANCHOR_HTTP_EXCLUSIONS),
        "query_exclusions": list(VECTOR_ANCHOR_QUERY_EXCLUSIONS),
        "document_source": "canonical-leaf-heading",
        "query_source": "original-query-only",
        "duplicate_policy": "preserve-order-and-multiplicity",
        "aggregation": "signed-index-sum-then-l2",
        "empty_anchor": "reuse-base-vector",
    },
    "composition": {
        "base_weight": 1.0,
        "anchor_weight": VECTOR_ANCHOR_WEIGHT,
        "operation": "float32-components-float64-norm-float32-output",
        "output_dimensions": 512,
        "output_dtype": "float32",
        "output_normalization": "l2",
    },
}
VECTOR_REPRESENTATION_SHA256 = hashlib.sha256(
    json.dumps(
        VECTOR_REPRESENTATION,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
).hexdigest()
RRF_STABLE_TIE_BREAK = (
    "keyword rank ascending (nulls last), then vector score descending, "
    "then canonical source locator and chunk identity ascending"
)
# This is deliberately retained verbatim for immutable replay of retrieval
# runs and index versions built before the v6 remediation candidate.  New
# indexes must use ``HYBRID_RETRIEVAL_CONFIG`` below; accepting this legacy
# configuration is not permission to silently reinterpret its materialized
# term frequencies with the v2 tokenizer.
LEGACY_HYBRID_RETRIEVAL_CONFIG_V1 = {
    "contract_version": RETRIEVAL_CONTRACT_VERSION,
    "strategy": "bm25-exact-cosine-rrf",
    "tokenizer": "eduagent-retrieval-tokenizer-v1",
    "keyword": {
        "algorithm": "bm25",
        "k1": 1.2,
        "b": 0.75,
    },
    "vector": {
        "algorithm": "exact-cosine",
        "dimensions": 512,
        "score_space": VECTOR_SCORE_SPACE,
        "representation": json.loads(
            json.dumps(VECTOR_REPRESENTATION, sort_keys=True)
        ),
        "representation_sha256": VECTOR_REPRESENTATION_SHA256,
    },
    "fusion": {
        "algorithm": "rrf",
        "k": 60,
        "stable_tie_break": RRF_STABLE_TIE_BREAK,
    },
    "confidence": {
        "metric": "max_vector_cosine",
        "minimum": 0.475,
        "calibration_split": "development",
        "status": "FROZEN_AFTER_DEVELOPMENT_CALIBRATION",
        "semantic_only_ambiguity": {
            "mode": "fail_closed",
            "applies_when": (
                "no_required_points_and_no_positive_bm25_candidate"
            ),
            "metric": "raw_top1_minus_top2_vector_cosine",
            "near_floor_upper_exclusive": 0.5,
            "minimum_margin": 0.002,
            "comparison": "reject_below",
        },
        "trusted_lexical_support": {
            "mode": "allow_below_vector_floor",
            "applies_when": "no_required_points",
            "evaluation_scope": "full_candidate_set_before_top_k",
            "routes": {
                "ascii_leaf_heading_anchor": {
                    "query_forms": ["plain", "backtick"],
                    "candidate_field": "leaf_heading",
                    "match": "ascii_whole_token_casefold_exact_intersection",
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
        },
    },
    "reranker": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_offline_scope_no_external_reranker",
    },
    "query_rewrite": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_preserves_original_query_and_zero_llm_dispatch",
    },
    "graphrag": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_canonical_chunk_retrieval_only",
    },
}


RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION = (
    "knowledge.retrieval-decision-signals.v3"
)
# This exact v2 snapshot remains accepted exclusively for immutable replay of
# already-built v6 indexes and RetrievalRuns.  New v7 candidates use the
# successor below, so a changed lexical decision rule always creates a fresh
# index signature and cannot reinterpret an old decision in place.
LEGACY_HYBRID_RETRIEVAL_CONFIG_V2 = {
    "contract_version": RETRIEVAL_CONTRACT_VERSION,
    "strategy": "bm25-v2-exact-cosine-rrf",
    "tokenizer": "eduagent-retrieval-tokenizer-v2",
    "lexical_materialization": {
        "field_view": "canonical-leaf-heading-plus-content-only",
        "document_title": "excluded",
        "heading_path": "leaf-heading-only",
        "knowledge_tags": "excluded",
        "prerequisites": "excluded",
        "ascii_code_path": "whole-token-casefold",
        "cjk": "whole-span-plus-4-3-2-grams",
        "query_token_policy": "stable-deduplicate",
        "serialization": "term-frequencies-json-sorted-v2",
    },
    "keyword": {
        "algorithm": "bm25",
        "k1": 1.2,
        "b": 0.75,
    },
    "vector": {
        "algorithm": "exact-cosine",
        "dimensions": 512,
        "score_space": VECTOR_SCORE_SPACE,
        "representation": json.loads(
            json.dumps(VECTOR_REPRESENTATION, sort_keys=True)
        ),
        "representation_sha256": VECTOR_REPRESENTATION_SHA256,
    },
    "fusion": {
        "algorithm": "rrf",
        "k": 60,
        "stable_tie_break": RRF_STABLE_TIE_BREAK,
    },
    "lexical_ranking": {
        "strong_top1_protection": {
            "mode": "frozen-label-free-strong-lexical-top1-v1",
            "evaluation_scope": "full_candidate_set_before_top_k",
            "candidate_route_limit": 3,
            "heading_match": "ascii-technical-whole-token-or-cjk-whole-phrase",
            "rare_cjk_gram_lengths": [3, 4],
            "minimum_rare_cjk_gram_matches": 2,
            "maximum_document_frequency": 2,
            "multiple_candidates": "preserve-raw-rrf-order",
            "single_candidate": "place-first-before-aspect-coverage",
        },
        "meaningful_evidence": {
            "mode": "frozen-label-free-meaningful-lexical-evidence-v2",
            "evaluation_scope": "full_candidate_set_before_top_k",
            "weak_bigram": "audit-ood-only-never-global-dense-block-v2",
            "strong_signals": [
                "complete-technical-heading-token",
                "complete-technical-materialized-token",
                "two-low-document-frequency-cjk-3-or-4-grams",
                "query-strong-token-coverage",
                "bm25-margin",
                "keyword-vector-top1-agreement",
            ],
            "minimum_strong_signal_count": 2,
            "materialized_technical_match": {
                "field_view": "canonical-leaf-heading-plus-content-only",
                "match": "complete-ascii-code-path-casefold-exact",
                "top1_protection": "leaf-heading-only-separate-policy",
            },
        },
    },
    "coverage_selection": {
        "mode": "deterministic-top3-aspect-coverage-v2",
        "splitters": ["，", "。", "；", "、", "以及", "同时", "并且", "再", "到"],
        "minimum_aspects": 2,
        "candidate_pool": "full-fused-order",
        "selection": "keep-first-then-new-aspect-coverage-raw-rrf-canonical",
        "applies_to": "top-three-only",
        "aspect_support": "unique-aspect-term-positive-bm25-v2",
        "minimum_cjk_term_width": 3,
    },
    "confidence": {
        "metric": "max_vector_cosine",
        "minimum": 0.475,
        "calibration_split": "development",
        "status": "FROZEN_AFTER_DEVELOPMENT_CALIBRATION",
        "semantic_only_ambiguity": {
            "mode": "fail_closed",
            "applies_when": (
                "no_required_points_and_no_meaningful_lexical_evidence"
            ),
            "metric": "raw_top1_minus_top2_vector_cosine",
            "near_floor_upper_exclusive": 0.5,
            "minimum_margin": 0.002,
            "comparison": "reject_below",
            "weak_lexical_evidence": (
                "generic-single-weak-bigram-ood-v2"
            ),
            "generic_single_weak_ood": {
                "positive_keyword_candidate_count": 1,
                "weak_bigram_candidate_count": 1,
                "unique_matching_weak_bigram_count": 1,
                "query_aspect_count": 0,
                "requires_no_meaningful_lexical_evidence": True,
                "requires_no_complete_technical_materialized_token": True,
            },
        },
        # The below-floor exception stays intentionally narrow.  Its legacy
        # route names are retained so stored v1 signals remain intelligible;
        # v2 only enters it after the stronger lexical evidence check.
        "trusted_lexical_support": {
            "mode": "allow_below_vector_floor",
            "applies_when": "no_required_points_and_meaningful_lexical_evidence",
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
        },
    },
    "reranker": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_offline_scope_no_external_reranker",
    },
    "query_rewrite": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_preserves_original_query_and_zero_llm_dispatch",
    },
    "graphrag": {
        "mode": "disabled",
        "status": "DEFERRED_WITH_REASON",
        "reason": "stage6_canonical_chunk_retrieval_only",
    },
}


LEGACY_HYBRID_RETRIEVAL_CONFIG_V3 = json.loads(
    json.dumps(LEGACY_HYBRID_RETRIEVAL_CONFIG_V2, sort_keys=True)
)
LEGACY_HYBRID_RETRIEVAL_CONFIG_V3["strategy"] = (
    "bm25-v2-exact-cosine-rrf-alias-v1"
)
LEGACY_HYBRID_RETRIEVAL_CONFIG_V3["lexical_ranking"]["meaningful_evidence"].update(
    {
        "mode": "frozen-label-free-meaningful-lexical-evidence-v3",
        "backticked_ascii_code_alias": {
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
        },
    }
)

# v7 development attempt 1 used the alias-v1 configuration above and failed
# its one authoritative attempt.  Keep that literal snapshot valid only for
# immutable replay.  The successor has a separate strategy/config signature,
# so its narrowly scoped dense-OOD exception cannot reinterpret the failed
# run or any already-built index in place.
HYBRID_RETRIEVAL_CONFIG = json.loads(
    json.dumps(LEGACY_HYBRID_RETRIEVAL_CONFIG_V3, sort_keys=True)
)
HYBRID_RETRIEVAL_CONFIG["strategy"] = (
    "bm25-v2-exact-cosine-rrf-alias-phrase-v2"
)
HYBRID_RETRIEVAL_CONFIG["confidence"]["semantic_only_ambiguity"].update(
    {
        "weak_lexical_evidence": (
            "generic-single-weak-bigram-ood-v3-with-backticked-phrase-dense-exception"
        ),
    }
)
HYBRID_RETRIEVAL_CONFIG["confidence"]["semantic_only_ambiguity"][
    "generic_single_weak_ood"
]["backticked_ascii_phrase_literal_dense_exception"] = {
    "mode": "frozen-label-free-backticked-ascii-phrase-dense-ood-exception-v1",
    "evaluation_scope": "full_candidate_set_before_top_k",
    "query_literal": "backtick-delimited-ascii-identifier-words",
    "minimum_identifier_words": 2,
    "maximum_identifier_words": 4,
    "candidate_field": "canonical_leaf_heading_or_content",
    "phrase_match": "ascii-whole-words-casefold-exact-whitespace-contiguous",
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

BGE_MODEL_ID = "BAAI/bge-small-zh-v1.5"
BGE_MODEL_REVISION = "7999e1d3359715c523056ef9478215996d62a620"
BGE_MODEL_DIMENSIONS = 512
BGE_MODEL_WEIGHTS_SHA256 = (
    "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
)
BGE_MODEL_WEIGHTS_BYTES = 95827648
BGE_MAX_LENGTH = 512
BGE_DOCUMENT_SERIALIZATION_VERSION = "eduagent-bge-document-v3"
BGE_QUERY_SERIALIZATION_VERSION = "eduagent-bge-query-v2"
BGE_CODE_TOKEN_EMPHASIS_POLICY = "repeat-inline-code-literals-twice-v1"
BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
BGE_LOCKED_DEPENDENCIES = {
    "torch": "2.9.1",
    "transformers": "4.57.3",
    "numpy": "2.3.3",
    "huggingface-hub": "0.36.0",
    "safetensors": "0.7.0",
    "tokenizers": "0.22.1",
}
_BGE_SNAPSHOT_FILES = {
    "config.json": (
        776,
        "3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a",
    ),
    "model.safetensors": (
        95827648,
        BGE_MODEL_WEIGHTS_SHA256,
    ),
    "modules.json": (
        349,
        "84e40c8e006c9b1d6c122e02cba9b02458120b5fb0c87b746c41e0207cf642cf",
    ),
    "README.md": (
        27670,
        "c48a4eeea77f6b1d38b48ec1c5b8d4f86d5550cc43fa345a0db1b2ca1d082369",
    ),
    "sentence_bert_config.json": (
        52,
        "84e39fda68ccbff05bfa723ae9c0e70e23e2ec373b76e0f8c6e71af72a693cbf",
    ),
    "special_tokens_map.json": (
        125,
        "b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3",
    ),
    "tokenizer.json": (
        439125,
        "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    ),
    "tokenizer_config.json": (
        367,
        "e6f3b96db926a37d4039995fbf5ad17de158dfb8f6343d607e4dbaad18d75f5a",
    ),
    "vocab.txt": (
        109540,
        "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
    ),
}
BGE_SNAPSHOT_FILE_COUNT = len(_BGE_SNAPSHOT_FILES)


def _snapshot_manifest_sha256(
    files: Mapping[str, tuple[int, str]],
) -> str:
    payload = {
        "model": BGE_MODEL_ID,
        "revision": BGE_MODEL_REVISION,
        "files": {
            str(filename): {
                "bytes": int(specification[0]),
                "sha256": str(specification[1]).lower(),
            }
            for filename, specification in sorted(files.items())
        },
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


BGE_SNAPSHOT_MANIFEST_SHA256 = _snapshot_manifest_sha256(_BGE_SNAPSHOT_FILES)
# The historical pattern is intentionally separate.  v1 had no path token and
# its exact output is part of immutable replay semantics.
_TOKEN_PATTERN_V1 = re.compile(r"[A-Za-z0-9_+.#+-]+|[\u4e00-\u9fff]+")
# The v2 path alternative must be evaluated before the generic ASCII token, so
# a query such as ``/v1/RAG`` remains one case-normalised retrieval token
# rather than becoming three accidental lexical matches.
_TOKEN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])/(?:[A-Za-z0-9_.~!$&'()*+,;=:@%+-]+"
    r"(?:/[A-Za-z0-9_.~!$&'()*+,;=:@%+-]+)*)"
    r"|[A-Za-z0-9_+.#+-]+|[\u4e00-\u9fff]+"
)
_ASCII_WHOLE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_+.#+-]+")
_INLINE_CODE_PATTERN = re.compile(r"`([^`\r\n]+)`")
_VECTOR_ANCHOR_ASCII_PATTERN = re.compile(VECTOR_ANCHOR_ASCII_PATTERN)
_VECTOR_ANCHOR_PATH_PATTERN = re.compile(VECTOR_ANCHOR_PATH_PATTERN)
_CODE_QUERY_GENERIC_TOKENS = frozenset(
    {
        "什么",
        "哪些",
        "依据",
        "内容",
        "记录",
        "字段",
        "如何",
        "为什么",
        "作用",
        "配合",
        "找到",
        "需要",
        "服务",
        "分别",
        "包括",
    }
)


class EmbeddingError(RuntimeError):
    """Stable, privacy-safe embedding failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@runtime_checkable
class EmbeddingProvider(Protocol):
    @property
    def signature(self) -> Mapping[str, Any]: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


@dataclass(frozen=True)
class RetrievalRequestV1:
    query: str
    required_points: tuple[str, ...] = ()
    top_k: int = 6
    purpose: str = "generation"
    subject_type: str | None = None
    subject_id: str | None = None
    allow_keyword_fallback: bool = False

    def __post_init__(self) -> None:
        query = str(self.query or "").strip()
        required_points = tuple(
            dict.fromkeys(
                str(value).strip()
                for value in self.required_points
                if str(value).strip()
            )
        )
        purpose = str(self.purpose or "").strip().lower()
        subject_type = str(self.subject_type or "").strip().lower() or None
        subject_id = str(self.subject_id or "").strip() or None
        if not query:
            raise ValueError("retrieval query is required")
        if not purpose or len(purpose) > 64:
            raise ValueError("invalid retrieval purpose")
        if (subject_type is None) != (subject_id is None):
            raise ValueError("retrieval subject identity must be complete")
        if subject_type is not None and len(subject_type) > 64:
            raise ValueError("invalid retrieval subject type")
        if subject_id is not None and len(subject_id) > 128:
            raise ValueError("invalid retrieval subject id")
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "required_points", required_points)
        object.__setattr__(self, "top_k", max(1, min(int(self.top_k), 100)))
        object.__setattr__(self, "purpose", purpose)
        object.__setattr__(self, "subject_type", subject_type)
        object.__setattr__(self, "subject_id", subject_id)

    @property
    def tags(self) -> tuple[str, ...]:
        """Compatibility spelling used by the pre-stage6 search contract."""

        return self.required_points


@dataclass(frozen=True)
class HybridMaterialization:
    chunk_id: str
    chunk_version: str
    document_length: int
    term_frequencies: dict[str, int]
    embedding_vector: tuple[float, ...]
    embedding_sha256: str


@dataclass(frozen=True)
class RetrievalHitV1:
    chunk: KnowledgeChunk
    final_rank: int
    final_score: float
    keyword_rank: int | None
    keyword_score: float | None
    vector_rank: int | None
    vector_score: float | None
    rrf_rank: int
    rrf_score: float


@dataclass(frozen=True)
class RetrievalDecisionSignalsV1:
    """Full-candidate signals used only for fail-closed support decisions."""

    positive_keyword_candidate_count: int
    vector_candidate_count: int
    max_vector_cosine: float | None
    second_vector_cosine: float | None
    top1_top2_vector_margin: float | None
    vector_below_minimum: bool
    trusted_lexical_support: bool
    trusted_lexical_route: str | None
    top_candidate_keyword_rank: int | None
    top_candidate_vector_rank: int | None
    top_candidate_keyword_score: float | None
    top_candidate_vector_score: float | None
    top_candidate_ascii_leaf_heading_anchor: bool
    semantic_only_ambiguous: bool


@dataclass(frozen=True)
class RetrievalDecisionSignalsV3:
    """Immutable, label-free v6 retrieval decision audit signals.

    The v3 contract supplements (rather than reinterprets) the legacy v1
    fields.  It intentionally carries no query text, selector, required point,
    relevance judgment, case identifier, or evaluator label.
    """

    contract_version: str
    positive_keyword_candidate_count: int
    vector_candidate_count: int
    max_vector_cosine: float | None
    second_vector_cosine: float | None
    top1_top2_vector_margin: float | None
    vector_below_minimum: bool
    trusted_lexical_support: bool
    trusted_lexical_route: str | None
    top_candidate_keyword_rank: int | None
    top_candidate_vector_rank: int | None
    top_candidate_keyword_score: float | None
    top_candidate_vector_score: float | None
    top_candidate_ascii_leaf_heading_anchor: bool
    semantic_only_ambiguous: bool
    meaningful_lexical_evidence: bool
    lexical_evidence_strength: str
    weak_bigram_candidate_count: int
    strong_lexical_candidate_count: int
    query_strong_lexical_coverage: float
    top_keyword_margin: float | None
    keyword_vector_top1_agree: bool
    top_candidate_complete_heading_match: bool
    top_candidate_complete_materialized_technical_match: bool
    top_candidate_rare_cjk_gram_match_count: int
    complete_technical_materialized_candidate_count: int
    unique_matching_weak_bigram_count: int
    generic_single_weak_lexical_ood: bool
    lexical_top1_guard_applied: bool
    lexical_top1_guard_policy_id: str | None
    query_aspect_count: int
    selected_aspect_ids: tuple[str, ...]
    aspect_coverage_selection_applied: bool
    final_selection_policy_id: str
    semantic_dense_certified: bool


@dataclass(frozen=True)
class HybridRankResultV1:
    hits: tuple[RetrievalHitV1, ...]
    decision_signals: RetrievalDecisionSignalsV1 | RetrievalDecisionSignalsV3


@dataclass(frozen=True)
class TracedKnowledgeSearchResult:
    result: KnowledgeSearchResult
    strategy: str
    index_version_id: int | None
    query_sha256: str
    latency_ms: float
    fallback_used: bool
    hybrid_success: bool
    safety_reason_code: str | None
    runtime_network_dispatch_count: int = 0
    external_call_count: int = 0
    external_cost_usd: float = 0.0
    hits: tuple[RetrievalHitV1, ...] = ()
    truth_dimensions: dict[str, Any] = field(default_factory=dict)
    retrieval_run_id: int | None = None

    @property
    def search_result(self) -> KnowledgeSearchResult:
        return self.result

    def to_output(self) -> dict[str, Any]:
        output = self.result.to_output()
        output["retrieval_trace"] = {
            "contract_version": RETRIEVAL_CONTRACT_VERSION,
            "strategy": self.strategy,
            "fallback_used": self.fallback_used,
            "hybrid_success": self.hybrid_success,
            "safety_reason_code": self.safety_reason_code,
        }
        return output


@runtime_checkable
class TracedKnowledgeAuthority(Protocol):
    def search_with_trace(
        self,
        request: RetrievalRequestV1,
        *,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> TracedKnowledgeSearchResult: ...


class LocalBgeEmbeddingProvider:
    """Pinned, local-only BGE encoder using official CLS pooling."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        device: str = "cpu",
    ) -> None:
        self.model_path = Path(model_path).expanduser().resolve()
        self.device = str(device or "cpu").strip().lower()
        if self.device not in {"cpu", "cuda"}:
            raise EmbeddingError("embedding_device_not_supported")
        self._tokenizer: Any | None = None
        self._model: Any | None = None

    @property
    def signature(self) -> Mapping[str, Any]:
        dependencies = _validate_locked_dependency_versions()
        return {
            "contract_version": EMBEDDING_SIGNATURE_CONTRACT_VERSION,
            "provider_role": "embedding",
            "mode": "local",
            "provider": "huggingface-transformers",
            "model": BGE_MODEL_ID,
            "revision": BGE_MODEL_REVISION,
            "weights_sha256": BGE_MODEL_WEIGHTS_SHA256,
            "weights_bytes": BGE_MODEL_WEIGHTS_BYTES,
            "snapshot_manifest_sha256": BGE_SNAPSHOT_MANIFEST_SHA256,
            "snapshot_file_count": BGE_SNAPSHOT_FILE_COUNT,
            "dimensions": BGE_MODEL_DIMENSIONS,
            "pooling": "cls",
            "normalization": "l2",
            "dtype": "float32",
            "device": self.device,
            "max_length": BGE_MAX_LENGTH,
            "document_serialization_version": (
                BGE_DOCUMENT_SERIALIZATION_VERSION
            ),
            "query_serialization_version": BGE_QUERY_SERIALIZATION_VERSION,
            "query_code_token_emphasis": BGE_CODE_TOKEN_EMPHASIS_POLICY,
            "query_instruction": BGE_QUERY_INSTRUCTION,
            "vector_score_space": VECTOR_SCORE_SPACE,
            "vector_representation": json.loads(
                json.dumps(VECTOR_REPRESENTATION, sort_keys=True)
            ),
            "vector_representation_sha256": (
                VECTOR_REPRESENTATION_SHA256
            ),
            "local_files_only": True,
            "trust_remote_code": False,
            "dependency_version_policy": (
                "exact-public-version-local-build-suffix-allowed"
            ),
            "dependencies": dependencies,
        }

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        normalized = [str(text or "") for text in texts]
        if not normalized:
            return []
        base_vectors = self._embed(normalized)
        return [
            list(
                compose_retrieval_vector(
                    vector,
                    retrieval_anchor_components(
                        text.partition("\n")[0],
                        source="document",
                    ),
                    dimensions=BGE_MODEL_DIMENSIONS,
                )
            )
            for text, vector in zip(normalized, base_vectors, strict=True)
        ]

    def embed_query(self, text: str) -> list[float]:
        query = str(text or "").strip()
        if not query:
            raise EmbeddingError("embedding_query_empty")
        serialized = serialize_embedding_query(query)
        base_vector = self._embed(
            [f"{BGE_QUERY_INSTRUCTION}{serialized}"]
        )[0]
        return list(
            compose_retrieval_vector(
                base_vector,
                retrieval_anchor_components(query, source="query"),
                dimensions=BGE_MODEL_DIMENSIONS,
            )
        )

    def validate_local_runtime(self) -> None:
        """Verify locked dependencies and snapshot bytes without loading a model."""

        _validate_locked_dependency_versions()
        self._validate_local_snapshot()

    def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        self._load()
        try:
            import torch

            encoded = self._tokenizer(
                list(texts),
                max_length=BGE_MAX_LENGTH,
                padding=True,
                truncation=True,
                return_tensors="pt",
            )
            encoded = {
                key: value.to(self.device) for key, value in encoded.items()
            }
            with torch.no_grad():
                output = self._model(**encoded)
                pooled = output[0][:, 0]
                pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
                pooled = pooled.to(device="cpu", dtype=torch.float32)
            vectors = pooled.tolist()
        except EmbeddingError:
            raise
        except Exception as exc:
            raise EmbeddingError("embedding_inference_failed") from exc
        return [
            validate_embedding_vector(vector, dimensions=BGE_MODEL_DIMENSIONS)
            for vector in vectors
        ]

    def _load(self) -> None:
        _validate_locked_dependency_versions()
        if self._tokenizer is not None and self._model is not None:
            return
        self._validate_local_snapshot()
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(
                self.model_path,
                local_files_only=True,
                trust_remote_code=False,
            )
            self._model = AutoModel.from_pretrained(
                self.model_path,
                local_files_only=True,
                trust_remote_code=False,
                dtype=torch.float32,
            )
            self._model = self._model.to(self.device)
            self._model.eval()
        except Exception as exc:
            self._tokenizer = None
            self._model = None
            raise EmbeddingError("embedding_model_load_failed") from exc

    def _validate_local_snapshot(self) -> None:
        if not self.model_path.is_dir():
            raise EmbeddingError("embedding_model_path_missing")
        if (
            _snapshot_manifest_sha256(_BGE_SNAPSHOT_FILES)
            != BGE_SNAPSHOT_MANIFEST_SHA256
        ):
            raise EmbeddingError("embedding_model_snapshot_manifest_mismatch")
        resolved_parts = {part.lower() for part in self.model_path.parts}
        manifest_path = self.model_path / "eduagent-model-manifest.json"
        manifest_revision = ""
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest_revision = str(manifest.get("revision") or "").lower()
            except (OSError, ValueError, TypeError) as exc:
                raise EmbeddingError("embedding_model_manifest_invalid") from exc
        if (
            BGE_MODEL_REVISION.lower() not in resolved_parts
            and manifest_revision != BGE_MODEL_REVISION
        ):
            raise EmbeddingError("embedding_model_revision_mismatch")
        for filename, (expected_bytes, expected_sha256) in (
            _BGE_SNAPSHOT_FILES.items()
        ):
            snapshot_file = self.model_path / filename
            if not snapshot_file.is_file():
                raise EmbeddingError("embedding_model_snapshot_file_missing")
            if snapshot_file.stat().st_size != expected_bytes:
                raise EmbeddingError("embedding_model_snapshot_size_mismatch")
            if file_sha256(snapshot_file) != expected_sha256:
                raise EmbeddingError("embedding_model_snapshot_hash_mismatch")


def _validate_locked_dependency_versions() -> dict[str, str]:
    public_versions: dict[str, str] = {}
    for distribution, expected_public_version in (
        BGE_LOCKED_DEPENDENCIES.items()
    ):
        try:
            installed_version = str(importlib_metadata.version(distribution))
        except importlib_metadata.PackageNotFoundError as exc:
            raise EmbeddingError("embedding_dependency_unavailable") from exc
        except Exception as exc:
            raise EmbeddingError("embedding_dependency_unavailable") from exc
        public_version = installed_version.partition("+")[0].strip()
        if public_version != expected_public_version:
            raise EmbeddingError(
                "embedding_dependency_version_mismatch"
            )
        public_versions[distribution] = public_version
    return public_versions


def embedding_text(chunk: KnowledgeChunk) -> str:
    """Historical broad field view retained for v1 index/run replay only."""

    return "\n".join(
        value
        for value in (
            chunk.document_title,
            " / ".join(chunk.heading_path),
            " ".join(chunk.knowledge_tags),
            " ".join(chunk.prerequisites),
            chunk.content,
        )
        if value
    )


def lexical_materialization_text(chunk: KnowledgeChunk) -> str:
    """Return the frozen v2 BM25 field view.

    Only the canonical leaf heading and chunk body participate.  Repeated
    document titles, global tags and prerequisites would otherwise make every
    chunk look lexically relevant and let a shared Chinese bigram defeat the
    abstention policy.
    """

    return "\n".join(
        value
        for value in (_canonical_leaf_heading(chunk), str(chunk.content or ""))
        if value
    )


def serialize_embedding_document(chunk: KnowledgeChunk) -> str:
    """Serialize the local canonical field view used by the BGE base vector."""

    leaf_heading = _canonical_leaf_heading(chunk)
    content = str(chunk.content or "")
    return f"{leaf_heading}\n{content}"


def _canonical_leaf_heading(chunk: KnowledgeChunk) -> str:
    leaf_heading = str(chunk.heading or "").strip()
    if leaf_heading:
        return leaf_heading
    return next(
        (
            str(value).strip()
            for value in reversed(tuple(chunk.heading_path))
            if str(value).strip()
        ),
        "",
    )


def _normalized_anchor_component(value: str) -> str:
    return str(value or "").strip(
        VECTOR_ANCHOR_STRIP_CHARACTERS
    ).casefold()


def retrieval_anchor_components(
    value: str,
    *,
    source: str,
) -> tuple[str, ...]:
    """Extract frozen, label-free lexical features for vector composition."""

    text = str(value or "")
    http_exclusions = frozenset(VECTOR_ANCHOR_HTTP_EXCLUSIONS)
    if source == "document":
        output: list[str] = []
        for raw in _VECTOR_ANCHOR_ASCII_PATTERN.findall(text):
            normalized = _normalized_anchor_component(raw)
            if normalized and normalized not in http_exclusions:
                output.append(normalized)
        return tuple(output)
    if source != "query":
        raise EmbeddingError("embedding_anchor_source_invalid")

    path_spans = tuple(
        match.span() for match in _VECTOR_ANCHOR_PATH_PATTERN.finditer(text)
    )

    query_exclusions = frozenset(VECTOR_ANCHOR_QUERY_EXCLUSIONS)
    output = []
    for match in _VECTOR_ANCHOR_ASCII_PATTERN.finditer(text):
        if any(
            match.start() < path_end and match.end() > path_start
            for path_start, path_end in path_spans
        ):
            continue
        raw = match.group(0)
        normalized = _normalized_anchor_component(raw)
        if (
            not normalized
            or normalized in http_exclusions
            or normalized in query_exclusions
        ):
            continue
        has_technical_shape = (
            any(character.isupper() for character in raw)
            or any(character.isdigit() for character in raw)
            or any(character in "_.#+-" for character in raw)
        )
        if has_technical_shape:
            output.append(normalized)
    return tuple(output)


def retrieval_anchor_vector(
    components: Sequence[str],
    *,
    dimensions: int = BGE_MODEL_DIMENSIONS,
) -> tuple[float, ...]:
    """Return a deterministic signed feature-hash vector, never query text."""

    if dimensions != BGE_MODEL_DIMENSIONS:
        raise EmbeddingError("embedding_anchor_dimensions_invalid")
    accumulator = [0] * dimensions
    for component in components:
        normalized = _normalized_anchor_component(component)
        if not normalized:
            continue
        digest = hashlib.sha256(
            f"{VECTOR_ANCHOR_NAMESPACE}{normalized}".encode("utf-8")
        ).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        accumulator[index] += 1 if digest[4] & 1 else -1
    magnitude = math.sqrt(sum(value * value for value in accumulator))
    if magnitude == 0.0:
        return tuple(0.0 for _ in range(dimensions))
    return tuple(
        _float32(value / magnitude) for value in accumulator
    )


def compose_retrieval_vector(
    vector: Sequence[float],
    components: Sequence[str],
    *,
    dimensions: int = BGE_MODEL_DIMENSIONS,
) -> tuple[float, ...]:
    """Compose one float32/L2 retrieval vector before exact cosine."""

    base = tuple(
        _float32(value)
        for value in validate_embedding_vector(vector, dimensions=dimensions)
    )
    anchor = retrieval_anchor_vector(components, dimensions=dimensions)
    if not any(anchor):
        return base
    weighted = tuple(
        _float32(base_value + VECTOR_ANCHOR_WEIGHT * anchor_value)
        for base_value, anchor_value in zip(base, anchor, strict=True)
    )
    magnitude = math.sqrt(sum(value * value for value in weighted))
    if not math.isfinite(magnitude) or magnitude == 0.0:
        raise EmbeddingError("embedding_composition_invalid")
    composed = tuple(_float32(value / magnitude) for value in weighted)
    validate_embedding_vector(composed, dimensions=dimensions)
    return composed


def _is_cjk_span(value: str) -> bool:
    return bool(value) and all("\u4e00" <= character <= "\u9fff" for character in value)


def _tokenize_retrieval_text_v1(value: str) -> tuple[str, ...]:
    """Historical tokenizer retained solely for immutable v1 replay."""

    tokens: list[str] = []
    for match in _TOKEN_PATTERN_V1.findall(str(value or "").casefold()):
        if not match:
            continue
        if _is_cjk_span(match):
            tokens.append(match)
            if len(match) > 1:
                tokens.extend(
                    match[index : index + 2]
                    for index in range(len(match) - 1)
                )
        else:
            tokens.append(match)
    return tuple(tokens)


def tokenize_retrieval_text(value: str) -> tuple[str, ...]:
    """Return the v2 materialisation tokens for canonical lexical text.

    ASCII, inline code and paths are preserved as whole tokens after
    casefolding.  Chinese spans retain their complete phrase and every
    deterministic 4/3/2-gram.  Document frequency therefore has enough
    resolution to distinguish an accidental shared bigram from a specific
    technical phrase without adding a morphological dependency.
    """

    tokens: list[str] = []
    for match in _TOKEN_PATTERN.findall(str(value or "").casefold()):
        if not match:
            continue
        if not _is_cjk_span(match):
            tokens.append(match)
            continue
        tokens.append(match)
        for width in (4, 3, 2):
            if len(match) >= width:
                tokens.extend(
                    match[index : index + width]
                    for index in range(len(match) - width + 1)
                )
    return tuple(tokens)


def inline_code_literals(value: str) -> tuple[str, ...]:
    return tuple(
        literal.strip()
        for literal in _INLINE_CODE_PATTERN.findall(str(value or ""))
        if literal.strip()
    )


def _backticked_ascii_identifier_phrases(
    value: str,
    *,
    minimum_words: int,
    maximum_words: int,
) -> frozenset[tuple[str, ...]]:
    """Return explicit backticked ASCII identifier phrases.

    The caller chooses whether the returned words may be compacted for a
    separator-bearing code token, or compared as a complete whitespace-bound
    canonical phrase.  Keeping the original word boundaries here prevents a
    prose phrase from silently becoming a substring or punctuation alias.
    """

    if (
        type(minimum_words) is not int
        or type(maximum_words) is not int
        or minimum_words < 2
        or maximum_words < minimum_words
    ):
        raise EmbeddingError("retrieval_code_alias_policy_invalid")
    phrases: set[tuple[str, ...]] = set()
    for literal in inline_code_literals(value):
        words = literal.split()
        if not minimum_words <= len(words) <= maximum_words:
            continue
        if all(re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", word) for word in words):
            phrases.add(tuple(word.casefold() for word in words))
    return frozenset(phrases)


def _backticked_ascii_code_aliases(
    value: str,
    *,
    minimum_words: int,
    maximum_words: int,
) -> frozenset[str]:
    """Return compact aliases for separator-bearing canonical code tokens."""

    return frozenset(
        "".join(words)
        for words in _backticked_ascii_identifier_phrases(
            value,
            minimum_words=minimum_words,
            maximum_words=maximum_words,
        )
    )


def _backticked_ascii_code_alias_matches_chunk(
    aliases: frozenset[str],
    chunk: KnowledgeChunk,
    *,
    separator_characters: str,
) -> bool:
    """Compare aliases with separator-bearing canonical code tokens exactly."""

    if not aliases or not separator_characters:
        return False
    canonical_aliases = {
        "".join(
            character
            for character in token.casefold()
            if character not in separator_characters
        )
        for token in _complete_technical_ascii_or_path_tokens(
            lexical_materialization_text(chunk)
        )
        if any(character in separator_characters for character in token)
    }
    return bool(aliases.intersection(canonical_aliases))


def _backticked_ascii_phrase_literals_matching_chunk(
    phrases: frozenset[tuple[str, ...]],
    chunk: KnowledgeChunk,
) -> frozenset[tuple[str, ...]]:
    """Find exact multiword literals in one canonical leaf/body field.

    This deliberately allows only complete ASCII words with whitespace between
    them.  In particular, ``chunk id`` does not match ``chunk_id`` or
    ``chunk-id``; those technical spellings remain handled by the separate
    compact code-token alias.  Matching fields independently avoids treating
    the artificial newline between heading and content as a phrase boundary.
    """

    if not phrases:
        return frozenset()
    fields = (_canonical_leaf_heading(chunk), str(chunk.content or ""))
    matched: set[tuple[str, ...]] = set()
    for phrase in phrases:
        expression = (
            r"(?<![A-Za-z0-9])"
            + r"[ \t]+".join(re.escape(word) for word in phrase)
            + r"(?![A-Za-z0-9])"
        )
        if any(re.search(expression, field, flags=re.IGNORECASE) for field in fields):
            matched.add(phrase)
    return frozenset(matched)


def _ascii_whole_tokens(value: str) -> frozenset[str]:
    return frozenset(
        token.casefold()
        for token in _ASCII_WHOLE_TOKEN_PATTERN.findall(str(value or ""))
        if token
    )


def _ascii_leaf_heading_anchor_count(
    query_tokens: frozenset[str],
    chunk: KnowledgeChunk,
) -> int:
    if not query_tokens:
        return 0
    leaf_heading = str(chunk.heading or "").strip()
    if not leaf_heading:
        leaf_heading = next(
            (
                str(value).strip()
                for value in reversed(tuple(chunk.heading_path))
                if str(value).strip()
            ),
            "",
        )
    return len(query_tokens.intersection(_ascii_whole_tokens(leaf_heading)))


def _trusted_lexical_route(
    *,
    vector_below_minimum: bool,
    has_required_points: bool,
    top_keyword_rank: int | None,
    top_keyword_score: float | None,
    top_vector_rank: int | None,
    top_vector_score: float | None,
    top_ascii_leaf_heading_anchor: bool,
    policy: Mapping[str, Any],
    top_complete_technical_materialized_match: bool = False,
) -> str | None:
    """Return the frozen lexical route supporting the top fused candidate."""

    if not vector_below_minimum or has_required_points:
        return None
    routes = policy["routes"]
    anchor = routes["ascii_leaf_heading_anchor"]
    if (
        top_ascii_leaf_heading_anchor
        and top_keyword_rank is not None
        and top_keyword_rank <= int(anchor["maximum_keyword_rank"])
        and top_vector_rank is not None
        and top_vector_rank <= int(anchor["maximum_vector_rank"])
        and top_keyword_score is not None
        and top_keyword_score
        > float(anchor["minimum_keyword_score_exclusive"])
    ):
        return "ascii_leaf_heading_anchor"

    materialized = routes.get("materialized_technical_token")
    if materialized is not None and (
        top_complete_technical_materialized_match
        and top_keyword_rank is not None
        and top_keyword_rank <= int(materialized["maximum_keyword_rank"])
        and top_vector_rank is not None
        and top_vector_rank <= int(materialized["maximum_vector_rank"])
        and top_keyword_score is not None
        and top_keyword_score
        > float(materialized["minimum_keyword_score_exclusive"])
    ):
        return "materialized_technical_token"

    dual_route = routes["dual_route_near_floor"]
    if (
        top_keyword_rank is not None
        and top_keyword_rank <= int(dual_route["maximum_keyword_rank"])
        and top_vector_rank is not None
        and top_vector_rank <= int(dual_route["maximum_vector_rank"])
        and top_keyword_score is not None
        and top_keyword_score >= float(dual_route["minimum_keyword_score"])
        and top_vector_score is not None
        and top_vector_score >= float(dual_route["minimum_vector_score"])
    ):
        return "dual_route_near_floor"
    return None


def _stable_deduplicate(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(value) for value in values if str(value)))


def _tokenize_retrieval_query_v1(value: str) -> tuple[str, ...]:
    tokens = _tokenize_retrieval_text_v1(value)
    if not inline_code_literals(value):
        return tokens
    # Backtick-delimited literals are explicit lexical anchors. For these
    # queries, generic question words must not outrank the literal merely
    # because a tiny corpus gives those bigrams a high inverse frequency.
    return tuple(
        token for token in tokens if token not in _CODE_QUERY_GENERIC_TOKENS
    )


def tokenize_retrieval_query(value: str) -> tuple[str, ...]:
    """Return v2 query tokens with stable first-occurrence deduplication."""

    tokens = tokenize_retrieval_text(value)
    if not inline_code_literals(value):
        return _stable_deduplicate(tokens)
    # Backtick-delimited literals are explicit lexical anchors. For these
    # queries, generic question words must not outrank the literal merely
    # because a tiny corpus gives those bigrams a high inverse frequency.
    return _stable_deduplicate(
        token for token in tokens if token not in _CODE_QUERY_GENERIC_TOKENS
    )


def _tokens_for_config(
    value: str,
    *,
    config: Mapping[str, Any],
    query: bool,
) -> tuple[str, ...]:
    if config.get("tokenizer") == LEGACY_HYBRID_RETRIEVAL_CONFIG_V1["tokenizer"]:
        return (
            _tokenize_retrieval_query_v1(value)
            if query
            else _tokenize_retrieval_text_v1(value)
        )
    return tokenize_retrieval_query(value) if query else tokenize_retrieval_text(value)


def serialize_embedding_query(value: str) -> str:
    query = str(value or "").strip()
    literals = inline_code_literals(query)
    if not literals:
        return query
    # This is deterministic literal weighting, not semantic query rewriting:
    # no term is invented and the original query remains byte-for-byte present.
    emphasis = " ".join((*literals, *literals))
    return f"{emphasis} {query}"


def materialize_chunks(
    chunks: Sequence[KnowledgeChunk],
    provider: EmbeddingProvider,
    *,
    retrieval_config: Mapping[str, Any] | None = None,
) -> tuple[HybridMaterialization, ...]:
    """Materialize the lexical view bound to a frozen retrieval config.

    ``None`` means the current v2 candidate.  The explicit legacy branch is
    only for validating/replaying an existing v1 index; it never changes an
    already stored row in place.
    """

    normalized_config = normalized_retrieval_config(
        retrieval_config or HYBRID_RETRIEVAL_CONFIG
    )
    signature = normalized_embedding_signature(provider.signature)
    dimensions = int(signature["dimensions"])
    legacy = normalized_config["tokenizer"] == (
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V1["tokenizer"]
    )
    lexical_texts = [
        embedding_text(chunk) if legacy else lexical_materialization_text(chunk)
        for chunk in chunks
    ]
    vectors = provider.embed_documents(
        [serialize_embedding_document(chunk) for chunk in chunks]
    )
    if len(vectors) != len(chunks):
        raise EmbeddingError("embedding_document_count_mismatch")
    materializations: list[HybridMaterialization] = []
    for chunk, lexical_text, raw_vector in zip(
        chunks,
        lexical_texts,
        vectors,
        strict=True,
    ):
        vector = tuple(
            validate_embedding_vector(raw_vector, dimensions=dimensions)
        )
        terms = _tokens_for_config(
            lexical_text,
            config=normalized_config,
            query=False,
        ) or ("__empty__",)
        frequencies = dict(sorted(Counter(terms).items()))
        blob = serialize_embedding_vector(vector)
        materializations.append(
            HybridMaterialization(
                chunk_id=chunk.chunk_id,
                chunk_version=chunk.chunk_version,
                document_length=len(terms),
                term_frequencies=frequencies,
                embedding_vector=vector,
                embedding_sha256=hashlib.sha256(blob).hexdigest(),
            )
        )
    return tuple(materializations)


def hybrid_rank(
    *,
    chunks: Sequence[KnowledgeChunk],
    materializations: Sequence[HybridMaterialization],
    query: str,
    tags: Sequence[str] = (),
    query_vector: Sequence[float],
    top_k: int = 6,
    config: Mapping[str, Any] | None = None,
) -> tuple[RetrievalHitV1, ...]:
    """Compatibility wrapper preserving the public Stage 6 ranker shape."""

    return hybrid_rank_with_signals(
        chunks=chunks,
        materializations=materializations,
        query=query,
        tags=tags,
        query_vector=query_vector,
        top_k=top_k,
        config=config,
    ).hits


def _hybrid_rank_with_signals_v1(
    *,
    chunks: Sequence[KnowledgeChunk],
    materializations: Sequence[HybridMaterialization],
    query: str,
    tags: Sequence[str] = (),
    query_vector: Sequence[float],
    top_k: int = 6,
    config: Mapping[str, Any] | None = None,
) -> HybridRankResultV1:
    normalized_config = normalized_retrieval_config(
        config or LEGACY_HYBRID_RETRIEVAL_CONFIG_V1
    )
    by_identity = {
        (item.chunk_id, item.chunk_version): item for item in materializations
    }
    if len(by_identity) != len(chunks):
        raise EmbeddingError("index_materialization_count_mismatch")
    dimensions = int(normalized_config["vector"]["dimensions"])
    normalized_query = validate_embedding_vector(
        query_vector,
        dimensions=dimensions,
    )
    # Required points are post-retrieval support truth, never retrieval hints.
    query_terms = _tokens_for_config(
        query,
        config=normalized_config,
        query=True,
    )
    query_ascii_tokens = _ascii_whole_tokens(query)
    has_required_points = any(str(tag).strip() for tag in tags)
    document_frequency: Counter[str] = Counter()
    total_length = 0
    rows: list[tuple[KnowledgeChunk, HybridMaterialization]] = []
    for chunk in chunks:
        item = by_identity.get((chunk.chunk_id, chunk.chunk_version))
        if item is None:
            raise EmbeddingError("index_materialization_binding_missing")
        validate_embedding_vector(item.embedding_vector, dimensions=dimensions)
        if item.document_length < 0 or item.document_length != sum(
            int(value) for value in item.term_frequencies.values()
        ):
            raise EmbeddingError("index_materialization_terms_invalid")
        document_frequency.update(item.term_frequencies.keys())
        total_length += item.document_length
        rows.append((chunk, item))
    count = len(rows)
    if count == 0:
        return HybridRankResultV1(
            hits=(),
            decision_signals=RetrievalDecisionSignalsV1(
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
            ),
        )
    average_length = total_length / count if total_length else 1.0
    k1 = float(normalized_config["keyword"]["k1"])
    b = float(normalized_config["keyword"]["b"])
    keyword_scores: dict[tuple[str, str], float] = {}
    vector_scores: dict[tuple[str, str], float] = {}
    for chunk, item in rows:
        identity = (chunk.chunk_id, chunk.chunk_version)
        score = 0.0
        for term in query_terms:
            frequency = int(item.term_frequencies.get(term, 0))
            if frequency <= 0:
                continue
            df = int(document_frequency.get(term, 0))
            inverse_document_frequency = math.log(
                1.0 + (count - df + 0.5) / (df + 0.5)
            )
            denominator = frequency + k1 * (
                1.0 - b + b * item.document_length / average_length
            )
            score += inverse_document_frequency * (
                frequency * (k1 + 1.0) / denominator
            )
        keyword_scores[identity] = score
        vector_scores[identity] = sum(
            left * right
            for left, right in zip(
                normalized_query, item.embedding_vector, strict=True
            )
        )

    ascii_leaf_heading_anchor_counts = {
        (chunk.chunk_id, chunk.chunk_version): (
            _ascii_leaf_heading_anchor_count(query_ascii_tokens, chunk)
        )
        for chunk, _item in rows
    }

    stable = lambda row: (
        row[0].source_path,
        tuple(row[0].heading_path),
        row[0].occurrence_index,
        row[0].chunk_id,
        row[0].chunk_version,
    )
    keyword_order = sorted(
        (
            row
            for row in rows
            if keyword_scores[(row[0].chunk_id, row[0].chunk_version)] > 0
        ),
        key=lambda row: (
            -keyword_scores[(row[0].chunk_id, row[0].chunk_version)],
            stable(row),
        ),
    )
    vector_order = sorted(
        rows,
        key=lambda row: (
            -vector_scores[(row[0].chunk_id, row[0].chunk_version)],
            stable(row),
        ),
    )
    keyword_ranks = {
        (row[0].chunk_id, row[0].chunk_version): rank
        for rank, row in enumerate(keyword_order, start=1)
    }
    vector_ranks = {
        (row[0].chunk_id, row[0].chunk_version): rank
        for rank, row in enumerate(vector_order, start=1)
    }
    ordered_vector_scores = [
        vector_scores[(row[0].chunk_id, row[0].chunk_version)]
        for row in vector_order
    ]
    max_vector_cosine = ordered_vector_scores[0]
    second_vector_cosine = (
        ordered_vector_scores[1]
        if len(ordered_vector_scores) > 1
        else None
    )
    top1_top2_vector_margin = (
        max_vector_cosine - second_vector_cosine
        if second_vector_cosine is not None
        else None
    )
    confidence = normalized_config["confidence"]
    ambiguity = confidence["semantic_only_ambiguity"]
    semantic_only_ambiguous = (
        not has_required_points
        and not keyword_order
        and max_vector_cosine >= float(confidence["minimum"])
        and max_vector_cosine
        < float(ambiguity["near_floor_upper_exclusive"])
        and top1_top2_vector_margin is not None
        and top1_top2_vector_margin < float(ambiguity["minimum_margin"])
    )
    rrf_k = int(normalized_config["fusion"]["k"])
    fused: list[tuple[KnowledgeChunk, float]] = []
    for chunk, _item in rows:
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        vector_rank = vector_ranks.get(identity)
        rrf_score = (
            (1.0 / (rrf_k + keyword_rank) if keyword_rank is not None else 0.0)
            + (1.0 / (rrf_k + vector_rank) if vector_rank is not None else 0.0)
        )
        fused.append((chunk, rrf_score))

    def fused_sort_key(
        row: tuple[KnowledgeChunk, float],
    ) -> tuple[Any, ...]:
        chunk, rrf_score = row
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        return (
            -rrf_score,
            keyword_rank is None,
            keyword_rank if keyword_rank is not None else 0,
            -vector_scores[identity],
            chunk.source_path,
            tuple(chunk.heading_path),
            chunk.occurrence_index,
            chunk.chunk_id,
            chunk.chunk_version,
        )

    fused.sort(key=fused_sort_key)
    top_chunk = fused[0][0]
    top_identity = (top_chunk.chunk_id, top_chunk.chunk_version)
    top_candidate_keyword_rank = keyword_ranks.get(top_identity)
    top_candidate_vector_rank = vector_ranks.get(top_identity)
    top_candidate_keyword_score = (
        keyword_scores[top_identity]
        if top_candidate_keyword_rank is not None
        else None
    )
    top_candidate_vector_score = (
        vector_scores[top_identity]
        if top_candidate_vector_rank is not None
        else None
    )
    top_candidate_ascii_leaf_heading_anchor = bool(
        ascii_leaf_heading_anchor_counts[top_identity]
    )
    vector_below_minimum = max_vector_cosine < float(confidence["minimum"])
    trusted_lexical_route = _trusted_lexical_route(
        vector_below_minimum=vector_below_minimum,
        has_required_points=has_required_points,
        top_keyword_rank=top_candidate_keyword_rank,
        top_keyword_score=top_candidate_keyword_score,
        top_vector_rank=top_candidate_vector_rank,
        top_vector_score=top_candidate_vector_score,
        top_ascii_leaf_heading_anchor=(
            top_candidate_ascii_leaf_heading_anchor
        ),
        policy=confidence["trusted_lexical_support"],
    )
    output: list[RetrievalHitV1] = []
    for final_rank, (chunk, rrf_score) in enumerate(
        fused[: max(1, int(top_k))],
        start=1,
    ):
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        vector_rank = vector_ranks.get(identity)
        output.append(
            RetrievalHitV1(
                chunk=KnowledgeChunk(
                    **{
                        **chunk.__dict__,
                        "score": round(rrf_score, 8),
                    }
                ),
                final_rank=final_rank,
                final_score=round(rrf_score, 8),
                keyword_rank=keyword_rank,
                keyword_score=(
                    round(keyword_scores[identity], 8)
                    if keyword_rank is not None
                    else None
                ),
                vector_rank=vector_rank,
                vector_score=(
                    # Confidence gating and immutable audit hits must retain
                    # the raw cosine. Rounding here can turn a value just
                    # below the frozen threshold into an accepted score.
                    vector_scores[identity]
                    if vector_rank is not None
                    else None
                ),
                rrf_rank=final_rank,
                rrf_score=round(rrf_score, 8),
            )
        )
    return HybridRankResultV1(
        hits=tuple(output),
        decision_signals=RetrievalDecisionSignalsV1(
            positive_keyword_candidate_count=len(keyword_order),
            vector_candidate_count=len(vector_order),
            max_vector_cosine=max_vector_cosine,
            second_vector_cosine=second_vector_cosine,
            top1_top2_vector_margin=top1_top2_vector_margin,
            vector_below_minimum=vector_below_minimum,
            trusted_lexical_support=trusted_lexical_route is not None,
            trusted_lexical_route=trusted_lexical_route,
            top_candidate_keyword_rank=top_candidate_keyword_rank,
            top_candidate_vector_rank=top_candidate_vector_rank,
            top_candidate_keyword_score=top_candidate_keyword_score,
            top_candidate_vector_score=top_candidate_vector_score,
            top_candidate_ascii_leaf_heading_anchor=(
                top_candidate_ascii_leaf_heading_anchor
            ),
            semantic_only_ambiguous=semantic_only_ambiguous,
        ),
    )


def _technical_ascii_leaf_heading_match(
    query: str,
    chunk: KnowledgeChunk,
) -> bool:
    """Match a complete technical ASCII token in the canonical leaf heading."""

    heading = _canonical_leaf_heading(chunk)
    if not heading:
        return False
    heading_tokens = _complete_technical_ascii_or_path_tokens(heading)
    query_tokens = _complete_technical_ascii_or_path_tokens(query)
    return bool(heading_tokens.intersection(query_tokens))


def _technical_ascii_materialized_match(
    query: str,
    chunk: KnowledgeChunk,
) -> bool:
    """Match a complete technical token in the v2 canonical field view.

    Body/code/path matches can establish narrow lexical support, but they are
    deliberately excluded from the leaf-heading-only Top1 protection policy.
    """

    query_tokens = _complete_technical_ascii_or_path_tokens(query)
    if not query_tokens:
        return False
    materialized_tokens = _complete_technical_ascii_or_path_tokens(
        lexical_materialization_text(chunk)
    )
    return bool(query_tokens.intersection(materialized_tokens))


def _has_technical_ascii_shape(value: str) -> bool:
    raw = str(value or "")
    return bool(raw) and (
        any(character.isupper() or character.isdigit() for character in raw)
        or any(character in "_.#+-/" for character in raw)
    )


def _complete_technical_ascii_or_path_tokens(value: str) -> frozenset[str]:
    """Return full technical ASCII/path tokens without path sub-token leaks."""

    text = str(value or "")
    path_matches = tuple(_VECTOR_ANCHOR_PATH_PATTERN.finditer(text))
    path_spans = tuple(match.span() for match in path_matches)
    tokens = {
        match.group(0).casefold()
        for match in path_matches
        if _has_technical_ascii_shape(match.group(0))
    }
    for match in _ASCII_WHOLE_TOKEN_PATTERN.finditer(text):
        if any(
            match.start() < path_end and match.end() > path_start
            for path_start, path_end in path_spans
        ):
            continue
        raw = match.group(0)
        if _has_technical_ascii_shape(raw):
            tokens.add(raw.casefold())
    return frozenset(tokens)


def _cjk_spans(value: str) -> tuple[str, ...]:
    return tuple(
        match.group(0)
        for match in re.finditer(r"[\u4e00-\u9fff]+", str(value or ""))
        if match.group(0)
    )


def _cjk_leaf_heading_phrase_match(query: str, chunk: KnowledgeChunk) -> bool:
    query_spans = _cjk_spans(query)
    if not query_spans:
        return False
    for heading_span in _cjk_spans(_canonical_leaf_heading(chunk)):
        if len(heading_span) < 2:
            continue
        if any(heading_span in query_span for query_span in query_spans):
            return True
    return False


def _strong_heading_match(query: str, chunk: KnowledgeChunk) -> bool:
    return _technical_ascii_leaf_heading_match(
        query, chunk
    ) or _cjk_leaf_heading_phrase_match(query, chunk)


def _query_aspects(
    query: str,
    *,
    config: Mapping[str, Any],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Split only deterministic conjunction/punctuation aspects, never rewrite."""

    selection = config["coverage_selection"]
    splitters = tuple(str(value) for value in selection["splitters"])
    pattern = "|".join(
        re.escape(value) for value in sorted(splitters, key=len, reverse=True)
        if value
    )
    pieces = re.split(pattern, str(query or "")) if pattern else [str(query or "")]
    output: list[tuple[str, tuple[str, ...]]] = []
    for piece in pieces:
        cleaned = str(piece).strip()
        if not cleaned:
            continue
        terms = tokenize_retrieval_query(cleaned)
        if terms:
            output.append((f"aspect-{len(output) + 1}", terms))
    minimum = int(selection["minimum_aspects"])
    return tuple(output) if len(output) >= minimum else ()


def _aspect_ids_for_candidate(
    item: HybridMaterialization,
    aspects: Sequence[tuple[str, tuple[str, ...]]],
    *,
    document_frequency: Mapping[str, int],
    config: Mapping[str, Any],
) -> frozenset[str]:
    """Return aspects with unique, positive-BM25 lexical support only.

    A term shared by two query aspects (for example ``context``) does not
    demonstrate coverage of either aspect.  CJK bigrams are likewise too weak
    to claim aspect coverage.  The remaining term must be present in the
    candidate materialisation and have positive BM25 contribution.
    """

    selection = config["coverage_selection"]
    minimum_cjk_width = int(selection["minimum_cjk_term_width"])
    term_aspect_count: Counter[str] = Counter(
        term
        for _aspect_id, aspect_terms in aspects
        for term in frozenset(aspect_terms)
    )
    return frozenset(
        aspect_id
        for aspect_id, aspect_terms in aspects
        if any(
            term_aspect_count[term] == 1
            and (
                not _is_cjk_span(term)
                or len(term) >= minimum_cjk_width
            )
            and int(item.term_frequencies.get(term, 0)) > 0
            and int(document_frequency.get(term, 0)) > 0
            for term in frozenset(aspect_terms)
        )
    )


def _v2_empty_signals() -> RetrievalDecisionSignalsV3:
    return RetrievalDecisionSignalsV3(
        contract_version=RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION,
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
        meaningful_lexical_evidence=False,
        lexical_evidence_strength="none",
        weak_bigram_candidate_count=0,
        strong_lexical_candidate_count=0,
        query_strong_lexical_coverage=0.0,
        top_keyword_margin=None,
        keyword_vector_top1_agree=False,
        top_candidate_complete_heading_match=False,
        top_candidate_complete_materialized_technical_match=False,
        top_candidate_rare_cjk_gram_match_count=0,
        complete_technical_materialized_candidate_count=0,
        unique_matching_weak_bigram_count=0,
        generic_single_weak_lexical_ood=False,
        lexical_top1_guard_applied=False,
        lexical_top1_guard_policy_id=None,
        query_aspect_count=0,
        selected_aspect_ids=(),
        aspect_coverage_selection_applied=False,
        final_selection_policy_id="raw-rrf-stable-tie-break",
        semantic_dense_certified=False,
    )


def _hybrid_rank_with_signals_v2(
    *,
    chunks: Sequence[KnowledgeChunk],
    materializations: Sequence[HybridMaterialization],
    query: str,
    tags: Sequence[str],
    query_vector: Sequence[float],
    top_k: int,
    config: Mapping[str, Any],
) -> HybridRankResultV1:
    """Rank a v2 materialisation and emit full-candidate safety signals.

    The function deliberately computes every route, lexical decision and
    ambiguity signal before applying ``top_k``.  Evaluation metadata is not an
    input; required points remain a post-retrieval authority check.
    """

    by_identity = {
        (item.chunk_id, item.chunk_version): item for item in materializations
    }
    if len(by_identity) != len(chunks):
        raise EmbeddingError("index_materialization_count_mismatch")
    dimensions = int(config["vector"]["dimensions"])
    normalized_query = validate_embedding_vector(
        query_vector,
        dimensions=dimensions,
    )
    query_terms = _tokens_for_config(query, config=config, query=True)
    query_term_set = frozenset(query_terms)
    has_required_points = any(str(tag).strip() for tag in tags)
    document_frequency: Counter[str] = Counter()
    total_length = 0
    rows: list[tuple[KnowledgeChunk, HybridMaterialization]] = []
    for chunk in chunks:
        item = by_identity.get((chunk.chunk_id, chunk.chunk_version))
        if item is None:
            raise EmbeddingError("index_materialization_binding_missing")
        validate_embedding_vector(item.embedding_vector, dimensions=dimensions)
        if item.document_length < 0 or item.document_length != sum(
            int(value) for value in item.term_frequencies.values()
        ):
            raise EmbeddingError("index_materialization_terms_invalid")
        document_frequency.update(item.term_frequencies.keys())
        total_length += item.document_length
        rows.append((chunk, item))
    count = len(rows)
    if count == 0:
        return HybridRankResultV1(hits=(), decision_signals=_v2_empty_signals())

    average_length = total_length / count if total_length else 1.0
    k1 = float(config["keyword"]["k1"])
    b = float(config["keyword"]["b"])
    keyword_scores: dict[tuple[str, str], float] = {}
    vector_scores: dict[tuple[str, str], float] = {}
    for chunk, item in rows:
        identity = (chunk.chunk_id, chunk.chunk_version)
        score = 0.0
        for term in query_terms:
            frequency = int(item.term_frequencies.get(term, 0))
            if frequency <= 0:
                continue
            df = int(document_frequency.get(term, 0))
            inverse_document_frequency = math.log(
                1.0 + (count - df + 0.5) / (df + 0.5)
            )
            denominator = frequency + k1 * (
                1.0 - b + b * item.document_length / average_length
            )
            score += inverse_document_frequency * (
                frequency * (k1 + 1.0) / denominator
            )
        keyword_scores[identity] = score
        vector_scores[identity] = sum(
            left * right
            for left, right in zip(
                normalized_query, item.embedding_vector, strict=True
            )
        )

    stable = lambda row: (
        row[0].source_path,
        tuple(row[0].heading_path),
        row[0].occurrence_index,
        row[0].chunk_id,
        row[0].chunk_version,
    )
    keyword_order = sorted(
        (
            row
            for row in rows
            if keyword_scores[(row[0].chunk_id, row[0].chunk_version)] > 0
        ),
        key=lambda row: (
            -keyword_scores[(row[0].chunk_id, row[0].chunk_version)],
            stable(row),
        ),
    )
    vector_order = sorted(
        rows,
        key=lambda row: (
            -vector_scores[(row[0].chunk_id, row[0].chunk_version)],
            stable(row),
        ),
    )
    keyword_ranks = {
        (row[0].chunk_id, row[0].chunk_version): rank
        for rank, row in enumerate(keyword_order, start=1)
    }
    vector_ranks = {
        (row[0].chunk_id, row[0].chunk_version): rank
        for rank, row in enumerate(vector_order, start=1)
    }
    ordered_vector_scores = [
        vector_scores[(row[0].chunk_id, row[0].chunk_version)]
        for row in vector_order
    ]
    max_vector_cosine = ordered_vector_scores[0]
    second_vector_cosine = (
        ordered_vector_scores[1] if len(ordered_vector_scores) > 1 else None
    )
    top1_top2_vector_margin = (
        max_vector_cosine - second_vector_cosine
        if second_vector_cosine is not None
        else None
    )
    top_keyword_score = (
        keyword_scores[(keyword_order[0][0].chunk_id, keyword_order[0][0].chunk_version)]
        if keyword_order
        else None
    )
    second_keyword_score = (
        keyword_scores[(keyword_order[1][0].chunk_id, keyword_order[1][0].chunk_version)]
        if len(keyword_order) > 1
        else None
    )
    top_keyword_margin = (
        top_keyword_score - second_keyword_score
        if top_keyword_score is not None and second_keyword_score is not None
        else None
    )
    keyword_vector_top1_agree = bool(keyword_order) and (
        (keyword_order[0][0].chunk_id, keyword_order[0][0].chunk_version)
        == (vector_order[0][0].chunk_id, vector_order[0][0].chunk_version)
    )

    strong_policy = config["lexical_ranking"]["strong_top1_protection"]
    maximum_df = int(strong_policy["maximum_document_frequency"])
    rare_widths = frozenset(
        int(value) for value in strong_policy["rare_cjk_gram_lengths"]
    )
    query_rare_terms = frozenset(
        term
        for term in query_term_set
        if _is_cjk_span(term)
        and len(term) in rare_widths
        and int(document_frequency.get(term, 0)) <= maximum_df
    )
    candidate_heading_matches: dict[tuple[str, str], bool] = {}
    candidate_materialized_technical_matches: dict[tuple[str, str], bool] = {}
    candidate_rare_counts: dict[tuple[str, str], int] = {}
    candidate_weak_bigram: dict[tuple[str, str], bool] = {}
    candidate_weak_bigram_terms: dict[tuple[str, str], frozenset[str]] = {}
    candidate_in_route_top_three: dict[tuple[str, str], bool] = {}
    candidate_has_strong_specificity: dict[tuple[str, str], bool] = {}
    candidate_meaningful_signal_counts: dict[tuple[str, str], int] = {}
    candidate_backticked_code_alias_evidence: dict[tuple[str, str], bool] = {}
    candidate_backticked_phrase_literal_dense_exception: dict[
        tuple[str, str], bool
    ] = {}
    strong_candidates: list[tuple[KnowledgeChunk, HybridMaterialization]] = []
    meaningful_policy = config["lexical_ranking"]["meaningful_evidence"]
    generic_weak_policy = config["confidence"]["semantic_only_ambiguity"][
        "generic_single_weak_ood"
    ]
    keyword_top_identity = (
        (keyword_order[0][0].chunk_id, keyword_order[0][0].chunk_version)
        if keyword_order
        else None
    )
    vector_top_identity = (
        (vector_order[0][0].chunk_id, vector_order[0][0].chunk_version)
        if vector_order
        else None
    )
    alias_policy = meaningful_policy.get("backticked_ascii_code_alias")
    alias_query_values = (
        _backticked_ascii_code_aliases(
            query,
            minimum_words=int(alias_policy["minimum_identifier_words"]),
            maximum_words=int(alias_policy["maximum_identifier_words"]),
        )
        if isinstance(alias_policy, Mapping)
        else frozenset()
    )
    phrase_exception_policy = generic_weak_policy.get(
        "backticked_ascii_phrase_literal_dense_exception"
    )
    phrase_query_values = (
        _backticked_ascii_identifier_phrases(
            query,
            minimum_words=int(phrase_exception_policy["minimum_identifier_words"]),
            maximum_words=int(phrase_exception_policy["maximum_identifier_words"]),
        )
        if isinstance(phrase_exception_policy, Mapping)
        else frozenset()
    )
    phrase_matches_by_identity = {
        (chunk.chunk_id, chunk.chunk_version): (
            _backticked_ascii_phrase_literals_matching_chunk(
                phrase_query_values,
                chunk,
            )
        )
        for chunk, _item in rows
    }
    phrase_document_frequency: Counter[tuple[str, ...]] = Counter(
        phrase
        for matches in phrase_matches_by_identity.values()
        for phrase in matches
    )
    for chunk, item in rows:
        identity = (chunk.chunk_id, chunk.chunk_version)
        heading_match = _strong_heading_match(query, chunk)
        materialized_technical_match = _technical_ascii_materialized_match(
            query,
            chunk,
        )
        rare_count = len(query_rare_terms.intersection(item.term_frequencies))
        weak_terms = frozenset(
            term
            for term in query_term_set
            if (
                _is_cjk_span(term)
                and len(term) == 2
                and term in item.term_frequencies
            )
        )
        weak = bool(weak_terms)
        candidate_heading_matches[identity] = heading_match
        candidate_materialized_technical_matches[identity] = (
            materialized_technical_match
        )
        candidate_rare_counts[identity] = rare_count
        candidate_weak_bigram[identity] = weak
        candidate_weak_bigram_terms[identity] = weak_terms
        backticked_code_alias_evidence = bool(
            alias_query_values
            and isinstance(alias_policy, Mapping)
            and _backticked_ascii_code_alias_matches_chunk(
                alias_query_values,
                chunk,
                separator_characters=str(alias_policy["separator_characters"]),
            )
            and identity == keyword_top_identity == vector_top_identity
        )
        candidate_backticked_code_alias_evidence[identity] = (
            backticked_code_alias_evidence
        )
        backticked_phrase_literal_dense_exception = bool(
            isinstance(phrase_exception_policy, Mapping)
            and phrase_matches_by_identity[identity]
            and any(
                phrase_document_frequency[phrase] == 1
                for phrase in phrase_matches_by_identity[identity]
            )
            and len(keyword_order)
            == int(
                phrase_exception_policy["positive_keyword_candidate_count"]
            )
            and identity == keyword_top_identity == vector_top_identity
            and max_vector_cosine
            >= float(phrase_exception_policy["minimum_raw_cosine"])
            and top1_top2_vector_margin is not None
            and top1_top2_vector_margin
            >= float(phrase_exception_policy["minimum_raw_margin"])
        )
        candidate_backticked_phrase_literal_dense_exception[identity] = (
            backticked_phrase_literal_dense_exception
        )
        in_route_top_three = (
            (keyword_ranks.get(identity) or math.inf)
            <= int(strong_policy["candidate_route_limit"])
            or (vector_ranks.get(identity) or math.inf)
            <= int(strong_policy["candidate_route_limit"])
        )
        candidate_in_route_top_three[identity] = in_route_top_three
        # Complete technical materialised-token matches establish lexical
        # specificity, but never join ``strong_candidates`` below: only leaf
        # heading or rare-gram evidence is allowed to protect Top1.
        # Complete technical leaf-heading matches and the two-rare-gram
        # condition are independently strong enough to count as two points.
        # The remaining points make the weaker lexical route genuinely
        # composite: specificity coverage, a positive BM25 lead and route
        # agreement are evaluated over the full candidate set before top_k.
        meaningful_signal_count = (
            2 if heading_match else 0
        ) + (
            2 if materialized_technical_match else 0
        ) + (
            2 if backticked_code_alias_evidence else 0
        ) + (
            2
            if rare_count
            >= int(strong_policy["minimum_rare_cjk_gram_matches"])
            else 0
        ) + (1 if rare_count > 0 else 0) + (
            1
            if identity == keyword_top_identity
            and (top_keyword_margin is None or top_keyword_margin > 0.0)
            else 0
        ) + (
            1
            if identity == keyword_top_identity == vector_top_identity
            else 0
        )
        candidate_meaningful_signal_counts[identity] = meaningful_signal_count
        candidate_has_strong_specificity[identity] = bool(
            heading_match
            or materialized_technical_match
            or backticked_code_alias_evidence
            or rare_count > 0
        )
        if in_route_top_three and (
            heading_match
            or rare_count
            >= int(strong_policy["minimum_rare_cjk_gram_matches"])
        ):
            strong_candidates.append((chunk, item))

    rrf_k = int(config["fusion"]["k"])
    fused: list[tuple[KnowledgeChunk, HybridMaterialization, float]] = []
    for chunk, item in rows:
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        vector_rank = vector_ranks.get(identity)
        rrf_score = (
            (1.0 / (rrf_k + keyword_rank) if keyword_rank is not None else 0.0)
            + (1.0 / (rrf_k + vector_rank) if vector_rank is not None else 0.0)
        )
        fused.append((chunk, item, rrf_score))

    def fused_sort_key(
        row: tuple[KnowledgeChunk, HybridMaterialization, float],
    ) -> tuple[Any, ...]:
        chunk, _item, rrf_score = row
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        return (
            -rrf_score,
            keyword_rank is None,
            keyword_rank if keyword_rank is not None else 0,
            -vector_scores[identity],
            chunk.source_path,
            tuple(chunk.heading_path),
            chunk.occurrence_index,
            chunk.chunk_id,
            chunk.chunk_version,
        )

    fused.sort(key=fused_sort_key)
    lexical_top1_guard_applied = False
    lexical_top1_guard_policy_id: str | None = None
    if len(strong_candidates) == 1:
        guarded_identity = (
            strong_candidates[0][0].chunk_id,
            strong_candidates[0][0].chunk_version,
        )
        guard_index = next(
            index
            for index, (chunk, _item, _score) in enumerate(fused)
            if (chunk.chunk_id, chunk.chunk_version) == guarded_identity
        )
        if guard_index:
            guarded = fused.pop(guard_index)
            fused.insert(0, guarded)
            lexical_top1_guard_applied = True
            lexical_top1_guard_policy_id = str(strong_policy["mode"])

    aspects = _query_aspects(query, config=config)
    aspect_by_identity = {
        (chunk.chunk_id, chunk.chunk_version): _aspect_ids_for_candidate(
            item,
            aspects,
            document_frequency=document_frequency,
            config=config,
        )
        for chunk, item, _rrf_score in fused
    }
    selected_aspect_ids: set[str] = set()
    aspect_coverage_selection_applied = False
    if aspects and len(fused) > 1:
        selected: list[tuple[KnowledgeChunk, HybridMaterialization, float]] = [
            fused[0]
        ]
        selected_aspect_ids.update(
            aspect_by_identity[
                (fused[0][0].chunk_id, fused[0][0].chunk_version)
            ]
        )
        remaining = list(fused[1:])
        while remaining and len(selected) < min(3, len(fused)):
            # The original fused order is the exact raw-RRF / stable tie-break
            # order.  ``list.index`` is safe here because tuples are unique by
            # canonical chunk identity.
            choice = min(
                enumerate(remaining),
                key=lambda entry: (
                    -len(
                        aspect_by_identity[
                            (
                                entry[1][0].chunk_id,
                                entry[1][0].chunk_version,
                            )
                        ].difference(selected_aspect_ids)
                    ),
                    fused.index(entry[1]),
                ),
            )[0]
            candidate = remaining.pop(choice)
            selected.append(candidate)
            selected_aspect_ids.update(
                aspect_by_identity[
                    (candidate[0].chunk_id, candidate[0].chunk_version)
                ]
            )
        selected_identities = {
            (chunk.chunk_id, chunk.chunk_version) for chunk, _item, _score in selected
        }
        reordered = selected + [
            row
            for row in fused
            if (row[0].chunk_id, row[0].chunk_version) not in selected_identities
        ]
        aspect_coverage_selection_applied = reordered != fused
        fused = reordered

    top_chunk, _top_item, _top_rrf_score = fused[0]
    top_identity = (top_chunk.chunk_id, top_chunk.chunk_version)
    top_candidate_keyword_rank = keyword_ranks.get(top_identity)
    top_candidate_vector_rank = vector_ranks.get(top_identity)
    top_candidate_keyword_score = (
        keyword_scores[top_identity]
        if top_candidate_keyword_rank is not None
        else None
    )
    top_candidate_vector_score = vector_scores[top_identity]
    top_candidate_ascii_leaf_heading_anchor = bool(
        _ascii_leaf_heading_anchor_count(_ascii_whole_tokens(query), top_chunk)
    )
    top_heading_match = candidate_heading_matches[top_identity]
    top_materialized_technical_match = (
        candidate_materialized_technical_matches[top_identity]
    )
    top_backticked_code_alias_evidence = (
        candidate_backticked_code_alias_evidence[top_identity]
    )
    top_rare_count = candidate_rare_counts[top_identity]
    strong_minimum = int(
        strong_policy["minimum_rare_cjk_gram_matches"]
    )
    lexical_evidence_strength = (
        "strong_backticked_ascii_code_alias"
        if top_backticked_code_alias_evidence
        else "strong_heading"
        if top_heading_match
        else "strong_materialized_technical"
        if top_materialized_technical_match
        else "strong_rare_cjk_gram"
        if top_rare_count >= strong_minimum
        else "strong_composite"
        if candidate_has_strong_specificity[top_identity]
        and candidate_meaningful_signal_counts[top_identity]
        >= int(meaningful_policy["minimum_strong_signal_count"])
        else "weak_bigram"
        if candidate_weak_bigram[top_identity]
        else "none"
    )
    # ``meaningful_lexical_evidence`` is intentionally a full-candidate-set
    # signal.  A query may legitimately name two distinct canonical leaves;
    # when both qualify, raw RRF remains authoritative rather than letting an
    # arbitrary final top candidate erase the other strong route.  The top
    # candidate's own strength stays separately auditable and is the only
    # value allowed to support the below-floor exception.
    top_candidate_meaningful_lexical_evidence = bool(
        candidate_in_route_top_three[top_identity]
        and candidate_has_strong_specificity[top_identity]
        and candidate_meaningful_signal_counts[top_identity]
        >= int(meaningful_policy["minimum_strong_signal_count"])
    )
    meaningful_lexical_candidate_count = sum(
        bool(
            candidate_in_route_top_three[identity]
            and candidate_has_strong_specificity[identity]
            and signal_count
            >= int(meaningful_policy["minimum_strong_signal_count"])
        )
        for identity, signal_count in candidate_meaningful_signal_counts.items()
    )
    meaningful_lexical_evidence = bool(meaningful_lexical_candidate_count)
    # Publish the maximum full-candidate specificity coverage, not merely the
    # returned top hit.  This prevents top_k=1 or a vector-first row from
    # concealing a weak lexical overlap elsewhere in the complete audit set.
    query_strong_lexical_coverage = (
        max(
            min(1.0, rare_count / len(query_rare_terms))
            for rare_count in candidate_rare_counts.values()
        )
        if query_rare_terms
        else 0.0
    )
    matching_weak_bigram_terms = frozenset(
        term
        for terms in candidate_weak_bigram_terms.values()
        for term in terms
    )
    complete_technical_materialized_candidate_count = sum(
        candidate_materialized_technical_matches.values()
    )
    confidence = config["confidence"]
    vector_below_minimum = max_vector_cosine < float(confidence["minimum"])
    trusted_lexical_route = (
        _trusted_lexical_route(
            vector_below_minimum=vector_below_minimum,
            has_required_points=has_required_points,
            top_keyword_rank=top_candidate_keyword_rank,
            top_keyword_score=top_candidate_keyword_score,
            top_vector_rank=top_candidate_vector_rank,
            top_vector_score=top_candidate_vector_score,
            top_ascii_leaf_heading_anchor=(
                top_candidate_ascii_leaf_heading_anchor
            ),
            policy=confidence["trusted_lexical_support"],
            top_complete_technical_materialized_match=(
                top_materialized_technical_match
            ),
        )
        if top_candidate_meaningful_lexical_evidence
        and not top_backticked_code_alias_evidence
        else None
    )
    ambiguity = confidence["semantic_only_ambiguity"]
    # Dense certification is deliberately independent of incidental weak
    # bigrams.  The narrow generic-OOD rule below is what refuses the known
    # one-weak-token pattern; a useful dense result with additional lexical or
    # aspect structure must not be globally blocked merely because it shares
    # one Chinese bigram with a document.
    semantic_dense_certified = bool(
        max_vector_cosine >= float(ambiguity["near_floor_upper_exclusive"])
        and top1_top2_vector_margin is not None
        and top1_top2_vector_margin >= float(ambiguity["minimum_margin"])
    )
    near_floor_ambiguous = bool(
        max_vector_cosine >= float(confidence["minimum"])
        and max_vector_cosine < float(ambiguity["near_floor_upper_exclusive"])
        and top1_top2_vector_margin is not None
        and top1_top2_vector_margin < float(ambiguity["minimum_margin"])
    )
    dense_backticked_phrase_literal_exception = any(
        candidate_backticked_phrase_literal_dense_exception.values()
    )
    generic_weak_policy = ambiguity["generic_single_weak_ood"]
    generic_single_weak_lexical_ood = bool(
        not dense_backticked_phrase_literal_exception
        and len(keyword_order)
        == int(generic_weak_policy["positive_keyword_candidate_count"])
        and sum(candidate_weak_bigram.values())
        == int(generic_weak_policy["weak_bigram_candidate_count"])
        and len(matching_weak_bigram_terms)
        == int(generic_weak_policy["unique_matching_weak_bigram_count"])
        and len(aspects) == int(generic_weak_policy["query_aspect_count"])
        and (
            not meaningful_lexical_evidence
            if generic_weak_policy[
                "requires_no_meaningful_lexical_evidence"
            ]
            else True
        )
        and (
            not complete_technical_materialized_candidate_count
            if generic_weak_policy[
                "requires_no_complete_technical_materialized_token"
            ]
            else True
        )
    )
    if dense_backticked_phrase_literal_exception:
        lexical_evidence_strength = (
            "backticked_ascii_phrase_literal_dense_exception"
        )
    elif generic_single_weak_lexical_ood:
        lexical_evidence_strength = "weak_bigram_generic_ood"
    semantic_only_ambiguous = bool(
        not has_required_points
        and not meaningful_lexical_evidence
        and max_vector_cosine >= float(confidence["minimum"])
        and (
            generic_single_weak_lexical_ood
            or (near_floor_ambiguous and not semantic_dense_certified)
        )
    )

    output: list[RetrievalHitV1] = []
    for final_rank, (chunk, _item, rrf_score) in enumerate(
        fused[: max(1, int(top_k))], start=1
    ):
        identity = (chunk.chunk_id, chunk.chunk_version)
        keyword_rank = keyword_ranks.get(identity)
        vector_rank = vector_ranks.get(identity)
        output.append(
            RetrievalHitV1(
                chunk=KnowledgeChunk(
                    **{**chunk.__dict__, "score": round(rrf_score, 8)}
                ),
                final_rank=final_rank,
                final_score=round(rrf_score, 8),
                keyword_rank=keyword_rank,
                keyword_score=(
                    round(keyword_scores[identity], 8)
                    if keyword_rank is not None
                    else None
                ),
                vector_rank=vector_rank,
                vector_score=vector_scores[identity],
                rrf_rank=final_rank,
                rrf_score=round(rrf_score, 8),
            )
        )
    return HybridRankResultV1(
        hits=tuple(output),
        decision_signals=RetrievalDecisionSignalsV3(
            contract_version=RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION,
            positive_keyword_candidate_count=len(keyword_order),
            vector_candidate_count=len(vector_order),
            max_vector_cosine=max_vector_cosine,
            second_vector_cosine=second_vector_cosine,
            top1_top2_vector_margin=top1_top2_vector_margin,
            vector_below_minimum=vector_below_minimum,
            trusted_lexical_support=trusted_lexical_route is not None,
            trusted_lexical_route=trusted_lexical_route,
            top_candidate_keyword_rank=top_candidate_keyword_rank,
            top_candidate_vector_rank=top_candidate_vector_rank,
            top_candidate_keyword_score=top_candidate_keyword_score,
            top_candidate_vector_score=top_candidate_vector_score,
            top_candidate_ascii_leaf_heading_anchor=(
                top_candidate_ascii_leaf_heading_anchor
            ),
            semantic_only_ambiguous=semantic_only_ambiguous,
            meaningful_lexical_evidence=meaningful_lexical_evidence,
            lexical_evidence_strength=lexical_evidence_strength,
            weak_bigram_candidate_count=sum(candidate_weak_bigram.values()),
            strong_lexical_candidate_count=meaningful_lexical_candidate_count,
            query_strong_lexical_coverage=query_strong_lexical_coverage,
            top_keyword_margin=top_keyword_margin,
            keyword_vector_top1_agree=keyword_vector_top1_agree,
            top_candidate_complete_heading_match=top_heading_match,
            top_candidate_complete_materialized_technical_match=(
                top_materialized_technical_match
            ),
            top_candidate_rare_cjk_gram_match_count=top_rare_count,
            complete_technical_materialized_candidate_count=(
                complete_technical_materialized_candidate_count
            ),
            unique_matching_weak_bigram_count=len(
                matching_weak_bigram_terms
            ),
            generic_single_weak_lexical_ood=(
                generic_single_weak_lexical_ood
            ),
            lexical_top1_guard_applied=lexical_top1_guard_applied,
            lexical_top1_guard_policy_id=lexical_top1_guard_policy_id,
            query_aspect_count=len(aspects),
            selected_aspect_ids=tuple(sorted(selected_aspect_ids)),
            aspect_coverage_selection_applied=aspect_coverage_selection_applied,
            final_selection_policy_id=(
                "strong-lexical-top1-plus-aspect-coverage"
                if lexical_top1_guard_applied
                and aspect_coverage_selection_applied
                else "strong-lexical-top1"
                if lexical_top1_guard_applied
                else "deterministic-top3-aspect-coverage"
                if aspect_coverage_selection_applied
                else "raw-rrf-stable-tie-break"
            ),
            semantic_dense_certified=semantic_dense_certified,
        ),
    )


def hybrid_rank_with_signals(
    *,
    chunks: Sequence[KnowledgeChunk],
    materializations: Sequence[HybridMaterialization],
    query: str,
    tags: Sequence[str] = (),
    query_vector: Sequence[float],
    top_k: int = 6,
    config: Mapping[str, Any] | None = None,
) -> HybridRankResultV1:
    """Route immutable v1 replay or the current v2 candidate ranker."""

    normalized_config = normalized_retrieval_config(
        config or HYBRID_RETRIEVAL_CONFIG
    )
    if normalized_config["tokenizer"] == LEGACY_HYBRID_RETRIEVAL_CONFIG_V1[
        "tokenizer"
    ]:
        return _hybrid_rank_with_signals_v1(
            chunks=chunks,
            materializations=materializations,
            query=query,
            tags=tags,
            query_vector=query_vector,
            top_k=top_k,
            config=normalized_config,
        )
    return _hybrid_rank_with_signals_v2(
        chunks=chunks,
        materializations=materializations,
        query=query,
        tags=tags,
        query_vector=query_vector,
        top_k=top_k,
        config=normalized_config,
    )


def validate_retrieval_decision_signals_v3(
    signals: RetrievalDecisionSignalsV3,
    *,
    config: Mapping[str, Any],
) -> RetrievalDecisionSignalsV3:
    """Validate v3 audit shape against the exact frozen candidate policy.

    This is intentionally pure and label-free so replay callers can reject a
    tampered decision payload without embedding, network, or evaluator input.
    """

    normalized_config = normalized_retrieval_config(config)
    if not isinstance(signals, RetrievalDecisionSignalsV3):
        raise EmbeddingError("retrieval_decision_signals_v3_invalid")
    if (
        signals.contract_version != RETRIEVAL_DECISION_SIGNALS_CONTRACT_VERSION
        or normalized_config["tokenizer"]
        != HYBRID_RETRIEVAL_CONFIG["tokenizer"]
        or signals.lexical_evidence_strength
        not in {
            "none",
            "weak_bigram",
            "strong_heading",
            "strong_materialized_technical",
            "strong_backticked_ascii_code_alias",
            "backticked_ascii_phrase_literal_dense_exception",
            "strong_rare_cjk_gram",
            "strong_composite",
            "weak_bigram_generic_ood",
        }
        or signals.weak_bigram_candidate_count < 0
        or signals.strong_lexical_candidate_count < 0
        or signals.complete_technical_materialized_candidate_count < 0
        or signals.unique_matching_weak_bigram_count < 0
        or not 0.0 <= signals.query_strong_lexical_coverage <= 1.0
        or signals.query_aspect_count < 0
        or any(not str(value).startswith("aspect-") for value in signals.selected_aspect_ids)
    ):
        raise EmbeddingError("retrieval_decision_signals_v3_invalid")
    if signals.lexical_top1_guard_applied != bool(
        signals.lexical_top1_guard_policy_id
    ):
        raise EmbeddingError("retrieval_decision_signals_v3_invalid")
    if (
        signals.lexical_top1_guard_policy_id is not None
        and signals.lexical_top1_guard_policy_id
        != normalized_config["lexical_ranking"]["strong_top1_protection"]["mode"]
    ):
        raise EmbeddingError("retrieval_decision_signals_v3_invalid")
    if (
        signals.generic_single_weak_lexical_ood
        and (
            signals.meaningful_lexical_evidence
            or signals.complete_technical_materialized_candidate_count != 0
            or signals.positive_keyword_candidate_count != 1
            or signals.weak_bigram_candidate_count != 1
            or signals.unique_matching_weak_bigram_count != 1
            or signals.query_aspect_count != 0
        )
    ):
        raise EmbeddingError("retrieval_decision_signals_v3_invalid")
    return signals


def bm25_rank(
    *,
    chunks: Sequence[KnowledgeChunk],
    materializations: Sequence[HybridMaterialization],
    query: str,
    tags: Sequence[str] = (),
    top_k: int = 6,
    config: Mapping[str, Any] | None = None,
) -> tuple[RetrievalHitV1, ...]:
    normalized_config = normalized_retrieval_config(
        config or HYBRID_RETRIEVAL_CONFIG
    )
    by_identity = {
        (item.chunk_id, item.chunk_version): item for item in materializations
    }
    if len(by_identity) != len(chunks):
        raise EmbeddingError("index_materialization_count_mismatch")
    # Required points are post-retrieval support truth, never retrieval hints.
    query_terms = _tokens_for_config(
        query,
        config=normalized_config,
        query=True,
    )
    document_frequency: Counter[str] = Counter()
    rows: list[tuple[KnowledgeChunk, HybridMaterialization]] = []
    total_length = 0
    for chunk in chunks:
        item = by_identity.get((chunk.chunk_id, chunk.chunk_version))
        if item is None:
            raise EmbeddingError("index_materialization_binding_missing")
        document_frequency.update(item.term_frequencies.keys())
        total_length += item.document_length
        rows.append((chunk, item))
    count = len(rows)
    if count == 0:
        return ()
    average_length = total_length / count if total_length else 1.0
    k1 = float(normalized_config["keyword"]["k1"])
    b = float(normalized_config["keyword"]["b"])
    scored: list[tuple[KnowledgeChunk, float]] = []
    for chunk, item in rows:
        score = 0.0
        for term in query_terms:
            frequency = int(item.term_frequencies.get(term, 0))
            if frequency <= 0:
                continue
            df = int(document_frequency.get(term, 0))
            inverse_document_frequency = math.log(
                1.0 + (count - df + 0.5) / (df + 0.5)
            )
            denominator = frequency + k1 * (
                1.0 - b + b * item.document_length / average_length
            )
            score += inverse_document_frequency * (
                frequency * (k1 + 1.0) / denominator
            )
        if score > 0:
            scored.append((chunk, score))
    scored.sort(
        key=lambda row: (
            -row[1],
            row[0].source_path,
            tuple(row[0].heading_path),
            row[0].occurrence_index,
            row[0].chunk_id,
            row[0].chunk_version,
        )
    )
    rrf_k = int(normalized_config["fusion"]["k"])
    return tuple(
        RetrievalHitV1(
            chunk=KnowledgeChunk(
                **{
                    **chunk.__dict__,
                    "score": round(1.0 / (rrf_k + rank), 8),
                }
            ),
            final_rank=rank,
            final_score=round(1.0 / (rrf_k + rank), 8),
            keyword_rank=rank,
            keyword_score=round(score, 8),
            vector_rank=None,
            vector_score=None,
            rrf_rank=rank,
            rrf_score=round(1.0 / (rrf_k + rank), 8),
        )
        for rank, (chunk, score) in enumerate(
            scored[: max(1, int(top_k))],
            start=1,
        )
    )


def normalized_embedding_signature(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    signature = {str(key): item for key, item in dict(value).items()}
    if (
        signature.get("contract_version")
        != EMBEDDING_SIGNATURE_CONTRACT_VERSION
        or signature.get("provider_role") != "embedding"
    ):
        raise EmbeddingError("embedding_signature_invalid")
    try:
        dimensions = int(signature.get("dimensions"))
    except (TypeError, ValueError) as exc:
        raise EmbeddingError("embedding_dimensions_invalid") from exc
    if dimensions < 1:
        raise EmbeddingError("embedding_dimensions_invalid")
    signature["dimensions"] = dimensions
    _uses_frozen_vector_representation(signature)
    return signature


def _uses_frozen_vector_representation(
    signature: Mapping[str, Any],
) -> bool:
    representation_fields = (
        "vector_score_space",
        "vector_representation",
        "vector_representation_sha256",
    )
    present = [field in signature for field in representation_fields]
    if not any(present):
        return False
    if not all(present):
        raise EmbeddingError("embedding_vector_representation_invalid")
    if (
        int(signature.get("dimensions") or 0) != BGE_MODEL_DIMENSIONS
        or signature.get("vector_score_space") != VECTOR_SCORE_SPACE
        or signature.get("vector_representation")
        != VECTOR_REPRESENTATION
        or signature.get("vector_representation_sha256")
        != VECTOR_REPRESENTATION_SHA256
    ):
        raise EmbeddingError("embedding_vector_representation_invalid")
    return True


def normalized_retrieval_config(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return one of the immutable, explicitly supported configurations.

    Config values are part of the materialisation and candidate signatures.
    Exact recursive type comparison prevents e.g. ``0`` and ``0.0`` from
    being treated as interchangeable policy values.  The only accepted legacy
    configurations are literal v1/v2/v3 snapshots above; every newly built
    hybrid index receives the v7 phrase-safe successor.
    """

    try:
        config = json.loads(json.dumps(dict(value), sort_keys=True))
    except (TypeError, ValueError) as exc:
        raise EmbeddingError("retrieval_config_invalid") from exc
    for expected in (
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V2,
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V3,
        HYBRID_RETRIEVAL_CONFIG,
    ):
        if _frozen_config_equal(config, expected):
            return config
    raise EmbeddingError("retrieval_config_invalid")


def _frozen_config_equal(actual: Any, expected: Any) -> bool:
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, Mapping):
        return set(actual) == set(expected) and all(
            _frozen_config_equal(actual[key], expected[key])
            for key in expected
        )
    if isinstance(expected, (tuple, list)):
        return len(actual) == len(expected) and all(
            _frozen_config_equal(left, right)
            for left, right in zip(actual, expected, strict=True)
        )
    return actual == expected


def validate_embedding_retrieval_pair(
    embedding_signature: Mapping[str, Any],
    retrieval_config: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind the frozen composed-vector score space to its provider signature."""

    signature = normalized_embedding_signature(embedding_signature)
    config = normalized_retrieval_config(retrieval_config)
    vector = config["vector"]
    if (
        not _uses_frozen_vector_representation(signature)
        or signature["vector_score_space"] != vector["score_space"]
        or signature["vector_representation"] != vector["representation"]
        or signature["vector_representation_sha256"]
        != vector["representation_sha256"]
    ):
        raise EmbeddingError(
            "embedding_retrieval_representation_mismatch"
        )
    return signature, config


def validate_embedding_vector(
    vector: Sequence[float],
    *,
    dimensions: int,
) -> list[float]:
    if len(vector) != dimensions:
        raise EmbeddingError("embedding_dimensions_mismatch")
    normalized = [float(value) for value in vector]
    if any(not math.isfinite(value) for value in normalized):
        raise EmbeddingError("embedding_vector_non_finite")
    norm = math.sqrt(sum(value * value for value in normalized))
    if not math.isclose(norm, 1.0, rel_tol=1e-4, abs_tol=1e-4):
        raise EmbeddingError("embedding_vector_not_normalized")
    return normalized


def _float32(value: float) -> float:
    try:
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]
    except (OverflowError, struct.error, TypeError, ValueError) as exc:
        raise EmbeddingError("embedding_vector_non_finite") from exc


def serialize_embedding_vector(vector: Sequence[float]) -> bytes:
    normalized = [float(value) for value in vector]
    return struct.pack(f"<{len(normalized)}f", *normalized)


def deserialize_embedding_vector(blob: bytes, *, dimensions: int) -> tuple[float, ...]:
    expected = dimensions * 4
    if len(blob) != expected:
        raise EmbeddingError("embedding_vector_bytes_invalid")
    return tuple(struct.unpack(f"<{dimensions}f", blob))


def query_sha256(query: str) -> str:
    return hashlib.sha256(str(query).encode("utf-8")).hexdigest()


def elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 3)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
