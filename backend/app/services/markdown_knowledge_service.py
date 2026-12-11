import json
import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.knowledge_evidence_identity import CHUNK_IDENTITY_VERSION
from app.services.knowledge_evidence_identity import compute_chunk_id
from app.services.knowledge_evidence_identity import compute_chunk_version
from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.knowledge_evidence_identity import parse_positive_occurrence_index
from app.services.knowledge_term_policy import MIN_CHUNK_SCORE
from app.services.knowledge_term_policy import MIN_QUERY_COVERAGE
from app.services.knowledge_term_policy import classify_required_points


DEFAULT_KNOWLEDGE_BASE_PATH = Path(__file__).resolve().parents[1] / "data" / "knowledge_base"
_COMPETITION_RUNTIME_BUNDLE_DIRECTORY = "competition_rag_v1"
_COMPETITION_RUNTIME_BUNDLE_CONTRACT = "eduagent.competition.runtime-source-map.v1"
_COMPETITION_RUNTIME_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
_COMPETITION_RUNTIME_MANIFEST_VERSION = "competition-rag-v1"
_COMPETITION_RESOURCE_PACKAGE_PATH = "docs/competition/resources/rag-main-sample-v1"
_COMPETITION_RESOURCE_ROOT = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "competition"
    / "resources"
    / "rag-main-sample-v1"
)
_COMPETITION_RUNTIME_GUIDES = (
    "01-rag-foundations-and-citations.md",
    "02-fastapi-rag-practice.md",
    "03-knowledge-base-operations.md",
    "04-evaluation-and-three-persona-acceptance.md",
)
_COMPETITION_RUNTIME_SOURCE_VERSIONS = {
    guide_name: f"{_COMPETITION_RUNTIME_MANIFEST_VERSION}:{position:02d}"
    for position, guide_name in enumerate(_COMPETITION_RUNTIME_GUIDES, start=1)
}
FRONT_MATTER_PATTERN = re.compile(r"\A---\s*\n(?P<meta>.*?)\n---\s*\n?", re.DOTALL)
HEADING_PATTERN = re.compile(r"(?m)^(?P<level>#{1,6})\s+(?P<title>.+?)\s*$")
WORD_PATTERN = re.compile(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]{2,}")
PARSER_VERSION = "markdown-heading-v2"
EVIDENCE_CONTRACT_VERSION = "phase6.evidence.v1"


@dataclass
class KnowledgeChunk:
    chunk_id: str
    chunk_version: str
    identity_version: str
    document_title: str
    heading: str
    source_path: str
    domain: str
    difficulty: str
    knowledge_tags: list[str]
    prerequisites: list[str]
    excerpt: str
    content: str
    heading_path: list[str]
    occurrence_index: int
    parser_version: str
    source_version: str
    source_sha256: str
    content_sha256: str
    knowledge_base_id: str
    knowledge_base_version: str
    verification_status: str
    verification_reasons: list[str]
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "chunk_version": self.chunk_version,
            "identity_version": self.identity_version,
            "document_title": self.document_title,
            "heading": self.heading,
            "heading_path": self.heading_path,
            "occurrence_index": self.occurrence_index,
            "source_path": self.source_path,
            "domain": self.domain,
            "difficulty": self.difficulty,
            "knowledge_tags": self.knowledge_tags,
            "prerequisites": self.prerequisites,
            "excerpt": self.excerpt,
            "content": self.content,
            "parser_version": self.parser_version,
            "source_version": self.source_version,
            "source_sha256": self.source_sha256,
            "content_sha256": self.content_sha256,
            "knowledge_base_id": self.knowledge_base_id,
            "knowledge_base_version": self.knowledge_base_version,
            "verification_status": self.verification_status,
            "verification_reasons": self.verification_reasons,
            "score": self.score,
        }

    def selector(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "chunk_version": self.chunk_version,
            "source_path": self.source_path,
            "heading_path": list(self.heading_path),
            "occurrence_index": self.occurrence_index,
            "parser_version": self.parser_version,
            "source_version": self.source_version,
            "content_sha256": self.content_sha256,
        }


