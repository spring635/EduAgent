import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


GENERIC_DOMAIN_TOKENS = frozenset({"rag"})
MIN_REQUIRED_ANCHOR_COVERAGE = 1.0
MIN_TOKEN_LENGTH = 2
MIN_QUERY_COVERAGE = 0.15
MIN_CHUNK_SCORE = 1.0
# Bump this value whenever strict canonical support semantics change. Retrieval
# run idempotency and replay bind to it so an immutable run cannot silently
# acquire a different refusal decision after a deployment.
STRICT_SUPPORT_POLICY_VERSION = "knowledge.strict-support.v6"

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]+")


@dataclass(frozen=True)
class RequiredPointClassification:
    supported_required_points: tuple[str, ...]
    missing_required_points: tuple[str, ...]
    supporting_chunk_ids_by_required_point: dict[str, tuple[str, ...]]


def classify_required_points(
    points: Sequence[Any],
    chunk_blobs: Sequence[Any],
) -> RequiredPointClassification:
    normalized_points = _dedupe_text(points)
    supporting: dict[str, tuple[str, ...]] = {}
    for point in normalized_points:
        chunk_ids: list[str] = []
        for chunk in chunk_blobs:
            chunk_id = _chunk_id(chunk)
            if not chunk_id:
                continue
            if point_supported_by_blob(point, _evidence_blob(chunk)):
                chunk_ids.append(chunk_id)
        deduped_ids = tuple(dict.fromkeys(chunk_ids))
        if deduped_ids:
            supporting[point] = deduped_ids

    supported = tuple(point for point in normalized_points if point in supporting)
    missing = tuple(point for point in normalized_points if point not in supporting)
    return RequiredPointClassification(
        supported_required_points=supported,
        missing_required_points=missing,
        supporting_chunk_ids_by_required_point=supporting,
    )


def point_supported_by_blob(point: Any, blob: Any) -> bool:
    normalized_blob = str(blob or "").casefold()
    anchors = specific_anchors(point)
    if anchors:
        matched = sum(_anchor_in_blob(anchor, normalized_blob) for anchor in anchors)
        return matched / len(anchors) >= MIN_REQUIRED_ANCHOR_COVERAGE

    generic_tokens = tuple(
        token
        for token in _tokens(point)
        if token in GENERIC_DOMAIN_TOKENS
    )
    if not generic_tokens:
        return False
    blob_tokens = frozenset(_tokens(normalized_blob))
    return all(token in blob_tokens for token in generic_tokens)


def specific_anchors(point: Any) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            token
            for token in _tokens(point)
            if len(token) >= MIN_TOKEN_LENGTH
            and token not in GENERIC_DOMAIN_TOKENS
        )
    )


def chunk_supports_target_points(points: Sequence[Any], chunk_blob: Any) -> bool:
    evidence_blob = (
        chunk_blob
        if isinstance(chunk_blob, str)
        else _evidence_blob(chunk_blob)
    )
    return any(point_supported_by_blob(point, evidence_blob) for point in points)


def _anchor_in_blob(anchor: str, normalized_blob: str) -> bool:
    if anchor.isascii():
        return anchor in frozenset(_tokens(normalized_blob))
    return anchor in normalized_blob


def _tokens(value: Any) -> list[str]:
    return [match.casefold() for match in TOKEN_PATTERN.findall(str(value or ""))]


def _chunk_id(chunk: Any) -> str:
    if isinstance(chunk, Mapping):
        return str(chunk.get("chunk_id") or "").strip()
    return str(getattr(chunk, "chunk_id", "") or "").strip()


def _evidence_blob(chunk: Any) -> str:
    if isinstance(chunk, Mapping):
        return " ".join(
            [
                str(chunk.get("content") or ""),
                str(chunk.get("excerpt") or ""),
            ]
        )
    return " ".join(
        [
            str(getattr(chunk, "content", "") or ""),
            str(getattr(chunk, "excerpt", "") or ""),
        ]
    )


def _dedupe_text(values: Sequence[Any]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            text
            for value in values
            if (text := str(value or "").strip())
        )
    )
