"""Per-item canonical evidence binding for competition assessment output.

Only already-planned, verified chapter references are eligible.  The binder
selects a deterministic minimal exact cover for each assessment item and never
uses an unrelated spare reference as a fallback.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

from app.services.competition_planning_evidence_service import (
    CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
    valid_competition_planning_evidence_receipt,
)
from app.services.knowledge_term_policy import point_supported_by_blob


COMPETITION_ASSESSMENT_EVIDENCE_CONTRACT_VERSION = (
    "competition.assessment-evidence-cover.v1"
)
_MAX_ITEM_REFS = 8
_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
_KNOWLEDGE_BASE_VERSION = "competition-rag-v1"
_DATA_SCOPE = "demo"
_ITEM_COLLECTIONS = (
    ("quiz", "quiz_questions", "question_id"),
    ("short_answer", "short_answer_questions", "question_id"),
    ("practice", "practice_tasks", "task_id"),
)


class CompetitionAssessmentEvidenceError(ValueError):
    """A privacy-safe, fixed-code assessment evidence refusal."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def bind_competition_assessment_evidence(
    *,
    assessment: Mapping[str, Any],
    planning_receipt: Mapping[str, Any],
    verified_chunks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Attach a 1..8 minimal canonical cover to every assessment item."""

    if not valid_competition_planning_evidence_receipt(planning_receipt):
        _coverage_error()
    planned_identities = _planned_identities(planning_receipt)
    planned_tags = _controlled_tags(planning_receipt.get("required_tags"))
    chunks = _validated_chunks(
        verified_chunks,
        planned_identities=planned_identities,
    )
    support = {_identity(chunk): _supported_tags(chunk) for chunk in chunks}

    output = copy.deepcopy(dict(assessment))
    item_bindings: list[dict[str, Any]] = []
    union_identities: list[tuple[str, str, str]] = []
    all_required_tags: set[str] = set()
    seen_item_ids: set[str] = set()
    for item_type, collection_key, id_key in _ITEM_COLLECTIONS:
        raw_items = output.get(collection_key)
        if not _mapping_sequence(raw_items):
            _coverage_error()
        for raw_item in raw_items:
            item_id = str(raw_item.get(id_key) or "").strip()
            required_tags = _controlled_tags(raw_item.get("knowledge_tags"))
            if (
                not item_id
                or item_id in seen_item_ids
                or not required_tags
                or not set(required_tags) <= set(planned_tags)
            ):
                _coverage_error()
            seen_item_ids.add(item_id)
            all_required_tags.update(required_tags)
            selected = _minimal_cover(
                chunks,
                support=support,
                required_tags=set(required_tags),
            )
            if selected is None:
                _coverage_error()
            selected_refs: list[dict[str, Any]] = []
            covered_tags: set[str] = set()
            item_references: list[dict[str, Any]] = []
            for chunk in selected:
                identity = _identity(chunk)
                supported_tags = sorted(support[identity].intersection(required_tags))
                if not supported_tags:
                    _coverage_error()
                covered_tags.update(supported_tags)
                if identity not in union_identities:
                    union_identities.append(identity)
                selected_refs.append(
                    {
                        **_identity_ref(identity),
                        "supported_tags": supported_tags,
                    }
                )
                item_references.append(_public_reference(chunk))
            if covered_tags != set(required_tags):
                _coverage_error()
            raw_item["used_chunk_ids"] = [
                _identity(chunk)[0] for chunk in selected
            ]
            raw_item["knowledge_references"] = item_references
            raw_item["knowledge_insufficient"] = False
            item_bindings.append(
                {
                    "item_type": item_type,
                    "item_id": item_id,
                    "required_tags": list(required_tags),
                    "covered_tags": sorted(covered_tags),
                    "missing_tags": [],
                    "selected_refs": selected_refs,
                }
            )

    if not item_bindings:
        _coverage_error()
    chunks_by_identity = {_identity(chunk): chunk for chunk in chunks}
    output["used_chunk_ids"] = [identity[0] for identity in union_identities]
    output["knowledge_references"] = [
        _public_reference(chunks_by_identity[identity])
        for identity in union_identities
    ]
    output["knowledge_insufficient"] = False
    receipt = seal_competition_assessment_evidence_receipt(
        {
            "contract_version": COMPETITION_ASSESSMENT_EVIDENCE_CONTRACT_VERSION,
            "status": "covered",
            "planning_receipt_sha256": planning_receipt["receipt_sha256"],
            "assessment_items_sha256": _items_sha256(output),
            "required_tags": sorted(all_required_tags),
            "covered_tags": sorted(all_required_tags),
            "missing_tags": [],
            "effective_refs": [_identity_ref(identity) for identity in union_identities],
            "item_bindings": item_bindings,
        }
    )
    output["competition_assessment_evidence"] = receipt
    return output


def verify_competition_assessment_evidence(
    *,
    assessment: Mapping[str, Any],
    planning_receipt: Mapping[str, Any],
    verified_chunks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Rebind and exact-compare one sealed assessment evidence result."""

    receipt = assessment.get("competition_assessment_evidence")
    if not _valid_receipt(receipt):
        _receipt_error()
    unsigned = copy.deepcopy(dict(assessment))
    unsigned.pop("competition_assessment_evidence", None)
    unsigned.pop("knowledge_references", None)
    unsigned.pop("used_chunk_ids", None)
    unsigned.pop("knowledge_insufficient", None)
    for _item_type, collection_key, _id_key in _ITEM_COLLECTIONS:
        raw_items = unsigned.get(collection_key)
        if not _mapping_sequence(raw_items):
            _receipt_error()
        for item in raw_items:
            item.pop("knowledge_references", None)
            item.pop("used_chunk_ids", None)
            item.pop("knowledge_insufficient", None)
    try:
        expected = bind_competition_assessment_evidence(
            assessment=unsigned,
            planning_receipt=planning_receipt,
            verified_chunks=verified_chunks,
        )
    except CompetitionAssessmentEvidenceError:
        _receipt_error()
    if dict(assessment) != expected:
        _receipt_error()
    return copy.deepcopy(expected["competition_assessment_evidence"])