@dataclass
class KnowledgeSearchResult:
    query: str
    tags: list[str]
    retrieved_chunks: list[KnowledgeChunk]
    missing_points: list[str]
    knowledge_insufficient: bool
    insufficiency_reasons: list[str]
    coverage: float
    root_path: str
    knowledge_base_id: str
    knowledge_base_version: str
    manifest_status: str
    manifest_reasons: list[str]
    supported_required_points: list[str] = field(default_factory=list)
    missing_required_points: list[str] = field(default_factory=list)
    supporting_chunk_ids_by_required_point: dict[str, list[str]] = field(
        default_factory=dict
    )
    retrieval_strategy: str = "knowledge.keyword-baseline.v1"
    retrieval_fallback_used: bool = False
    retrieval_hybrid_success: bool = False
    retrieval_safety_reason_code: str = "untraced_keyword_baseline"
    retrieval_support_mode: str = "canonical-lexical-query"

    def to_output(self) -> dict[str, Any]:
        references = [
            {
                "title": chunk.heading or chunk.document_title,
                "source": "markdown",
                "chunk_id": chunk.chunk_id,
                "chunk_version": chunk.chunk_version,
                "source_path": chunk.source_path,
                "document_title": chunk.document_title,
                "verification_status": chunk.verification_status,
                "verification_reasons": chunk.verification_reasons,
            }
            for chunk in self.retrieved_chunks
        ]
        knowledge_points = _dedupe(
            [
                point
                for chunk in self.retrieved_chunks
                for point in [*chunk.knowledge_tags, chunk.heading]
                if point
            ]
        )
        return {
            "knowledge_points": knowledge_points,
            "references": references,
            "retrieved_chunks": [chunk.to_dict() for chunk in self.retrieved_chunks],
            "retrieved_chunk_ids": [chunk.chunk_id for chunk in self.retrieved_chunks],
            "used_chunk_ids": [],
            "missing_points": self.missing_points,
            "supported_required_points": self.supported_required_points,
            "missing_required_points": self.missing_required_points,
            "supporting_chunk_ids_by_required_point": (
                self.supporting_chunk_ids_by_required_point
            ),
            "knowledge_insufficient": self.knowledge_insufficient,
            "insufficiency_reasons": self.insufficiency_reasons,
            "knowledge_coverage": self.coverage,
            "query": self.query,
            "query_tags": self.tags,
            "root_path": self.root_path,
            "knowledge_base_id": self.knowledge_base_id,
            "knowledge_base_version": self.knowledge_base_version,
            "manifest_status": self.manifest_status,
            "manifest_reasons": self.manifest_reasons,
            "source": "markdown_knowledge_base",
            "fallback_used": self.retrieval_fallback_used,
            "retrieval_trace": {
                "strategy": self.retrieval_strategy,
                "fallback_used": self.retrieval_fallback_used,
                "hybrid_success": self.retrieval_hybrid_success,
                "safety_reason_code": self.retrieval_safety_reason_code,
                "support_mode": self.retrieval_support_mode,
            },
        }


@dataclass(frozen=True)
class _ManifestContext:
    knowledge_base_id: str
    manifest_version: str
    status: str
    reasons: tuple[str, ...]
    parser_verified: bool
    sources: dict[str, dict[str, str]]


