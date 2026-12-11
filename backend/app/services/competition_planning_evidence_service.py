"""Fail-closed planning-to-canonical-evidence binding for the competition demo.

This module is deliberately narrow.  It may only select verified chunks from
the exact active demo index/release pinned into the server-owned task marker.
It never performs a Provider call and never treats an unrelated citation as a
substitute for a planned controlled knowledge tag.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.knowledge import (
    CanonicalChunk,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeIndexPointer,
)
from app.schemas.personalized_rag import COMMON_RAG_TAGS, PERSONA_COMPLETION_TAGS
from app.services.knowledge_term_policy import point_supported_by_blob


COMPETITION_KNOWLEDGE_BINDING_CONTRACT_VERSION = "competition.knowledge-binding.v1"
COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION = (
    "competition.planning-evidence-cover.v1"
)

_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
_KNOWLEDGE_BASE_VERSION = "competition-rag-v1"
_DATA_SCOPE = "demo"
_INDEX_KEY = "competition-keyword-v1"
_MAX_CHAPTER_REFS = 3
_MAX_SUPPLEMENTAL_CHUNKS = 12

_BINDING_KEYS = frozenset(
    {
        "contract_version",
        "knowledge_base_id",
        "knowledge_base_version",
        "data_scope",
        "index_key",
        "index_version_id",
        "index_pointer_revision",
        "release_id",
        "release_revision",
        "release_pointer_revision",
    }
)

# Compound expressions are intentional: strict support requires every anchor
# in one canonical chunk.  Broad single-word aliases are not accepted here.
CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS: dict[str, tuple[str, ...]] = {
    "rag_overview": ("检索增强生成 资料不足",),
    "document_loading": ("资料 登记",),
    "text_chunking": ("切分 标题路径",),
    "vector_embedding": ("向量检索 索引版本",),
    "retrieval": ("检索 候选片段",),
    "prompt_assembly": ("受控资料 组织回答",),
    "answer_generation": ("生成 受约束内容",),
    "source_attribution_display": ("实际引用 可追溯",),
    "effect_evaluation": ("指标 分子 分母",),
    "service_deployment": ("API 错误处理 部署",),
    "knowledge_operations": ("索引 发布 审计",),
    "permission_boundaries": ("适用对象 敏感级别",),
}

_EXPECTED_CONTROLLED_TAGS = frozenset(COMMON_RAG_TAGS).union(
    *(frozenset(tags) for tags in PERSONA_COMPLETION_TAGS.values())
)
if frozenset(CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS) != _EXPECTED_CONTROLLED_TAGS:
    raise RuntimeError("competition_controlled_support_policy_incomplete")


class CompetitionPlanningEvidenceError(ValueError):
    """A privacy-safe, fixed-code competition evidence refusal."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def build_competition_knowledge_binding(readiness: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize either readiness output or an already-normalized binding."""

    if not isinstance(readiness, Mapping):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_binding_invalid"
        )
    candidate = {
        "contract_version": COMPETITION_KNOWLEDGE_BINDING_CONTRACT_VERSION,
        "knowledge_base_id": readiness.get("knowledge_base_id"),
        "knowledge_base_version": readiness.get("knowledge_base_version"),
        "data_scope": readiness.get("data_scope"),
        "index_key": readiness.get("index_key"),
        "index_version_id": readiness.get("index_version_id"),
        "index_pointer_revision": readiness.get("index_pointer_revision"),
        "release_id": readiness.get("release_id"),
        "release_revision": readiness.get("release_revision"),
        "release_pointer_revision": readiness.get("release_pointer_revision"),
    }
    supplied_contract = readiness.get("contract_version")
    if set(readiness) == _BINDING_KEYS and (
        supplied_contract != COMPETITION_KNOWLEDGE_BINDING_CONTRACT_VERSION
    ):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_binding_invalid"
        )
    if not valid_competition_knowledge_binding_shape(candidate):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_binding_invalid"
        )
    return candidate