def _planned_identities(receipt: Mapping[str, Any]) -> tuple[tuple[str, str, str], ...]:
    raw = receipt.get("effective_refs")
    if not _mapping_sequence(raw) or not raw:
        _coverage_error()
    identities = tuple(_identity(item) for item in raw)
    if any(not all(identity) for identity in identities) or len(set(identities)) != len(
        identities
    ):
        _coverage_error()
    return identities


def _validated_chunks(
    values: Sequence[Mapping[str, Any]],
    *,
    planned_identities: Sequence[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    if not _mapping_sequence(values) or not values:
        _coverage_error()
    planned = set(planned_identities)
    chunks: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in values:
        identity = _identity(raw)
        reasons = raw.get("verification_reasons")
        if (
            not all(identity)
            or identity not in planned
            or identity in seen
            or raw.get("knowledge_base_id") != _KNOWLEDGE_BASE_ID
            or raw.get("knowledge_base_version") != _KNOWLEDGE_BASE_VERSION
            or (
                "data_scope" in raw
                and raw.get("data_scope") != _DATA_SCOPE
            )
            or raw.get("verification_status") != "verified"
            or not isinstance(reasons, Sequence)
            or isinstance(reasons, (str, bytes, bytearray))
            or list(reasons)
        ):
            _coverage_error()
        seen.add(identity)
        chunks.append(copy.deepcopy(dict(raw)))
    if seen != planned:
        _coverage_error()
    return chunks


def _controlled_tags(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        _coverage_error()
    tags = [str(tag).strip() for tag in value if str(tag).strip()]
    if (
        not tags
        or len(tags) != len(set(tags))
        or any(tag not in CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS for tag in tags)
    ):
        _coverage_error()
    return tags


def _minimal_cover(
    chunks: Sequence[Mapping[str, Any]],
    *,
    support: Mapping[tuple[str, str, str], set[str]],
    required_tags: set[str],
) -> tuple[Mapping[str, Any], ...] | None:
    candidates = [
        chunk for chunk in chunks if support[_identity(chunk)].intersection(required_tags)
    ]
    for count in range(1, min(_MAX_ITEM_REFS, len(candidates)) + 1):
        for selected in combinations(candidates, count):
            covered = set().union(*(support[_identity(chunk)] for chunk in selected))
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


def _items_sha256(assessment: Mapping[str, Any]) -> str:
    items: list[dict[str, Any]] = []
    for item_type, collection_key, id_key in _ITEM_COLLECTIONS:
        for item in assessment.get(collection_key) or []:
            items.append(
                {
                    "item_type": item_type,
                    "item_id": item[id_key],
                    "knowledge_tags": list(item["knowledge_tags"]),
                    "used_chunk_ids": list(item["used_chunk_ids"]),
                }
            )
    return _canonical_sha256(items)


def _identity(value: Mapping[str, Any]) -> tuple[str, str, str]:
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


def _public_reference(chunk: Mapping[str, Any]) -> dict[str, Any]:
    """Project citation metadata without copying canonical source content."""

    return {
        "knowledge_base_id": str(chunk.get("knowledge_base_id") or ""),
        "knowledge_base_version": str(chunk.get("knowledge_base_version") or ""),
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "chunk_version": str(chunk.get("chunk_version") or ""),
        "title": str(chunk.get("heading") or chunk.get("document_title") or ""),
        "document_title": str(chunk.get("document_title") or ""),
        "source_path": str(chunk.get("source_path") or ""),
        "heading_path": [str(value) for value in chunk.get("heading_path") or []],
        "occurrence_index": int(chunk.get("occurrence_index") or 1),
        "parser_version": str(chunk.get("parser_version") or ""),
        "source_version": str(chunk.get("source_version") or ""),
        "content_sha256": str(chunk.get("content_sha256") or ""),
        "verification_status": "verified",
        "verification_reasons": [],
        "knowledge_tags": [str(value) for value in chunk.get("knowledge_tags") or []],
        "excerpt": str(chunk.get("excerpt") or ""),
    }


def _mapping_sequence(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and all(isinstance(item, Mapping) for item in value)
    )


def seal_competition_assessment_evidence_receipt(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    """Return one canonical assessment receipt with its self-hash."""

    receipt = copy.deepcopy(dict(value))
    receipt.pop("receipt_sha256", None)
    receipt["receipt_sha256"] = _canonical_sha256(receipt)
    return receipt


def _valid_receipt(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    supplied = value.get("receipt_sha256")
    unsigned = dict(value)
    unsigned.pop("receipt_sha256", None)
    return (
        value.get("contract_version")
        == COMPETITION_ASSESSMENT_EVIDENCE_CONTRACT_VERSION
        and value.get("status") == "covered"
        and value.get("missing_tags") == []
        and isinstance(supplied, str)
        and len(supplied) == 64
        and _canonical_sha256(unsigned) == supplied
    )


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _coverage_error() -> None:
    raise CompetitionAssessmentEvidenceError(
        "competition_assessment_canonical_tag_coverage_missing"
    )


def _receipt_error() -> None:
    raise CompetitionAssessmentEvidenceError(
        "competition_assessment_evidence_receipt_invalid"
    )
