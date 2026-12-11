import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

from app.schemas.knowledge_evidence import EvidenceCitation
from app.schemas.knowledge_evidence import EvidenceChunkSnapshot
from app.schemas.knowledge_evidence import KnowledgeEvidenceBundle
from app.services.knowledge_evidence_identity import compute_chunk_id
from app.services.knowledge_evidence_identity import compute_chunk_version
from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.knowledge_evidence_identity import normalize_chunk_content
from app.services.knowledge_evidence_identity import normalize_source_path
from app.services.knowledge_evidence_identity import parse_positive_occurrence_index
from app.services.knowledge_evidence_identity import raw_bundle_occurrence_indexes_valid
from app.services.knowledge_term_policy import chunk_supports_target_points
from app.services.knowledge_term_policy import classify_required_points
from app.services.knowledge_term_policy import specific_anchors
from app.services.knowledge_authority import KnowledgeAuthority
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]{2,}")
MISSING_CONTENT_PLACEHOLDER = "Untrusted evidence content was missing or empty."


class EvidenceValidator:
    """Deterministic evidence service; it is not an Agent or generation stage."""

    def __init__(self, knowledge_base: KnowledgeAuthority | None = None) -> None:
        self.knowledge_base = knowledge_base or MarkdownKnowledgeBase()

    def select_used_chunks(
        self,
        *,
        reference: Mapping[str, Any],
        retrieved_chunks: Sequence[Mapping[str, Any]],
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        required_points = _required_points(reference)
        reference_terms = _reference_terms(reference)
        if not required_points or not reference_terms:
            return []

        classification = classify_required_points(required_points, retrieved_chunks)
        specific_points = [point for point in required_points if specific_anchors(point)]
        eligibility_points = specific_points or required_points
        qualified_chunk_ids = {
            chunk_id
            for point in eligibility_points
            for chunk_id in classification.supporting_chunk_ids_by_required_point.get(
                point, ()
            )
        }

        scored = [
            (dict(chunk), _chunk_relevance_score(chunk, reference_terms))
            for chunk in retrieved_chunks
            if isinstance(chunk, Mapping)
            and str(chunk.get("chunk_id") or "").strip() in qualified_chunk_ids
            and chunk_supports_target_points(eligibility_points, chunk)
        ]
        scored.sort(
            key=lambda item: (
                -item[1],
                str(item[0].get("source_path") or ""),
                str(item[0].get("chunk_id") or ""),
            )
        )
        return [chunk for chunk, score in scored if score > 0][: max(0, limit)]

    def snapshot_chunk(self, chunk: Mapping[str, Any] | Any) -> EvidenceChunkSnapshot:
        raw = _as_mapping(chunk)
        occurrence_index, occurrence_index_valid = parse_positive_occurrence_index(
            raw.get("occurrence_index")
        )
        supplied_heading_path = _coerce_text_values(raw.get("heading_path"))
        locator = {**raw, "heading_path": supplied_heading_path}
        canonical = (
            self.knowledge_base.resolve_locator(locator)
            if occurrence_index_valid
            else None
        )
        excerpt = str(raw.get("excerpt") or "")
        received_content = raw.get("content") if "content" in raw else ""
        content = "" if received_content is None else str(received_content)
        content_missing_or_empty = not normalize_chunk_content(content)
        supplied_content_sha256 = str(raw.get("content_sha256") or "").strip().lower()
        content_sha256 = compute_content_sha256(content)
        content_hash_valid = _is_sha256(supplied_content_sha256)
        metadata_incomplete = False
        if not content_hash_valid:
            metadata_incomplete = True
        elif supplied_content_sha256 != content_sha256:
            content_hash_valid = False
        source_path = str(raw.get("source_path") or "unverified").strip()
        source_version = str(raw.get("source_version") or "").strip()
        if not source_version:
            source_version = f"unverified-sha256:{content_sha256}"
            metadata_incomplete = True
        parser_version = str(raw.get("parser_version") or "").strip()
        if not parser_version:
            parser_version = "unverified-parser"
            metadata_incomplete = True
        document_title = str(
            raw.get("document_title") or raw.get("heading") or source_path
        ).strip()
        heading = str(raw.get("heading") or document_title).strip()
        heading_path = tuple(supplied_heading_path) or (heading,)
        chunk_id = str(raw.get("chunk_id") or "").strip()
        if not chunk_id:
            chunk_id = f"knowledge://unverified#{content_sha256[:24]}"
            metadata_incomplete = True
        supplied_chunk_version = str(raw.get("chunk_version") or "").strip().lower()
        chunk_version = compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=parser_version,
            source_version=source_version,
            content_sha256=content_sha256,
        )
        chunk_version_valid = _is_sha256(supplied_chunk_version)
        if not chunk_version_valid:
            metadata_incomplete = True
        elif supplied_chunk_version != chunk_version:
            chunk_version_valid = False
        canonical_identity = _recompute_canonical_identity(canonical)
        verification_reasons = [
            item
            for item in _coerce_text_values(raw.get("verification_reasons"))
            if item != "verification_claim_invalid"
        ]
        if metadata_incomplete:
            verification_reasons.append("evidence_metadata_incomplete")
        if content_missing_or_empty:
            verification_reasons.append("content_missing_or_empty")
        if not occurrence_index_valid:
            verification_reasons.append("occurrence_index_invalid")
        if not _is_sha256(supplied_content_sha256):
            verification_reasons.append("content_hash_missing_or_invalid")
        elif supplied_content_sha256 != content_sha256:
            verification_reasons.append("content_hash_mismatch")
        if not _is_sha256(supplied_chunk_version):
            verification_reasons.append("chunk_version_missing_or_invalid")
        elif supplied_chunk_version != chunk_version:
            verification_reasons.append("chunk_version_mismatch")
        if canonical is None:
            verification_reasons.append("canonical_chunk_unresolved")
        elif chunk_id != canonical_identity["chunk_id"]:
            verification_reasons.append("chunk_id_mismatch")
        canonical_identity_valid = (
            canonical is not None
            and canonical.chunk_id == canonical_identity["chunk_id"]
            and canonical.content_sha256 == canonical_identity["content_sha256"]
            and canonical.chunk_version == canonical_identity["chunk_version"]
        )
        if (
            canonical is not None
            and canonical.chunk_id != canonical_identity["chunk_id"]
        ):
            verification_reasons.append("canonical_chunk_identity_invalid")
        if (
            canonical is not None
            and canonical.content_sha256 != canonical_identity["content_sha256"]
        ):
            verification_reasons.append("canonical_content_hash_invalid")
        if (
            canonical is not None
            and canonical.chunk_version != canonical_identity["chunk_version"]
        ):
            verification_reasons.append("canonical_chunk_version_invalid")
        canonical_content_valid = (
            canonical is not None
            and content_sha256 == canonical_identity["content_sha256"]
        )
        if canonical is not None and not canonical_content_valid:
            verification_reasons.append("content_hash_mismatch")
        canonical_version_valid = (
            canonical is not None
            and chunk_version == canonical_identity["chunk_version"]
        )
        if canonical is not None and not canonical_version_valid:
            verification_reasons.append("chunk_version_mismatch")
        parser_provenance_valid = (
            canonical is not None and parser_version == canonical.parser_version
        )
        if canonical is not None and not parser_provenance_valid:
            verification_reasons.append("parser_provenance_mismatch")
        source_version_valid = (
            canonical is not None and source_version == canonical.source_version
        )
        if canonical is not None and not source_version_valid:
            verification_reasons.append("source_version_mismatch")
        manifest_verified = (
            canonical is not None
            and canonical.verification_status == "verified"
            and not canonical.verification_reasons
        )
        if canonical is not None and not manifest_verified:
            verification_reasons.append("manifest_unverified")
        if canonical is not None and canonical.verification_reasons:
            verification_reasons.append("canonical_verification_reasons_present")
        authoritative_validation_failed = (
            metadata_incomplete
            or content_missing_or_empty
            or not occurrence_index_valid
            or not content_hash_valid
            or not chunk_version_valid
            or not canonical_identity_valid
            or canonical is None
            or chunk_id != canonical_identity["chunk_id"]
            or not canonical_content_valid
            or not canonical_version_valid
            or not parser_provenance_valid
            or not source_version_valid
            or not manifest_verified
        )
        if (
            raw.get("verification_status") == "verified"
            and authoritative_validation_failed
        ):
            verification_reasons.append("verification_claim_invalid")
        verification_status = (
            "verified"
            if raw.get("verification_status") == "verified"
            and not authoritative_validation_failed
            else "unverified"
        )
        if verification_status == "verified" and canonical is not None:
            chunk_id = canonical_identity["chunk_id"]
            chunk_version = canonical_identity["chunk_version"]
            source_path = canonical.source_path
            source_version = canonical.source_version
            document_title = canonical.document_title
            heading = canonical.heading
            heading_path = tuple(canonical.heading_path)
            parser_version = canonical.parser_version
            content_sha256 = canonical_identity["content_sha256"]
            content = canonical.content
            excerpt = canonical.excerpt
            verification_reasons = list(canonical.verification_reasons)
        elif content == "":
            content = MISSING_CONTENT_PLACEHOLDER
        payload = {
            "chunk_id": chunk_id,
            "chunk_version": chunk_version,
            "source_path": source_path,
            "source_version": source_version,
            "document_title": document_title,
            "heading": heading,
            "heading_path": heading_path,
            "occurrence_index": (
                canonical.occurrence_index
                if verification_status == "verified" and canonical is not None
                else occurrence_index
            ),
            "parser_version": parser_version,
            "content_sha256": content_sha256,
            "content": content,
            "excerpt": excerpt,
            "verification_status": verification_status,
            "verification_reasons": tuple(_dedupe(verification_reasons)),
        }
        return EvidenceChunkSnapshot(
            **payload,
            snapshot_sha256=_canonical_sha256(payload),
        )

    def build_bundle(
        self,
        *,
        retrieval: Mapping[str, Any],
        used_chunks: Sequence[Mapping[str, Any] | Any],
    ) -> KnowledgeEvidenceBundle:
        snapshots = tuple(self.snapshot_chunk(chunk) for chunk in used_chunks)
        payload = {
            "contract_version": "phase6.evidence.v1",
            "knowledge_base_id": str(
                retrieval.get("knowledge_base_id") or "unverified-knowledge-base"
            ),
            "knowledge_base_version": str(
                retrieval.get("knowledge_base_version") or "unverified"
            ),
            "manifest_status": str(retrieval.get("manifest_status") or "unverified"),
            "manifest_reasons": tuple(
                str(item)
                for item in (retrieval.get("manifest_reasons") or [])
                if str(item).strip()
            ),
            "query": str(retrieval.get("query") or ""),
            "query_tags": tuple(
                str(item)
                for item in (retrieval.get("query_tags") or [])
                if str(item).strip()
            ),
            "knowledge_insufficient": bool(retrieval.get("knowledge_insufficient")),
            "insufficiency_reasons": tuple(
                str(item)
                for item in (retrieval.get("insufficiency_reasons") or [])
                if str(item).strip()
            ),
            "used_chunks": snapshots,
        }
        digest_payload = {
            **payload,
            "used_chunks": [snapshot.model_dump(mode="json") for snapshot in snapshots],
        }
        return KnowledgeEvidenceBundle(
            **payload,
            bundle_sha256=_canonical_sha256(digest_payload),
        )

    def verify_citation(
        self,
        citation: Mapping[str, Any],
        *,
        evidence_bundle: KnowledgeEvidenceBundle | Mapping[str, Any],
    ) -> EvidenceCitation:
        bundle_is_model = isinstance(evidence_bundle, KnowledgeEvidenceBundle)
        raw_occurrences_valid = (
            True
            if bundle_is_model
            else raw_bundle_occurrence_indexes_valid(evidence_bundle)
        )
        bundle = (
            evidence_bundle
            if bundle_is_model
            else KnowledgeEvidenceBundle.model_validate(evidence_bundle)
        )
        chunk_id = str(citation.get("chunk_id") or "").strip()
        provided_chunk_version = str(citation.get("chunk_version") or "").strip().lower()
        candidates = [snapshot for snapshot in bundle.used_chunks if snapshot.chunk_id == chunk_id]
        reasons: list[str] = []
        if not raw_occurrences_valid:
            reasons.append("occurrence_index_invalid")
        if "verification_status" in citation:
            citation_status = citation.get("verification_status")
            if citation_status in {"unverified", "isolated"}:
                reasons.append("evidence_unverified")
            elif citation_status != "verified":
                reasons.append("verification_status_invalid")
        chunk_id_counts: dict[str, int] = {}
        for snapshot in bundle.used_chunks:
            chunk_id_counts[snapshot.chunk_id] = chunk_id_counts.get(snapshot.chunk_id, 0) + 1
        ambiguous_identity = any(count > 1 for count in chunk_id_counts.values())
        if ambiguous_identity:
            reasons.append("ambiguous_chunk_identity")
        if _is_sha256(provided_chunk_version):
            identity_matches = [
                snapshot
                for snapshot in candidates
                if snapshot.chunk_version == provided_chunk_version
            ]
            matching = identity_matches[0] if len(identity_matches) == 1 else None
            chunk_version = provided_chunk_version
        else:
            matching = candidates[0] if len(candidates) == 1 else None
            chunk_version = matching.chunk_version if matching is not None else "0" * 64
            reasons.append("chunk_version_missing_or_invalid")
        if not candidates:
            reasons.append("chunk_not_in_evidence_bundle")
        elif (
            matching is None
            and _is_sha256(provided_chunk_version)
            and not ambiguous_identity
        ):
            reasons.append("chunk_version_mismatch")
        if not _bundle_integrity_valid(bundle):
            reasons.append("bundle_integrity_mismatch")
        invalid_verified_snapshot = any(
            _historical_snapshot_authority_reasons(
                snapshot,
                bundle=bundle,
                knowledge_base=self.knowledge_base,
            )[1]
            for snapshot in bundle.used_chunks
            if snapshot.verification_status == "verified"
        )
        if invalid_verified_snapshot:
            reasons.append("bundle_contains_invalid_verified_snapshot")

        canonical = None
        if matching is not None:
            canonical, snapshot_reasons = _historical_snapshot_authority_reasons(
                matching,
                bundle=bundle,
                knowledge_base=self.knowledge_base,
            )
            reasons.extend(snapshot_reasons)
            citation_path = str(citation.get("source_path") or "").strip()
            expected_source_path = (
                canonical.source_path if canonical is not None else matching.source_path
            )
            if (
                citation_path
                and normalize_source_path(citation_path) != expected_source_path
            ):
                reasons.append("source_path_mismatch")

        verification_status = "verified" if matching is not None and not reasons else "unverified"
        if citation.get("verification_status") == "verified" and verification_status != "verified":
            reasons.append("verification_claim_invalid")
            verification_status = "unverified"
        display_title = (
            canonical.heading
            if verification_status == "verified" and canonical is not None
            else str(citation.get("title") or (matching.heading if matching else "未验证引用"))
        )
        display_source_path = (
            canonical.source_path
            if verification_status == "verified" and canonical is not None
            else str(
                citation.get("source_path")
                or (matching.source_path if matching is not None else "unverified")
            )
        )
        return EvidenceCitation(
            chunk_id=chunk_id,
            chunk_version=chunk_version,
            title=display_title,
            source_path=display_source_path,
            verification_status=verification_status,
            verification_reasons=tuple(_dedupe(reasons)),
        )