class MarkdownKnowledgeBase:
    def __init__(self, root_path: str | Path | None = None) -> None:
        self.root_path = Path(root_path or _knowledge_base_path()).resolve()

    def search(
        self,
        *,
        query: str,
        tags: list[str] | None = None,
        top_k: int = 6,
    ) -> KnowledgeSearchResult:
        normalized_tags = _dedupe(_normalize_list(tags))
        query_terms = _dedupe([*_keywords(query), *normalized_tags])
        chunks, manifest = self._load_knowledge()
        qualification = classify_required_points(normalized_tags, chunks)
        qualified_chunk_ids = {
            chunk_id
            for chunk_ids in qualification.supporting_chunk_ids_by_required_point.values()
            for chunk_id in chunk_ids
        }
        scored_chunks = []
        for chunk in chunks:
            if normalized_tags and chunk.chunk_id not in qualified_chunk_ids:
                continue
            score = _score_chunk(chunk, query_terms)
            if score <= 0:
                continue
            scored = KnowledgeChunk(**{**chunk.__dict__, "score": round(score, 4)})
            scored_chunks.append(scored)

        scored_chunks.sort(key=lambda item: (-item.score, item.source_path, item.heading))
        retrieved = scored_chunks[: max(1, top_k)]
        found_blob = " ".join(
            " ".join(
                [
                    chunk.heading,
                    chunk.document_title,
                    " ".join(chunk.knowledge_tags),
                    chunk.excerpt,
                ]
            )
            for chunk in retrieved
        ).lower()
        retrieved_classification = classify_required_points(normalized_tags, retrieved)
        supported_required_points = list(
            retrieved_classification.supported_required_points
        )
        missing_required_points = list(retrieved_classification.missing_required_points)
        supporting_chunk_ids_by_required_point = {
            point: list(chunk_ids)
            for point, chunk_ids in (
                retrieved_classification.supporting_chunk_ids_by_required_point.items()
            )
        }
        missing_points = missing_required_points
        coverage = _coverage(query_terms, found_blob)
        insufficiency_reasons = _insufficiency_reasons(
            retrieved=retrieved,
            coverage=coverage,
            normalized_tags=normalized_tags,
            missing_points=missing_points,
        )
        return KnowledgeSearchResult(
            query=query,
            tags=normalized_tags,
            retrieved_chunks=retrieved,
            missing_points=missing_points,
            knowledge_insufficient=bool(insufficiency_reasons),
            insufficiency_reasons=insufficiency_reasons,
            coverage=coverage,
            root_path=str(self.root_path),
            knowledge_base_id=manifest.knowledge_base_id,
            knowledge_base_version=manifest.manifest_version,
            manifest_status=manifest.status,
            manifest_reasons=list(manifest.reasons),
            supported_required_points=supported_required_points,
            missing_required_points=missing_required_points,
            supporting_chunk_ids_by_required_point=(
                supporting_chunk_ids_by_required_point
            ),
        )

    def list_chunks(self) -> list[KnowledgeChunk]:
        """Return all current chunks with their manifest verification state."""
        return self._load_chunks()

    def resolve_selector(self, selector: Mapping[str, Any]) -> KnowledgeChunk | None:
        chunk = self.resolve_locator(selector)
        if chunk is None:
            return None
        expected_parser = str(selector.get("parser_version") or "").strip()
        expected_hash = str(selector.get("content_sha256") or "").strip().lower()
        expected_chunk_id = str(selector.get("chunk_id") or "").strip()
        expected_chunk_version = str(selector.get("chunk_version") or "").strip().lower()
        expected_source_version = str(selector.get("source_version") or "").strip()
        if expected_parser and chunk.parser_version != expected_parser:
            return None
        if expected_hash and chunk.content_sha256 != expected_hash:
            return None
        if expected_chunk_id and chunk.chunk_id != expected_chunk_id:
            return None
        if expected_chunk_version and chunk.chunk_version != expected_chunk_version:
            return None
        if expected_source_version and chunk.source_version != expected_source_version:
            return None
        return chunk

    def resolve_locator(self, locator: Mapping[str, Any]) -> KnowledgeChunk | None:
        source_path = _normalize_source_path(locator.get("source_path"))
        heading_path = _normalize_heading_path(locator.get("heading_path"))
        occurrence_index, occurrence_index_valid = parse_positive_occurrence_index(
            locator.get("occurrence_index")
        )
        if not occurrence_index_valid:
            return None
        if not source_path or not heading_path or occurrence_index < 1:
            return None
        for chunk in self._load_chunks():
            if (
                chunk.source_path != source_path
                or chunk.heading_path != heading_path
                or chunk.occurrence_index != occurrence_index
            ):
                continue
            return chunk
        return None

    def _load_chunks(self) -> list[KnowledgeChunk]:
        chunks, _ = self._load_knowledge()
        return chunks

    def _load_knowledge(self) -> tuple[list[KnowledgeChunk], _ManifestContext]:
        if not self.root_path.exists() or not self.root_path.is_dir():
            manifest = _unverified_manifest(
                self.root_path,
                reasons=("knowledge_root_missing",),
            )
            return [], manifest

        excluded_runtime_roots = verified_nested_runtime_bundle_roots(
            self.root_path
        )
        markdown_files = [
            path
            for path in sorted(self.root_path.rglob("*.md"))
            if path.is_file()
            and not _is_within_any_runtime_bundle(path, excluded_runtime_roots)
        ]
        manifest = _load_manifest_context(self.root_path, markdown_files)
        chunks: list[KnowledgeChunk] = []
        for markdown_file in markdown_files:
            text = _read_markdown_text(markdown_file)
            metadata, body = _split_front_matter(text)
            rel_path = _normalize_source_path(
                markdown_file.relative_to(self.root_path).as_posix()
            )
            source_sha256 = compute_content_sha256(text)
            source_entry = manifest.sources.get(rel_path)
            source_reasons = _source_verification_reasons(
                manifest=manifest,
                source_entry=source_entry,
                source_sha256=source_sha256,
            )
            verification_status = "verified" if not source_reasons else "unverified"
            source_version = (
                str(source_entry.get("source_version") or "").strip()
                if verification_status == "verified" and source_entry is not None
                else f"unverified-sha256:{source_sha256}"
            )
            document_title = (
                str(metadata.get("title") or "").strip()
                or _first_heading(body)
                or markdown_file.stem
            )
            domain = str(metadata.get("domain") or "").strip()
            difficulty = str(metadata.get("difficulty") or "").strip()
            tags = _dedupe(
                _normalize_list(metadata.get("knowledge_points"))
                + _normalize_list(metadata.get("tags"))
                + _keywords(document_title)
            )
            prerequisites = _normalize_list(metadata.get("prerequisites"))
            occurrences: dict[tuple[str, ...], int] = {}
            for heading, heading_path, content in _sections(body, document_title):
                excerpt = _excerpt(content)
                if not excerpt:
                    continue
                occurrence_key = tuple(heading_path)
                occurrence_index = occurrences.get(occurrence_key, 0) + 1
                occurrences[occurrence_key] = occurrence_index
                content_sha256 = compute_content_sha256(content)
                chunk_id = compute_chunk_id(
                    source_path=rel_path,
                    heading_path=heading_path,
                    occurrence_index=occurrence_index,
                )
                chunk_version = compute_chunk_version(
                    chunk_id=chunk_id,
                    parser_version=PARSER_VERSION,
                    source_version=source_version,
                    content_sha256=content_sha256,
                )
                chunks.append(
                    KnowledgeChunk(
                        chunk_id=chunk_id,
                        chunk_version=chunk_version,
                        identity_version=CHUNK_IDENTITY_VERSION,
                        document_title=document_title,
                        heading=heading,
                        source_path=rel_path,
                        domain=domain,
                        difficulty=difficulty,
                        knowledge_tags=_dedupe([*tags, heading]),
                        prerequisites=prerequisites,
                        excerpt=excerpt,
                        content=content,
                        heading_path=heading_path,
                        occurrence_index=occurrence_index,
                        parser_version=PARSER_VERSION,
                        source_version=source_version,
                        source_sha256=source_sha256,
                        content_sha256=content_sha256,
                        knowledge_base_id=manifest.knowledge_base_id,
                        knowledge_base_version=manifest.manifest_version,
                        verification_status=verification_status,
                        verification_reasons=list(source_reasons),
                    )
                )
        return chunks, manifest


