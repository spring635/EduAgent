import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from numbers import Integral, Real
from typing import Any


CHUNK_IDENTITY_VERSION = "knowledge-chunk-v1"


def parse_positive_occurrence_index(value: Any) -> tuple[int, bool]:
    if value is None:
        return 1, True
    if isinstance(value, bool):
        return 1, False
    if isinstance(value, str):
        try:
            occurrence_index = int(value)
        except (OverflowError, TypeError, ValueError):
            return 1, False
    elif isinstance(value, (Integral, Real, Decimal, Fraction)):
        try:
            occurrence_index = int(value)
        except (OverflowError, TypeError, ValueError):
            return 1, False
        if value != occurrence_index:
            return 1, False
    else:
        return 1, False
    if occurrence_index < 1:
        return 1, False
    return occurrence_index, True


def raw_bundle_occurrence_indexes_valid(bundle: Any) -> bool:
    if not isinstance(bundle, Mapping):
        return False
    snapshots = bundle.get("used_chunks")
    if not isinstance(snapshots, (list, tuple)):
        return False
    for snapshot in snapshots:
        if not isinstance(snapshot, Mapping):
            return False
        _, valid = parse_positive_occurrence_index(snapshot.get("occurrence_index"))
        if not valid:
            return False
    return True


def normalize_chunk_content(content: str) -> str:
    return "\n".join(
        line.rstrip()
        for line in content.replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
        .split("\n")
    )


def compute_content_sha256(content: str) -> str:
    return hashlib.sha256(normalize_chunk_content(content).encode("utf-8")).hexdigest()


def compute_chunk_version(
    *,
    chunk_id: str,
    parser_version: str,
    source_version: str,
    content_sha256: str,
) -> str:
    return _canonical_sha256(
        {
            "chunk_id": chunk_id,
            "content_sha256": content_sha256,
            "parser_version": parser_version,
            "source_version": source_version,
        }
    )


def compute_chunk_id(
    *,
    source_path: str,
    heading_path: Sequence[str],
    occurrence_index: int,
    identity_version: str = CHUNK_IDENTITY_VERSION,
) -> str:
    normalized_source_path = normalize_source_path(source_path)
    selector = {
        "heading_path": _normalize_heading_path(heading_path),
        "identity_version": identity_version,
        "occurrence_index": occurrence_index,
        "source_path": normalized_source_path,
    }
    return f"knowledge://{normalized_source_path}#{_canonical_sha256(selector)[:24]}"


def normalize_source_path(value: str) -> str:
    normalized = value.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return "/".join(part for part in normalized.split("/") if part not in {"", "."})


def _normalize_heading_path(value: Sequence[str]) -> list[str]:
    return [str(item).strip() for item in value if str(item).strip()]


def _canonical_sha256(value: Any) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