def _as_mapping(value: Mapping[str, Any] | Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return asdict(value)
    raise TypeError("Evidence chunk must be a mapping or dataclass")


def _coerce_text_values(value: Any) -> list[str]:
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, (list, tuple)):
        candidates = value
    else:
        return []
    return [str(item).strip() for item in candidates if str(item).strip()]


def _recompute_canonical_identity(canonical: Any) -> dict[str, str]:
    if canonical is None:
        return {
            "chunk_id": "",
            "content_sha256": "",
            "chunk_version": "",
        }
    content_sha256 = compute_content_sha256(canonical.content)
    chunk_id = compute_chunk_id(
        source_path=canonical.source_path,
        heading_path=canonical.heading_path,
        occurrence_index=canonical.occurrence_index,
        identity_version=canonical.identity_version,
    )
    return {
        "chunk_id": chunk_id,
        "content_sha256": content_sha256,
        "chunk_version": compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=canonical.parser_version,
            source_version=canonical.source_version,
            content_sha256=content_sha256,
        ),
    }


def _reference_terms(reference: Mapping[str, Any]) -> list[str]:
    values: list[Any] = [
        reference.get("chapter_title"),
        reference.get("chapter_goal"),
        reference.get("module_title"),
    ]
    raw_points = reference.get("key_points")
    if isinstance(raw_points, list | tuple):
        values.extend(raw_points)

    terms: list[str] = []
    for value in values:
        text = str(value or "").strip().lower()
        if not text:
            continue
        terms.append(text)
        terms.extend(token.lower() for token in TOKEN_PATTERN.findall(text))
    return _dedupe(terms)