def search_markdown_knowledge(
    *,
    query: str,
    tags: list[str] | None = None,
    top_k: int = 6,
    root_path: str | Path | None = None,
) -> KnowledgeSearchResult:
    return MarkdownKnowledgeBase(root_path=root_path).search(
        query=query,
        tags=tags,
        top_k=top_k,
    )


def _knowledge_base_path() -> Path:
    raw_path = os.getenv("KNOWLEDGE_BASE_PATH", "").strip()
    if raw_path:
        return Path(raw_path)
    return DEFAULT_KNOWLEDGE_BASE_PATH


def knowledge_base_path() -> Path:
    """Resolve the configured local source root used only for bootstrap/drift."""

    return _knowledge_base_path()


def verified_nested_runtime_bundle_roots(root_path: str | Path) -> tuple[Path, ...]:
    """Return only the independently verified competition bundle boundary.

    The legacy KB manifest remains exhaustive for all ordinary Markdown under
    its root.  The one exception is a separately versioned runtime bundle whose
    map, checked-in source package, byte-for-byte mirrors and manifest hashes
    all agree.  A missing, altered, or arbitrary nested directory is *not*
    excluded and therefore still fails the legacy manifest's source-set check.
    """

    root = Path(root_path).resolve()
    candidate = (root / _COMPETITION_RUNTIME_BUNDLE_DIRECTORY).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return ()
    if not candidate.is_dir() or not _is_verified_competition_runtime_bundle(candidate):
        return ()
    return (candidate,)