def valid_competition_knowledge_binding_shape(value: Any) -> bool:
    """Return whether ``value`` is one exact, safe binding object."""

    if not isinstance(value, Mapping) or set(value) != _BINDING_KEYS:
        return False
    if (
        value.get("contract_version")
        != COMPETITION_KNOWLEDGE_BINDING_CONTRACT_VERSION
        or value.get("knowledge_base_id") != _KNOWLEDGE_BASE_ID
        or value.get("knowledge_base_version") != _KNOWLEDGE_BASE_VERSION
        or value.get("data_scope") != _DATA_SCOPE
        or value.get("index_key") != _INDEX_KEY
    ):
        return False
    return all(
        _positive_int(value.get(key)) is not None
        for key in (
            "index_version_id",
            "index_pointer_revision",
            "release_id",
            "release_revision",
            "release_pointer_revision",
        )
    )


def assert_competition_knowledge_binding(
    db: Session,
    *,
    task: Any,
    authority: Any | None = None,
) -> dict[str, Any]:
    """Revalidate the task pin against the current index and release pointers."""

    options = getattr(task, "generation_options", None)
    marker = options.get("_competition_demo") if isinstance(options, Mapping) else None
    raw_binding = marker.get("knowledge_binding") if isinstance(marker, Mapping) else None
    if not valid_competition_knowledge_binding_shape(raw_binding):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_binding_invalid"
        )
    binding = dict(raw_binding)
    if authority is not None and (
        getattr(authority, "knowledge_base_id", None) != _KNOWLEDGE_BASE_ID
        or getattr(authority, "data_scope", None) != _DATA_SCOPE
        or getattr(authority, "index_key", None) != _INDEX_KEY
    ):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_binding_invalid"
        )

    index_pointer = db.scalar(
        select(KnowledgeIndexPointer).where(
            KnowledgeIndexPointer.knowledge_base_id == _KNOWLEDGE_BASE_ID,
            KnowledgeIndexPointer.data_scope == _DATA_SCOPE,
            KnowledgeIndexPointer.index_key == _INDEX_KEY,
        )
    )
    index = db.get(IndexVersion, binding["index_version_id"])
    release_pointer = db.scalar(
        select(ContentReleasePointer).where(
            ContentReleasePointer.knowledge_base_id == _KNOWLEDGE_BASE_ID,
            ContentReleasePointer.data_scope == _DATA_SCOPE,
        )
    )
    release = db.get(ContentRelease, binding["release_id"])
    if (
        index_pointer is None
        or index_pointer.active_index_version_id != binding["index_version_id"]
        or index_pointer.revision != binding["index_pointer_revision"]
        or index is None
        or index.knowledge_base_id != _KNOWLEDGE_BASE_ID
        or index.data_scope != _DATA_SCOPE
        or index.index_key != _INDEX_KEY
        or index.status != "validated"
        or index.signature_complete is not True
        or index.validated_at is None
        or release_pointer is None
        or release_pointer.active_release_id != binding["release_id"]
        or release_pointer.revision != binding["release_pointer_revision"]
        or release is None
        or release.status != "published"
        or release.knowledge_base_id != _KNOWLEDGE_BASE_ID
        or release.knowledge_base_version != _KNOWLEDGE_BASE_VERSION
        or release.data_scope != _DATA_SCOPE
        or release.index_version_id != binding["index_version_id"]
        or release.release_revision != binding["release_revision"]
    ):
        raise CompetitionPlanningEvidenceError(
            "competition_knowledge_authority_drift"
        )
    return binding