def _required_points(reference: Mapping[str, Any]) -> list[str]:
    raw_points = reference.get("key_points")
    if not isinstance(raw_points, list | tuple):
        return []
    return _dedupe(
        str(point).strip()
        for point in raw_points
        if str(point or "").strip()
    )


def _chunk_relevance_score(chunk: Mapping[str, Any], terms: list[str]) -> float:
    heading_blob = " ".join(
        [
            str(chunk.get("heading") or ""),
            str(chunk.get("document_title") or ""),
            " ".join(str(item) for item in (chunk.get("knowledge_tags") or [])),
        ]
    ).lower()
    content_blob = " ".join(
        [
            str(chunk.get("excerpt") or ""),
            str(chunk.get("content") or ""),
        ]
    ).lower()
    score = 0.0
    for term in terms:
        if len(term) < 2:
            continue
        if term in heading_blob:
            score += 2.0
        elif term in content_blob:
            score += 1.0
    return score


def _canonical_sha256(value: Any) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _snapshot_integrity_valid(snapshot: EvidenceChunkSnapshot) -> bool:
    payload = snapshot.model_dump(mode="json")
    expected = str(payload.pop("snapshot_sha256"))
    return _canonical_sha256(payload) == expected


def _bundle_integrity_valid(bundle: KnowledgeEvidenceBundle) -> bool:
    payload = bundle.model_dump(mode="json")
    expected = str(payload.pop("bundle_sha256"))
    return _canonical_sha256(payload) == expected