def _is_within_any_runtime_bundle(path: Path, roots: tuple[Path, ...]) -> bool:
    resolved = path.resolve()
    for root in roots:
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        return True
    return False


def _is_verified_competition_runtime_bundle(bundle_root: Path) -> bool:
    allowed_files = {
        "manifest.json",
        "runtime_source_map.json",
        *_COMPETITION_RUNTIME_GUIDES,
    }
    actual_files = {
        path.relative_to(bundle_root).as_posix()
        for path in bundle_root.rglob("*")
        if path.is_file()
    }
    if actual_files != allowed_files:
        return False
    manifest = _read_runtime_bundle_json(bundle_root / "manifest.json")
    source_map = _read_runtime_bundle_json(bundle_root / "runtime_source_map.json")
    if manifest is None or source_map is None:
        return False
    if (
        manifest.get("contract_version") != EVIDENCE_CONTRACT_VERSION
        or manifest.get("knowledge_base_id") != _COMPETITION_RUNTIME_KNOWLEDGE_BASE_ID
        or manifest.get("manifest_version") != _COMPETITION_RUNTIME_MANIFEST_VERSION
        or manifest.get("parser_version") != PARSER_VERSION
        or source_map.get("contract_version") != _COMPETITION_RUNTIME_BUNDLE_CONTRACT
        or source_map.get("knowledge_base_id")
        != _COMPETITION_RUNTIME_KNOWLEDGE_BASE_ID
        or source_map.get("manifest_version") != _COMPETITION_RUNTIME_MANIFEST_VERSION
        or source_map.get("resource_package_path")
        != _COMPETITION_RESOURCE_PACKAGE_PATH
        or source_map.get("resource_manifest_path") != "SOURCE_MANIFEST.json"
    ):
        return False

    resource_manifest_path = _COMPETITION_RESOURCE_ROOT / "SOURCE_MANIFEST.json"
    try:
        resource_manifest_bytes = resource_manifest_path.read_bytes()
    except OSError:
        return False
    if source_map.get("resource_manifest_sha256") != hashlib.sha256(
        resource_manifest_bytes
    ).hexdigest():
        return False
    try:
        resource_manifest = json.loads(resource_manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(resource_manifest, Mapping):
        return False

    sources = _competition_runtime_sources(manifest)
    mirrors = source_map.get("mirrors")
    if sources is None or not isinstance(mirrors, Mapping):
        return False
    expected_resource_hashes = _competition_original_document_hashes(resource_manifest)
    if expected_resource_hashes is None or set(mirrors) != set(
        _COMPETITION_RUNTIME_GUIDES
    ):
        return False
    for guide_name in _COMPETITION_RUNTIME_GUIDES:
        entry = mirrors.get(guide_name)
        if not isinstance(entry, Mapping):
            return False
        resource_path = f"original_chinese_guides/{guide_name}"
        if entry.get("resource_path") != resource_path:
            return False
        expected_resource_hash = expected_resource_hashes.get(resource_path)
        if (
            expected_resource_hash is None
            or entry.get("resource_sha256") != expected_resource_hash
        ):
            return False
        try:
            source = (_COMPETITION_RESOURCE_ROOT / resource_path).read_bytes()
            mirror = (bundle_root / guide_name).read_bytes()
            mirror_text = mirror.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        if hashlib.sha256(source).hexdigest() != expected_resource_hash:
            return False
        if mirror != source:
            return False
        if compute_content_sha256(mirror_text) != sources[guide_name]:
            return False
    return True


def _read_runtime_bundle_json(path: Path) -> Mapping[str, Any] | None:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, Mapping) else None