def bind_competition_planning_evidence(
    db: Session,
    *,
    task: Any,
    planning: Mapping[str, Any],
    retrieval: Mapping[str, Any],
    authority: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Select the minimal verified active-index cover before content dispatch."""

    binding = assert_competition_knowledge_binding(
        db, task=task, authority=authority
    )
    _assert_initial_retrieval(retrieval)
    chapters = _planning_chapters(planning)
    if not chapters:
        _coverage_error()

    authoritative = _authoritative_chunks(
        db,
        authority=authority,
        index_version_id=binding["index_version_id"],
    )
    authoritative_by_identity = {
        _chunk_identity(chunk): chunk for chunk in authoritative
    }
    initial_chunks = _validated_initial_chunks(
        retrieval, authoritative_by_identity=authoritative_by_identity
    )
    initial_identities = [_chunk_identity(chunk) for chunk in initial_chunks]
    initial_rank = {identity: rank for rank, identity in enumerate(initial_identities)}
    ordered_candidates = sorted(
        authoritative,
        key=lambda chunk: (
            0 if _chunk_identity(chunk) in initial_rank else 1,
            initial_rank.get(_chunk_identity(chunk), 0),
            *_chunk_identity(chunk),
        ),
    )
    support = {
        _chunk_identity(chunk): _supported_tags(chunk)
        for chunk in ordered_candidates
    }

    chapter_bindings: list[dict[str, Any]] = []
    selected_identities: list[tuple[str, str, str]] = []
    all_required_tags: set[str] = set()
    for chapter in chapters:
        chapter_id = chapter["chapter_id"]
        required_tags = chapter["knowledge_tags"]
        all_required_tags.update(required_tags)
        selected = _minimal_cover(
            ordered_candidates,
            support=support,
            required_tags=set(required_tags),
        )
        if selected is None:
            _coverage_error()
        selected_refs: list[dict[str, Any]] = []
        covered_tags: set[str] = set()
        for chunk in selected:
            identity = _chunk_identity(chunk)
            supported_tags = sorted(support[identity].intersection(required_tags))
            if not supported_tags:
                _coverage_error()
            covered_tags.update(supported_tags)
            if identity not in selected_identities:
                selected_identities.append(identity)
            selected_refs.append(
                {
                    "chunk_id": identity[0],
                    "chunk_version": identity[1],
                    "content_sha256": identity[2],
                    "supported_tags": supported_tags,
                }
            )
        if covered_tags != set(required_tags):
            _coverage_error()
        chapter_bindings.append(
            {
                "chapter_id": chapter_id,
                "required_tags": list(required_tags),
                "covered_tags": sorted(covered_tags),
                "missing_tags": [],
                "selected_refs": selected_refs,
            }
        )

    initial_set = set(initial_identities)
    supplemental_identities = sorted(
        identity for identity in selected_identities if identity not in initial_set
    )
    if len(supplemental_identities) > _MAX_SUPPLEMENTAL_CHUNKS:
        _coverage_error()
    effective_identities = [
        *initial_identities,
        *(identity for identity in supplemental_identities if identity not in initial_set),
    ]
    effective_chunks = [authoritative_by_identity[identity] for identity in effective_identities]

    receipt = seal_competition_planning_evidence_receipt(
        {
            "contract_version": COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
            "status": "covered",
            "knowledge_binding_sha256": _canonical_sha256(binding),
            "planning_sha256": _planning_sha256(chapters),
            "initial_refs": [_identity_ref(identity) for identity in initial_identities],
            "supplemental_refs": [
                _identity_ref(identity) for identity in supplemental_identities
            ],
            "effective_refs": [_identity_ref(identity) for identity in effective_identities],
            "required_tags": sorted(all_required_tags),
            "covered_tags": sorted(all_required_tags),
            "missing_tags": [],
            "chapter_bindings": chapter_bindings,
        }
    )
    planning_output = dict(planning)
    retrieval_output = dict(retrieval)
    planning_output["competition_evidence_coverage"] = copy.deepcopy(receipt)
    retrieval_output.update(
        {
            "retrieved_chunks": copy.deepcopy(effective_chunks),
            "retrieved_chunk_ids": [item[0] for item in effective_identities],
            "references": [_public_reference(chunk) for chunk in effective_chunks],
            "competition_evidence_coverage": copy.deepcopy(receipt),
        }
    )
    # Detect a pointer swap between reading the authority and sealing the receipt.
    assert_competition_knowledge_binding(db, task=task, authority=authority)
    return planning_output, retrieval_output


def verify_competition_planning_evidence(
    db: Session,
    *,
    task: Any,
    planning: Mapping[str, Any],
    retrieval: Mapping[str, Any],
    authority: Any | None = None,
) -> dict[str, Any]:
    """Recompute and compare the sealed receipt, support, and DB membership."""

    binding = assert_competition_knowledge_binding(
        db, task=task, authority=authority
    )
    if authority is None:
        from app.services.knowledge_authority import DatabaseKnowledgeAuthority

        authority = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=_KNOWLEDGE_BASE_ID,
            data_scope=_DATA_SCOPE,
            index_key=_INDEX_KEY,
        )
    planning_receipt = planning.get("competition_evidence_coverage")
    retrieval_receipt = retrieval.get("competition_evidence_coverage")
    if (
        not isinstance(planning_receipt, Mapping)
        or not isinstance(retrieval_receipt, Mapping)
        or dict(planning_receipt) != dict(retrieval_receipt)
        or not valid_competition_planning_evidence_receipt(planning_receipt)
    ):
        _receipt_error()

    initial_refs = planning_receipt.get("initial_refs")
    raw_effective = retrieval.get("retrieved_chunks")
    if not _is_mapping_sequence(initial_refs) or not _is_mapping_sequence(raw_effective):
        _receipt_error()
    effective_by_identity: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    for raw_chunk in raw_effective:
        identity = _chunk_identity(raw_chunk)
        if not all(identity) or identity in effective_by_identity:
            _receipt_error()
        effective_by_identity[identity] = raw_chunk
    try:
        initial_chunks = [
            effective_by_identity[_ref_identity(ref)] for ref in initial_refs
        ]
    except (KeyError, TypeError):
        _receipt_error()

    reconstructed = dict(retrieval)
    reconstructed.pop("competition_evidence_coverage", None)
    reconstructed["retrieved_chunks"] = initial_chunks
    reconstructed["retrieved_chunk_ids"] = [
        _chunk_identity(chunk)[0] for chunk in initial_chunks
    ]
    planning_without_receipt = dict(planning)
    planning_without_receipt.pop("competition_evidence_coverage", None)
    try:
        expected_planning, expected_retrieval = bind_competition_planning_evidence(
            db,
            task=task,
            planning=planning_without_receipt,
            retrieval=reconstructed,
            authority=authority,
        )
    except CompetitionPlanningEvidenceError as exc:
        if exc.code == "competition_knowledge_authority_drift":
            raise
        _receipt_error()
    expected_receipt = expected_planning["competition_evidence_coverage"]
    expected_chunks = expected_retrieval["retrieved_chunks"]
    if (
        dict(planning_receipt) != expected_receipt
        or [_chunk_identity(chunk) for chunk in raw_effective]
        != [_chunk_identity(chunk) for chunk in expected_chunks]
    ):
        _receipt_error()

    chunks_by_identity = {
        _chunk_identity(chunk): copy.deepcopy(chunk) for chunk in expected_chunks
    }
    chunks_by_chapter: dict[str, list[dict[str, Any]]] = {}
    for chapter_binding in expected_receipt["chapter_bindings"]:
        chunks_by_chapter[chapter_binding["chapter_id"]] = [
            chunks_by_identity[_ref_identity(ref)]
            for ref in chapter_binding["selected_refs"]
        ]
    return {
        "binding": binding,
        "receipt": copy.deepcopy(expected_receipt),
        "retrieved_chunks": copy.deepcopy(expected_chunks),
        "chunks_by_chapter": chunks_by_chapter,
    }


def seal_competition_planning_evidence_receipt(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a canonical receipt with its self-hash (also useful in tests)."""

    receipt = copy.deepcopy(dict(value))
    receipt.pop("receipt_sha256", None)
    receipt["receipt_sha256"] = _canonical_sha256(receipt)
    return receipt


def valid_competition_planning_evidence_receipt(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    supplied = value.get("receipt_sha256")
    if not isinstance(supplied, str) or len(supplied) != 64:
        return False
    unsigned = dict(value)
    unsigned.pop("receipt_sha256", None)
    return (
        value.get("contract_version")
        == COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION
        and value.get("status") == "covered"
        and value.get("missing_tags") == []
        and _canonical_sha256(unsigned) == supplied
    )


def _assert_initial_retrieval(retrieval: Mapping[str, Any]) -> None:
    trace = retrieval.get("retrieval_trace")
    chunks = retrieval.get("retrieved_chunks")
    if (
        not isinstance(retrieval, Mapping)
        or retrieval.get("knowledge_base_id") != _KNOWLEDGE_BASE_ID
        or retrieval.get("knowledge_base_version") != _KNOWLEDGE_BASE_VERSION
        or retrieval.get("data_scope") != _DATA_SCOPE
        or retrieval.get("manifest_status") != "verified"
        or retrieval.get("fallback_used") is not False
        or retrieval.get("knowledge_insufficient") is not False
        or not isinstance(trace, Mapping)
        or trace.get("support_mode") != "canonical-lexical-query"
        or trace.get("fallback_used") is not False
        or not _is_mapping_sequence(chunks)
        or not chunks
    ):
        _coverage_error()


def _planning_chapters(planning: Mapping[str, Any]) -> list[dict[str, Any]]:
    modules = planning.get("modules")
    if not isinstance(modules, Sequence) or isinstance(modules, (str, bytes, bytearray)):
        _coverage_error()
    chapters: list[dict[str, Any]] = []
    seen: set[str] = set()
    for module in modules:
        raw_chapters = module.get("chapters") if isinstance(module, Mapping) else None
        if not isinstance(raw_chapters, Sequence) or isinstance(
            raw_chapters, (str, bytes, bytearray)
        ):
            _coverage_error()
        for chapter in raw_chapters:
            if not isinstance(chapter, Mapping):
                _coverage_error()
            chapter_id = str(chapter.get("chapter_id") or "").strip()
            raw_tags = chapter.get("knowledge_tags")
            if not isinstance(raw_tags, Sequence) or isinstance(
                raw_tags, (str, bytes, bytearray)
            ):
                _coverage_error()
            tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
            if (
                not chapter_id
                or chapter_id in seen
                or not tags
                or len(tags) != len(set(tags))
                or any(tag not in CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS for tag in tags)
            ):
                _coverage_error()
            seen.add(chapter_id)
            chapters.append({"chapter_id": chapter_id, "knowledge_tags": tags})
    return chapters


def _authoritative_chunks(
    db: Session,
    *,
    authority: Any,
    index_version_id: int,
) -> list[dict[str, Any]]:
    try:
        raw_chunks = authority.list_chunks()
    except Exception as exc:
        raise CompetitionPlanningEvidenceError(
            "competition_planning_canonical_tag_coverage_missing"
        ) from exc
    if not isinstance(raw_chunks, Sequence) or isinstance(
        raw_chunks, (str, bytes, bytearray)
    ):
        _coverage_error()
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in raw_chunks:
        chunk = _chunk_dict(raw)
        identity = _chunk_identity(chunk)
        if (
            not all(identity)
            or identity in seen
            or not _empty_reasons_sequence(chunk.get("verification_reasons"))
        ):
            _coverage_error()
        row = db.scalar(
            select(CanonicalChunk)
            .join(
                IndexDocumentVersion,
                IndexDocumentVersion.document_version_id
                == CanonicalChunk.document_version_id,
            )
            .where(
                IndexDocumentVersion.index_version_id == index_version_id,
                CanonicalChunk.knowledge_base_id == _KNOWLEDGE_BASE_ID,
                CanonicalChunk.knowledge_base_version == _KNOWLEDGE_BASE_VERSION,
                CanonicalChunk.data_scope == _DATA_SCOPE,
                CanonicalChunk.chunk_id == identity[0],
                CanonicalChunk.chunk_version == identity[1],
                CanonicalChunk.content_sha256 == identity[2],
                CanonicalChunk.verification_status == "verified",
            )
        )
        if (
            row is None
            or not _empty_db_reasons(row.verification_reasons)
            or chunk.get("knowledge_base_id") != _KNOWLEDGE_BASE_ID
            or chunk.get("knowledge_base_version") != _KNOWLEDGE_BASE_VERSION
            or chunk.get("verification_status") != "verified"
        ):
            _coverage_error()
        seen.add(identity)
        result.append(chunk)
    if not result:
        _coverage_error()
    return result


def _validated_initial_chunks(
    retrieval: Mapping[str, Any],
    *,
    authoritative_by_identity: Mapping[tuple[str, str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in retrieval["retrieved_chunks"]:
        if (
            raw.get("knowledge_base_id") != _KNOWLEDGE_BASE_ID
            or raw.get("knowledge_base_version") != _KNOWLEDGE_BASE_VERSION
            or raw.get("verification_status") != "verified"
            or not _empty_reasons_sequence(raw.get("verification_reasons"))
        ):
            _coverage_error()
        identity = _chunk_identity(raw)
        chunk = authoritative_by_identity.get(identity)
        if chunk is None or identity in seen:
            _coverage_error()
        seen.add(identity)
        result.append(chunk)
    return result


def _minimal_cover(
    chunks: Sequence[Mapping[str, Any]],
    *,
    support: Mapping[tuple[str, str, str], set[str]],
    required_tags: set[str],
) -> tuple[Mapping[str, Any], ...] | None:
    candidates = [
        chunk
        for chunk in chunks
        if support[_chunk_identity(chunk)].intersection(required_tags)
    ]
    for count in range(1, min(_MAX_CHAPTER_REFS, len(candidates)) + 1):
        for selected in combinations(candidates, count):
            covered = set().union(
                *(support[_chunk_identity(chunk)] for chunk in selected)
            )
            if required_tags <= covered:
                return selected
    return None


def _supported_tags(chunk: Mapping[str, Any]) -> set[str]:
    blob = " ".join(
        (str(chunk.get("content") or ""), str(chunk.get("excerpt") or ""))
    )
    return {
        tag
        for tag, expressions in CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS.items()
        if any(point_supported_by_blob(expression, blob) for expression in expressions)
    }


def _chunk_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return copy.deepcopy(dict(value))
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        result = to_dict()
        if isinstance(result, Mapping):
            return copy.deepcopy(dict(result))
    _coverage_error()


def _chunk_identity(value: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        str(value.get("chunk_id") or "").strip(),
        str(value.get("chunk_version") or "").strip(),
        str(value.get("content_sha256") or "").strip(),
    )


def _identity_ref(identity: tuple[str, str, str]) -> dict[str, str]:
    return {
        "chunk_id": identity[0],
        "chunk_version": identity[1],
        "content_sha256": identity[2],
    }


def _ref_identity(value: Mapping[str, Any]) -> tuple[str, str, str]:
    return _chunk_identity(value)


def _public_reference(chunk: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "title": str(chunk.get("heading") or chunk.get("document_title") or ""),
        "source": "markdown",
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "chunk_version": str(chunk.get("chunk_version") or ""),
        "source_path": str(chunk.get("source_path") or ""),
        "document_title": str(chunk.get("document_title") or ""),
        "verification_status": "verified",
        "verification_reasons": [],
    }


def _planning_sha256(chapters: Sequence[Mapping[str, Any]]) -> str:
    return _canonical_sha256(
        [
            {
                "chapter_id": chapter["chapter_id"],
                "knowledge_tags": list(chapter["knowledge_tags"]),
            }
            for chapter in chapters
        ]
    )


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _is_mapping_sequence(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and all(isinstance(item, Mapping) for item in value)
    )


def _empty_reasons_sequence(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and not value
    )


def _empty_db_reasons(value: Any) -> bool:
    return value is None or _empty_reasons_sequence(value)


def _coverage_error() -> None:
    raise CompetitionPlanningEvidenceError(
        "competition_planning_canonical_tag_coverage_missing"
    )


def _receipt_error() -> None:
    raise CompetitionPlanningEvidenceError(
        "competition_planning_evidence_receipt_invalid"
    )