def _historical_snapshot_authority_reasons(
    snapshot: EvidenceChunkSnapshot,
    *,
    bundle: KnowledgeEvidenceBundle,
    knowledge_base: KnowledgeAuthority,
) -> tuple[Any, list[str]]:
    reasons: list[str] = []
    selector = snapshot.model_dump(mode="python")
    canonical = knowledge_base.resolve_selector(selector)
    if snapshot.verification_status != "verified":
        reasons.extend(snapshot.verification_reasons or ("evidence_unverified",))
    elif snapshot.verification_reasons:
        reasons.append("snapshot_verification_reasons_present")
    if bundle.manifest_status != "verified":
        reasons.append("manifest_unverified")
    elif bundle.manifest_reasons:
        reasons.append("manifest_reasons_present")
    if not _snapshot_integrity_valid(snapshot):
        reasons.append("snapshot_integrity_mismatch")
    comparison_chunk = canonical
    if canonical is None:
        reasons.append("canonical_chunk_unresolved")
        # Locator resolution is diagnostic only: it can explain exactly which
        # identity field was forged, but it can never make a historical
        # selector valid or restore the rejected citation.
        comparison_chunk = knowledge_base.resolve_locator(selector)
        if comparison_chunk is None:
            return canonical, _dedupe(reasons)

    assert comparison_chunk is not None
    canonical_for_comparison = comparison_chunk
    canonical_identity = _recompute_canonical_identity(
        canonical_for_comparison
    )
    if canonical_for_comparison.chunk_id != canonical_identity["chunk_id"]:
        reasons.append("canonical_chunk_identity_invalid")
    if (
        canonical_for_comparison.content_sha256
        != canonical_identity["content_sha256"]
    ):
        reasons.append("canonical_content_hash_invalid")
    if (
        canonical_for_comparison.chunk_version
        != canonical_identity["chunk_version"]
    ):
        reasons.append("canonical_chunk_version_invalid")
    if bundle.knowledge_base_id != canonical_for_comparison.knowledge_base_id:
        reasons.append("knowledge_base_id_mismatch")
    if (
        bundle.knowledge_base_version
        != canonical_for_comparison.knowledge_base_version
    ):
        reasons.append("knowledge_base_version_mismatch")
    if snapshot.chunk_id != canonical_identity["chunk_id"]:
        reasons.append("chunk_id_mismatch")
    if not _is_sha256(snapshot.content_sha256):
        reasons.append("content_hash_missing_or_invalid")
    elif (
        compute_content_sha256(snapshot.content) != snapshot.content_sha256
        or snapshot.content_sha256 != canonical_identity["content_sha256"]
    ):
        reasons.append("content_hash_mismatch")
    if snapshot.excerpt != canonical_for_comparison.excerpt:
        reasons.append("canonical_excerpt_mismatch")
    if snapshot.source_path != canonical_for_comparison.source_path:
        reasons.append("canonical_source_path_mismatch")
    if snapshot.document_title != canonical_for_comparison.document_title:
        reasons.append("canonical_document_title_mismatch")
    if snapshot.heading != canonical_for_comparison.heading:
        reasons.append("canonical_heading_mismatch")
    if tuple(snapshot.heading_path) != tuple(
        canonical_for_comparison.heading_path
    ):
        reasons.append("canonical_heading_path_mismatch")
    recomputed_version = compute_chunk_version(
        chunk_id=snapshot.chunk_id,
        parser_version=snapshot.parser_version,
        source_version=snapshot.source_version,
        content_sha256=snapshot.content_sha256,
    )
    if not _is_sha256(snapshot.chunk_version):
        reasons.append("chunk_version_missing_or_invalid")
    elif (
        snapshot.chunk_version != recomputed_version
        or snapshot.chunk_version != canonical_identity["chunk_version"]
    ):
        reasons.append("chunk_version_mismatch")
    if snapshot.parser_version != canonical_for_comparison.parser_version:
        reasons.append("parser_provenance_mismatch")
    if snapshot.source_version != canonical_for_comparison.source_version:
        reasons.append("source_version_mismatch")
    if canonical_for_comparison.verification_status != "verified":
        reasons.append("manifest_unverified")
    elif canonical_for_comparison.verification_reasons:
        reasons.append("canonical_verification_reasons_present")
    return canonical, _dedupe(reasons)


def _is_sha256(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{64}", value))


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result