def _competition_runtime_sources(manifest: Mapping[str, Any]) -> dict[str, str] | None:
    raw_sources = manifest.get("sources")
    if not isinstance(raw_sources, list):
        return None
    sources: dict[str, str] = {}
    for item in raw_sources:
        if not isinstance(item, Mapping):
            return None
        path = str(item.get("source_path") or "").strip()
        source_version = str(item.get("source_version") or "").strip()
        source_hash = str(item.get("source_sha256") or "").strip().lower()
        if (
            not path
            or source_version != _COMPETITION_RUNTIME_SOURCE_VERSIONS.get(path)
            or not re.fullmatch(r"[0-9a-f]{64}", source_hash)
            or path in sources
        ):
            return None
        sources[path] = source_hash
    return sources if set(sources) == set(_COMPETITION_RUNTIME_GUIDES) else None


def _competition_original_document_hashes(
    resource_manifest: Mapping[str, Any],
) -> dict[str, str] | None:
    raw_documents = resource_manifest.get("original_project_documents")
    if not isinstance(raw_documents, list):
        return None
    hashes: dict[str, str] = {}
    for item in raw_documents:
        if not isinstance(item, Mapping):
            return None
        path = str(item.get("path") or "").strip()
        source_hash = str(item.get("local_sha256") or "").strip().lower()
        if (
            not path
            or not re.fullmatch(r"[0-9a-f]{64}", source_hash)
            or path in hashes
        ):
            return None
        hashes[path] = source_hash
    expected = {
        f"original_chinese_guides/{guide_name}"
        for guide_name in _COMPETITION_RUNTIME_GUIDES
    }
    return hashes if set(hashes) == expected else None


def _load_manifest_context(
    root_path: Path,
    markdown_files: list[Path],
) -> _ManifestContext:
    manifest_path = root_path / "manifest.json"
    if not manifest_path.exists():
        return _unverified_manifest(root_path, reasons=("manifest_missing",))
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _unverified_manifest(root_path, reasons=("manifest_invalid",))
    if not isinstance(raw, dict):
        return _unverified_manifest(root_path, reasons=("manifest_invalid",))

    knowledge_base_id = str(raw.get("knowledge_base_id") or "").strip()
    manifest_version = str(raw.get("manifest_version") or "").strip()
    reasons: list[str] = []
    if raw.get("contract_version") != EVIDENCE_CONTRACT_VERSION:
        reasons.append("contract_version_mismatch")
    parser_verified = raw.get("parser_version") == PARSER_VERSION
    if not parser_verified:
        reasons.append("parser_version_mismatch")
    if not knowledge_base_id:
        reasons.append("knowledge_base_id_missing")
        knowledge_base_id = f"unverified:{root_path.name or 'knowledge-base'}"
    if not manifest_version:
        reasons.append("manifest_version_missing")
        manifest_version = "unverified"

    sources: dict[str, dict[str, str]] = {}
    raw_sources = raw.get("sources")
    if not isinstance(raw_sources, list):
        reasons.append("manifest_sources_invalid")
        raw_sources = []
    for item in raw_sources:
        if not isinstance(item, dict):
            reasons.append("manifest_source_invalid")
            continue
        source_path = _normalize_source_path(item.get("source_path"))
        source_version = str(item.get("source_version") or "").strip()
        source_sha256 = str(item.get("source_sha256") or "").strip().lower()
        if not source_path or not source_version or not _is_sha256(source_sha256):
            reasons.append("manifest_source_invalid")
            continue
        if source_path in sources:
            reasons.append(f"manifest_source_duplicate:{source_path}")
            continue
        sources[source_path] = {
            "source_version": source_version,
            "source_sha256": source_sha256,
        }

    actual_paths = {
        _normalize_source_path(path.relative_to(root_path).as_posix())
        for path in markdown_files
    }
    for source_path in sorted(actual_paths - set(sources)):
        reasons.append(f"source_not_registered:{source_path}")
    for source_path in sorted(set(sources) - actual_paths):
        reasons.append(f"source_missing:{source_path}")
    for markdown_file in markdown_files:
        source_path = _normalize_source_path(markdown_file.relative_to(root_path).as_posix())
        source_entry = sources.get(source_path)
        if source_entry is None:
            continue
        if (
            compute_content_sha256(_read_markdown_text(markdown_file))
            != source_entry["source_sha256"]
        ):
            reasons.append(f"source_hash_mismatch:{source_path}")

    normalized_reasons = tuple(_dedupe(reasons))
    return _ManifestContext(
        knowledge_base_id=knowledge_base_id,
        manifest_version=manifest_version,
        status="verified" if not normalized_reasons else "unverified",
        reasons=normalized_reasons,
        parser_verified=parser_verified,
        sources=sources,
    )


def _unverified_manifest(
    root_path: Path,
    *,
    reasons: tuple[str, ...],
) -> _ManifestContext:
    return _ManifestContext(
        knowledge_base_id=f"unverified:{root_path.name or 'knowledge-base'}",
        manifest_version="unverified",
        status="unverified",
        reasons=reasons,
        parser_verified=False,
        sources={},
    )


def _source_verification_reasons(
    *,
    manifest: _ManifestContext,
    source_entry: dict[str, str] | None,
    source_sha256: str,
) -> list[str]:
    reasons: list[str] = []
    if not manifest.parser_verified:
        reasons.append("parser_unverified")
    if source_entry is None:
        reasons.append("source_not_registered")
    elif source_entry["source_sha256"] != source_sha256:
        reasons.append("source_hash_mismatch")
    if manifest.status != "verified" and not reasons:
        reasons.append("manifest_unverified")
    return _dedupe(reasons)


def _read_markdown_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8-sig", errors="ignore")


def _is_sha256(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{64}", value))


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER_PATTERN.match(text)
    if match is None:
        return {}, text
    metadata = _parse_metadata(match.group("meta"))
    return metadata, text[match.end():]


def _parse_metadata(raw_meta: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for raw_line in raw_meta.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if key in {"knowledge_points", "tags", "prerequisites"}:
            metadata[key] = _normalize_list(value)
        else:
            metadata[key] = value.strip("\"'")
    return metadata


def _sections(body: str, document_title: str) -> list[tuple[str, list[str], str]]:
    matches = list(HEADING_PATTERN.finditer(body))
    if not matches:
        cleaned = _strip_document_title(body, document_title).strip()
        return [(document_title, [document_title], cleaned)] if cleaned else []

    sections: list[tuple[str, list[str], str]] = []
    hierarchy: dict[int, str] = {}
    for index, match in enumerate(matches):
        level = len(match.group("level"))
        heading = match.group("title").strip()
        hierarchy = {
            stored_level: title
            for stored_level, title in hierarchy.items()
            if stored_level < level
        }
        hierarchy[level] = heading
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        content = body[start:end].strip()
        if level == 1:
            continue
        heading_path = [
            hierarchy[stored_level]
            for stored_level in sorted(hierarchy)
            if stored_level <= level
        ]
        if not heading_path or heading_path[0] != document_title:
            heading_path.insert(0, document_title)
        if content:
            sections.append((heading, heading_path, content))
    if sections:
        return sections
    cleaned = _strip_document_title(body, document_title).strip()
    return [(document_title, [document_title], cleaned)] if cleaned else []


def _strip_document_title(body: str, document_title: str) -> str:
    lines = body.splitlines()
    if lines and lines[0].strip().lstrip("#").strip() == document_title:
        return "\n".join(lines[1:])
    return body


def _first_heading(body: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped.lstrip("#").strip()
    return ""


def _score_chunk(chunk: KnowledgeChunk, terms: list[str]) -> float:
    if not terms:
        return 0.0
    heading = chunk.heading.lower()
    title = chunk.document_title.lower()
    tags = " ".join(chunk.knowledge_tags).lower()
    content = f"{chunk.excerpt} {chunk.content}".lower()
    score = 0.0
    for term in terms:
        normalized = term.lower()
        if not normalized:
            continue
        if normalized in tags:
            score += 4.0
        if normalized in heading:
            score += 3.0
        if normalized in title:
            score += 2.0
        if normalized in content:
            score += 1.0
    return score


def _insufficiency_reasons(
    *,
    retrieved: list[KnowledgeChunk],
    coverage: float,
    normalized_tags: list[str],
    missing_points: list[str],
) -> list[str]:
    reasons: list[str] = []
    if not retrieved:
        reasons.append("no_retrieved_chunks")
    elif max(chunk.score for chunk in retrieved) < MIN_CHUNK_SCORE:
        reasons.append("low_chunk_score")
    all_required_tags_missing = bool(normalized_tags) and len(missing_points) == len(
        normalized_tags
    )
    if coverage < MIN_QUERY_COVERAGE and (
        not normalized_tags or all_required_tags_missing
    ):
        reasons.append("low_query_coverage")
    if all_required_tags_missing:
        reasons.append("missing_required_tags")
    if missing_points:
        reasons.append("missing_required_points")
    return _dedupe(reasons)


def _coverage(terms: list[str], found_blob: str) -> float:
    if not terms:
        return 0.0
    matched = [term for term in terms if term and term.lower() in found_blob]
    return round(len(matched) / len(terms), 4)


def _keywords(value: Any) -> list[str]:
    text = str(value or "")
    keywords = []
    for match in WORD_PATTERN.findall(text):
        token = match.strip()
        if not token:
            continue
        keywords.append(token)
        if _contains_cjk(token) and len(token) >= 6:
            keywords.extend(_cjk_phrases(token))
    return _dedupe(keywords)


def _cjk_phrases(token: str) -> list[str]:
    phrases: list[str] = []
    for size in (4, 3, 2):
        for index in range(0, max(0, len(token) - size + 1)):
            phrases.append(token[index:index + size])
    return phrases[:12]


def _contains_cjk(value: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in value)


def _normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        values = value
    elif isinstance(value, tuple | set):
        values = list(value)
    else:
        text = str(value).strip().strip("[]")
        values = re.split(r"[,，、;；]\s*", text)
    normalized = []
    for item in values:
        text = str(item).strip().strip("\"'")
        if text:
            normalized.append(text)
    return _dedupe(normalized)


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = str(value).strip()
        key = normalized.lower()
        if not normalized or key in seen:
            continue
        result.append(normalized)
        seen.add(key)
    return result


def _excerpt(content: str, *, limit: int = 260) -> str:
    text = " ".join(content.strip().split())
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}..."


def _normalize_source_path(value: Any) -> str:
    normalized = str(value or "").strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return "/".join(part for part in normalized.split("/") if part not in {"", "."})


def _normalize_heading_path(value: Any) -> list[str]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list | tuple):
        values = list(value)
    else:
        return []
    return [str(item).strip() for item in values if str(item).strip()]


def _slug(value: str) -> str:
    slug = re.sub(r"\s+", "-", value.strip())
    slug = re.sub(r"[^\w\u4e00-\u9fff-]", "", slug)
    return slug[:48] or "chunk"
