from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import Select, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models.generation import AgentLog, GenerationTask
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexDocumentVersion,
    IndexChunkMaterialization,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexEvent,
    KnowledgeIndexPointer,
    KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
    compute_index_chunk_materialization_sha256,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
    normalize_source_path,
)
from app.services.knowledge_term_policy import MIN_CHUNK_SCORE, MIN_QUERY_COVERAGE


INDEX_SIGNATURE_CONTRACT_VERSION = "knowledge.index-signature.v1"
CANONICAL_CHUNK_CONTRACT_VERSION = "knowledge.canonical-chunk.v1"
DEFAULT_INDEX_KEY = "canonical-keyword"
DEFAULT_FORMAL_GATE_REFS = {
    "REAL_LLM": "NOT_VERIFIED",
    "PHASE4_6_EXIT_GATE": "FAIL",
    "TASK7_FORMAL_GATE": "BLOCKED",
}
EMBEDDING_NONE_SIGNATURE = {
    "contract_version": "knowledge.embedding-signature.v1",
    "provider_role": "embedding",
    "mode": "none",
    "provider": "none",
    "model": None,
    "dimensions": None,
}
KEYWORD_BASELINE_CONFIG = {
    "contract_version": "knowledge.keyword-baseline.v1",
    "strategy": "deterministic-term-overlap",
    "tokenizer": "eduagent-keywords-v1",
    "min_chunk_score": MIN_CHUNK_SCORE,
    "min_query_coverage": MIN_QUERY_COVERAGE,
}


class KnowledgeLifecycleError(RuntimeError):
    """A stable, non-sensitive lifecycle failure."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


class KnowledgeIndexCASConflict(KnowledgeLifecycleError):
    def __init__(self) -> None:
        super().__init__(
            "index_pointer_revision_conflict",
            "the knowledge index pointer revision changed",
        )


@dataclass(frozen=True)
class BootstrapResult:
    knowledge_base_id: str
    knowledge_base_version: str
    document_version_ids: tuple[int, ...]
    chunk_count: int
    created_document_count: int
    created_version_count: int
    reused_version_count: int


@dataclass(frozen=True)
class IndexSignatureV1:
    payload: dict[str, Any]
    sha256: str
    source_set_sha256: str
    complete: bool
    incomplete_reasons: tuple[str, ...]


@dataclass(frozen=True)
class IndexBuildResult:
    index_version_id: int
    version_key: str
    signature_sha256: str
    status: str
    reused: bool
    failure_code: str | None


@dataclass(frozen=True)
class IndexValidationResult:
    index_version_id: int
    valid: bool
    status: str
    failure_code: str | None


@dataclass(frozen=True)
class ActivationResult:
    pointer_id: int
    index_version_id: int
    revision: int
    event_id: int


@dataclass(frozen=True)
class LifecycleStatus:
    index_key: str
    knowledge_base_id: str
    data_scope: str
    active_index_version_id: int | None
    pointer_revision: int
    index_status: str | None
    signature_sha256: str | None
    usable: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DriftResult:
    changed_document_ids: tuple[int, ...]
    missing_document_ids: tuple[int, ...]
    affected_index_version_ids: tuple[int, ...]
    stale_lineage_count: int


@dataclass(frozen=True)
class LineageBackfillResult:
    scanned_sidecar_count: int
    invalid_sidecar_count: int
    created_lineage_count: int
    reused_lineage_count: int
    unresolved_lineage_count: int


class KnowledgeLifecycleService:
    """Synchronous, transaction-owned knowledge lifecycle operations.

    The service never commits or opens a second Session. Callers own the
    surrounding transaction, which keeps index activation and artifact lineage
    compatible with the existing atomic generation boundary.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def bootstrap_legacy_manifest(
        self,
        root_path: str | Path,
        *,
        data_scope: str = "formal",
        execution_mode: str = "human_authored",
        provider_role: str = "parser",
        formal_gate_refs: Mapping[str, Any] | None = None,
    ) -> BootstrapResult:
        root = Path(root_path).resolve()
        manifest_path = root / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise KnowledgeLifecycleError("manifest_missing") from exc
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KnowledgeLifecycleError("manifest_invalid") from exc
        if not isinstance(manifest, dict):
            raise KnowledgeLifecycleError("manifest_invalid")

        from app.services.knowledge_parsers import (
            DocumentParseError,
            MARKDOWN_PARSER_VERSION,
            SourceSnapshot,
            parse_document,
        )
        from app.services.markdown_knowledge_service import (
            EVIDENCE_CONTRACT_VERSION,
            MarkdownKnowledgeBase,
            verified_nested_runtime_bundle_roots,
        )

        knowledge_base_id = _required_text(
            manifest.get("knowledge_base_id"),
            "manifest_knowledge_base_id_missing",
        )
        knowledge_base_version = _required_text(
            manifest.get("manifest_version"),
            "manifest_version_missing",
        )
        if manifest.get("contract_version") != EVIDENCE_CONTRACT_VERSION:
            raise KnowledgeLifecycleError("manifest_contract_version_mismatch")
        if manifest.get("parser_version") != MARKDOWN_PARSER_VERSION:
            raise KnowledgeLifecycleError("manifest_parser_version_mismatch")
        raw_sources = manifest.get("sources")
        if not isinstance(raw_sources, list) or not raw_sources:
            raise KnowledgeLifecycleError("manifest_sources_invalid")

        registered: dict[str, dict[str, str]] = {}
        for raw_source in raw_sources:
            if not isinstance(raw_source, dict):
                raise KnowledgeLifecycleError("manifest_source_invalid")
            source_path = _safe_source_path(raw_source.get("source_path"))
            source_version = _required_text(
                raw_source.get("source_version"),
                "manifest_source_version_missing",
            )
            source_sha256 = _sha256_text(
                raw_source.get("source_sha256"),
                "manifest_source_hash_invalid",
            )
            if source_path in registered:
                raise KnowledgeLifecycleError("manifest_source_duplicate")
            if PurePosixPath(source_path).suffix.lower() != ".md":
                raise KnowledgeLifecycleError("legacy_manifest_non_markdown_source")
            registered[source_path] = {
                "source_version": source_version,
                "source_sha256": source_sha256,
            }

        excluded_runtime_roots = verified_nested_runtime_bundle_roots(root)
        actual_markdown = {
            _safe_source_path(path.relative_to(root).as_posix())
            for path in root.rglob("*.md")
            if path.is_file()
            and not _is_within_excluded_runtime_roots(path, excluded_runtime_roots)
        }
        if actual_markdown != set(registered):
            raise KnowledgeLifecycleError("manifest_source_set_mismatch")
        for source_path, source_entry in registered.items():
            source_file = root.joinpath(*PurePosixPath(source_path).parts)
            try:
                snapshot = SourceSnapshot.from_file(
                    source_file,
                    source_path=source_path,
                    source_version=source_entry["source_version"],
                )
                parsed = parse_document(snapshot)
            except DocumentParseError as exc:
                raise KnowledgeLifecycleError(exc.code) from exc
            if parsed.source_sha256 != source_entry["source_sha256"]:
                raise KnowledgeLifecycleError("source_hash_mismatch")

        try:
            legacy_chunks = MarkdownKnowledgeBase(root).list_chunks()
        except OSError as exc:
            raise KnowledgeLifecycleError("source_read_failed") from exc
        if not legacy_chunks or any(
            chunk.verification_status != "verified" for chunk in legacy_chunks
        ):
            raise KnowledgeLifecycleError("legacy_manifest_unverified")
        chunks_by_source: dict[str, list[Any]] = {}
        for chunk in legacy_chunks:
            chunks_by_source.setdefault(chunk.source_path, []).append(chunk)

        created_documents = 0
        created_versions = 0
        reused_versions = 0
        chunk_count = 0
        version_ids: list[int] = []
        for source_path in sorted(registered):
            source_entry = registered[source_path]
            source_file = root.joinpath(*PurePosixPath(source_path).parts)
            if not source_file.is_file():
                raise KnowledgeLifecycleError("source_missing")
            try:
                snapshot = SourceSnapshot.from_file(
                    source_file,
                    source_path=source_path,
                    source_version=source_entry["source_version"],
                )
            except DocumentParseError as exc:
                raise KnowledgeLifecycleError(exc.code) from exc
            result = self.register_snapshot(
                knowledge_base_id=knowledge_base_id,
                knowledge_base_version=knowledge_base_version,
                snapshot=snapshot,
                data_scope=data_scope,
                execution_mode=execution_mode,
                provider_role=provider_role,
                formal_gate_refs=formal_gate_refs,
                expected_source_sha256=source_entry["source_sha256"],
                legacy_chunks=chunks_by_source.get(source_path, ()),
            )
            version_ids.append(result["document_version"].id)
            chunk_count += int(result["chunk_count"])
            created_documents += int(result["created_document"])
            created_versions += int(result["created_version"])
            reused_versions += int(not result["created_version"])

        return BootstrapResult(
            knowledge_base_id=knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            document_version_ids=tuple(version_ids),
            chunk_count=chunk_count,
            created_document_count=created_documents,
            created_version_count=created_versions,
            reused_version_count=reused_versions,
        )

    def register_snapshot(
        self,
        *,
        knowledge_base_id: str,
        knowledge_base_version: str,
        snapshot: Any,
        data_scope: str = "formal",
        execution_mode: str = "human_authored",
        provider_role: str = "parser",
        formal_gate_refs: Mapping[str, Any] | None = None,
        expected_source_sha256: str | None = None,
        legacy_chunks: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        """Register one immutable source snapshot and its canonical chunks."""

        from app.services.knowledge_parsers import (
            DocumentParseError,
            PARSER_CONTRACT_VERSION,
            parse_document,
        )

        _validate_truth_dimensions(data_scope, execution_mode, provider_role)
        normalized_formal_gate_refs = dict(
            formal_gate_refs or DEFAULT_FORMAL_GATE_REFS
        )
        knowledge_base_id = _required_text(
            knowledge_base_id, "knowledge_base_id_missing"
        )
        knowledge_base_version = _required_text(
            knowledge_base_version, "knowledge_base_version_missing"
        )
        source_path = _safe_source_path(snapshot.source_path)
        source_format = _source_format(source_path, getattr(snapshot, "media_type", None))
        snapshot_sha256 = str(
            getattr(snapshot, "snapshot_sha256", "")
        ).strip().lower()
        source_version = (
            str(getattr(snapshot, "source_version", "") or "").strip()
            or f"sha256:{snapshot_sha256}"
        )
        document = self.db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == knowledge_base_id,
                KnowledgeDocument.data_scope == data_scope,
                KnowledgeDocument.source_path == source_path,
            )
        )
        created_document = document is None
        if document is None:
            document = KnowledgeDocument(
                contract_version=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
                knowledge_base_id=knowledge_base_id,
                document_key=source_path,
                source_path=source_path,
                source_format=source_format,
                data_scope=data_scope,
                status="active",
            )
            self.db.add(document)
            self.db.flush()
        elif document.source_format != source_format:
            raise KnowledgeLifecycleError("document_source_format_conflict")
        elif document.status != "active":
            document.status = "active"

        existing = self.db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.source_version == source_version,
            )
        )
        if existing is not None:
            stored_base_version = _document_version_knowledge_base_version(
                self.db, existing
            )
            if (
                stored_base_version is not None
                and stored_base_version != knowledge_base_version
            ):
                raise KnowledgeLifecycleError(
                    "knowledge_base_version_conflict"
                )
            expected_hash = expected_source_sha256 or existing.source_sha256
            if existing.source_sha256 != expected_hash:
                raise KnowledgeLifecycleError("source_version_hash_conflict")
            if existing.source_snapshot != snapshot.content:
                raise KnowledgeLifecycleError("source_version_snapshot_conflict")
            if (
                existing.execution_mode != execution_mode
                or existing.provider_role != provider_role
                or dict(existing.formal_gate_refs or {})
                != normalized_formal_gate_refs
            ):
                raise KnowledgeLifecycleError(
                    "document_version_provenance_conflict"
                )
            chunk_count = self.db.scalar(
                select_count(CanonicalChunk.id).where(
                    CanonicalChunk.document_version_id == existing.id
                )
            )
            return {
                "document": document,
                "document_version": existing,
                "chunk_count": int(chunk_count or 0),
                "created_document": False,
                "created_version": False,
            }

        parsed = None
        parse_error_code: str | None = None
        try:
            parsed = parse_document(snapshot)
        except DocumentParseError as exc:
            parse_error_code = str(exc.code)

        parsed_source_sha256 = (
            str(parsed.source_sha256).lower()
            if parsed is not None
            else snapshot_sha256
        )
        if expected_source_sha256 is not None:
            expected = _sha256_text(
                expected_source_sha256, "expected_source_hash_invalid"
            )
            if parsed_source_sha256 != expected:
                raise KnowledgeLifecycleError("source_hash_mismatch")
        version_key = "document-" + canonical_sha256(
            {
                "contract_version": KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
                "document_key": document.document_key,
                "source_version": source_version,
                "source_sha256": parsed_source_sha256,
                "parser_contract_version": PARSER_CONTRACT_VERSION,
                "chunk_contract_version": CANONICAL_CHUNK_CONTRACT_VERSION,
            }
        )[:32]
        existing_key = self.db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.version_key == version_key,
            )
        )
        if existing_key is not None:
            return {
                "document": document,
                "document_version": existing_key,
                "chunk_count": int(
                    self.db.scalar(
                        select_count(CanonicalChunk.id).where(
                            CanonicalChunk.document_version_id == existing_key.id
                        )
                    )
                    or 0
                ),
                "created_document": created_document,
                "created_version": False,
            }

        parse_metadata: dict[str, Any] = {
            "source_format": source_format,
            "snapshot_sha256": snapshot_sha256,
            "knowledge_base_version": knowledge_base_version,
        }
        if parsed is not None:
            parse_metadata.update(
                {
                    "parser_library": parsed.parser_library,
                    "parser_library_version": parsed.parser_library_version,
                    "section_count": len(parsed.sections),
                    "extracted_characters": parsed.extracted_characters,
                }
            )
        version = DocumentVersion(
            document_id=document.id,
            knowledge_base_id=knowledge_base_id,
            version_key=version_key,
            source_version=source_version,
            source_sha256=parsed_source_sha256,
            source_snapshot=bytes(snapshot.content),
            source_size_bytes=len(snapshot.content),
            media_type=(
                str(getattr(parsed, "media_type", "") or "")
                if parsed is not None
                else str(getattr(snapshot, "media_type", "") or "application/octet-stream")
            ),
            parser_contract_version=PARSER_CONTRACT_VERSION,
            parser_name=source_format,
            parser_version=(
                parsed.parser_version if parsed is not None else "parse-failed"
            ),
            chunk_contract_version=CANONICAL_CHUNK_CONTRACT_VERSION,
            parse_status="parsed" if parsed is not None else "failed",
            parse_error_code=parse_error_code,
            parse_metadata=parse_metadata,
            execution_mode=execution_mode,
            provider_role=provider_role,
            data_scope=data_scope,
            formal_gate_refs=normalized_formal_gate_refs,
        )
        self.db.add(version)
        self.db.flush()

        if parsed is not None:
            written = self._persist_parsed_chunks(
                document=document,
                version=version,
                parsed=parsed,
                knowledge_base_version=knowledge_base_version,
                legacy_chunks=legacy_chunks,
            )
            if written < 1:
                raise KnowledgeLifecycleError("parsed_document_empty")
            document.title = _document_title(parsed, legacy_chunks)
        else:
            written = 0

        if created_document:
            affected, _ = self._mark_scope_indexes(
                knowledge_base_id=knowledge_base_id,
                data_scope=data_scope,
                reason_code="document_set_changed",
            )
        else:
            affected, _ = self._mark_superseded_indexes(
                document_id=document.id,
                current_document_version_id=version.id,
                reason_code="document_version_changed",
            )
        self.db.flush()
        return {
            "document": document,
            "document_version": version,
            "chunk_count": written,
            "created_document": created_document,
            "created_version": True,
            "affected_index_version_ids": affected,
        }

    def build_index(
        self,
        knowledge_base_id: str,
        *,
        index_key: str = DEFAULT_INDEX_KEY,
        data_scope: str = "formal",
        execution_mode: str = "offline_rule",
        provider_role: str = "none",
        formal_gate_refs: Mapping[str, Any] | None = None,
        build_request_key: str = "default",
        embedding_signature: Mapping[str, Any] | None = None,
        retrieval_config: Mapping[str, Any] | None = None,
        embedding_provider: Any | None = None,
    ) -> IndexBuildResult:
        _validate_truth_dimensions(data_scope, execution_mode, provider_role)
        from app.services.knowledge_retrieval_service import (
            HYBRID_RETRIEVAL_CONFIG,
            normalized_embedding_signature,
            validate_embedding_retrieval_pair,
        )

        selected_embedding_signature = (
            dict(embedding_signature)
            if embedding_signature is not None
            else (
                normalized_embedding_signature(embedding_provider.signature)
                if embedding_provider is not None
                else dict(EMBEDDING_NONE_SIGNATURE)
            )
        )
        selected_retrieval_config = (
            dict(retrieval_config)
            if retrieval_config is not None
            else (
                dict(HYBRID_RETRIEVAL_CONFIG)
                if embedding_provider is not None
                else dict(KEYWORD_BASELINE_CONFIG)
            )
        )
        if (
            selected_retrieval_config.get("contract_version")
            == HYBRID_RETRIEVAL_CONFIG["contract_version"]
        ):
            (
                selected_embedding_signature,
                selected_retrieval_config,
            ) = validate_embedding_retrieval_pair(
                selected_embedding_signature,
                selected_retrieval_config,
            )
        elif selected_retrieval_config != KEYWORD_BASELINE_CONFIG:
            raise KnowledgeLifecycleError("retrieval_config_unsupported")
        normalized_formal_gate_refs = dict(
            formal_gate_refs or DEFAULT_FORMAL_GATE_REFS
        )
        documents = list(
            self.db.scalars(
                select(KnowledgeDocument)
                .where(
                    KnowledgeDocument.knowledge_base_id == knowledge_base_id,
                    KnowledgeDocument.data_scope == data_scope,
                    KnowledgeDocument.status != "retired",
                )
                .order_by(KnowledgeDocument.source_path, KnowledgeDocument.id)
            )
        )
        versions: list[DocumentVersion] = []
        for document in documents:
            latest = self.db.scalar(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.id.desc())
                .limit(1)
            )
            if latest is not None:
                versions.append(latest)
        signature = self.build_index_signature(
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            document_versions=versions,
            embedding_signature=selected_embedding_signature,
            retrieval_config=selected_retrieval_config,
        )
        version_key = _index_version_key(
            signature_sha256=signature.sha256,
            build_request_key=build_request_key,
        )
        existing = self.db.scalar(
            select(IndexVersion).where(
                IndexVersion.index_key == index_key,
                IndexVersion.knowledge_base_id == knowledge_base_id,
                IndexVersion.data_scope == data_scope,
                IndexVersion.version_key == version_key,
            )
        )
        if existing is not None:
            if (
                existing.signature_sha256 != signature.sha256
                or existing.signature_payload != signature.payload
                or existing.execution_mode != execution_mode
                or existing.provider_role != provider_role
                or dict(existing.formal_gate_refs or {})
                != normalized_formal_gate_refs
            ):
                raise KnowledgeLifecycleError(
                    "index_version_provenance_conflict"
                )
            return _index_build_result(existing, reused=True)

        payload = signature.payload
        now = datetime.now(UTC)
        failure_code = (
            signature.incomplete_reasons[0]
            if signature.incomplete_reasons
            else None
        )
        index = IndexVersion(
            contract_version=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
            index_key=index_key,
            knowledge_base_id=knowledge_base_id,
            version_key=version_key,
            data_scope=data_scope,
            status="built" if signature.complete else "failed",
            signature_payload=payload,
            signature_sha256=signature.sha256,
            signature_complete=signature.complete,
            source_set_sha256=signature.source_set_sha256,
            parser_signature=payload["parser"],
            chunker_signature=payload["chunker"],
            embedding_signature=payload["embedding"],
            retrieval_config=payload["retrieval"],
            execution_mode=execution_mode,
            provider_role=provider_role,
            formal_gate_refs=normalized_formal_gate_refs,
            failure_code=failure_code,
            built_at=now if signature.complete else None,
        )
        self.db.add(index)
        self.db.flush()
        for order, version in enumerate(
            sorted(versions, key=lambda item: _version_sort_key(self.db, item)),
            start=1,
        ):
            self.db.add(
                IndexDocumentVersion(
                    index_version_id=index.id,
                    document_version_id=version.id,
                    knowledge_base_id=knowledge_base_id,
                    data_scope=data_scope,
                    document_order=order,
                    source_sha256=version.source_sha256,
                )
            )
        self.db.flush()
        if (
            signature.complete
            and selected_retrieval_config.get("contract_version")
            == HYBRID_RETRIEVAL_CONFIG["contract_version"]
        ):
            failure_code = self._write_index_materializations(
                index=index,
                embedding_provider=embedding_provider,
            )
            if failure_code is not None:
                index.status = "failed"
                index.failure_code = failure_code
                index.built_at = None
                self.db.flush()
        return _index_build_result(index, reused=False)

    def build_index_signature(
        self,
        *,
        knowledge_base_id: str,
        data_scope: str,
        document_versions: Sequence[DocumentVersion],
        embedding_signature: Mapping[str, Any] | None = None,
        retrieval_config: Mapping[str, Any] | None = None,
    ) -> IndexSignatureV1:
        document_rows: list[dict[str, Any]] = []
        parser_rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        incomplete: list[str] = []
        if not document_versions:
            incomplete.append("index_source_set_empty")
        for version in sorted(
            document_versions,
            key=lambda item: _version_sort_key(self.db, item),
        ):
            document = self.db.get(KnowledgeDocument, version.document_id)
            if (
                document is None
                or document.knowledge_base_id != knowledge_base_id
                or document.data_scope != data_scope
            ):
                incomplete.append("document_scope_mismatch")
                continue
            if document.status != "active":
                incomplete.append(
                    f"document_not_active:{document.source_path}"
                )
            metadata = (
                dict(version.parse_metadata)
                if isinstance(version.parse_metadata, Mapping)
                else {}
            )
            parser_library = str(metadata.get("parser_library") or "").strip()
            parser_library_version = str(
                metadata.get("parser_library_version") or ""
            ).strip()
            if (
                version.parse_status != "parsed"
                or not parser_library
                or not parser_library_version
            ):
                incomplete.append(f"document_not_parsed:{document.source_path}")
            chunks = list(
                self.db.scalars(
                    select(CanonicalChunk)
                    .where(CanonicalChunk.document_version_id == version.id)
                    .order_by(CanonicalChunk.sequence_no)
                )
            )
            if not chunks:
                incomplete.append(f"document_chunks_missing:{document.source_path}")
            elif any(chunk.verification_status != "verified" for chunk in chunks):
                incomplete.append(
                    f"document_chunks_unverified:{document.source_path}"
                )
            for expected_sequence, chunk in enumerate(chunks, start=1):
                expected_chunk_id = compute_chunk_id(
                    source_path=chunk.source_path,
                    heading_path=chunk.heading_path,
                    occurrence_index=chunk.occurrence_index,
                    identity_version=chunk.identity_version,
                )
                expected_content_sha256 = compute_content_sha256(chunk.content)
                expected_chunk_version = compute_chunk_version(
                    chunk_id=chunk.chunk_id,
                    parser_version=chunk.parser_version,
                    source_version=chunk.source_version,
                    content_sha256=chunk.content_sha256,
                )
                if (
                    chunk.sequence_no != expected_sequence
                    or chunk.source_path != document.source_path
                    or chunk.source_version != version.source_version
                    or chunk.parser_version != version.parser_version
                    or chunk.chunk_contract_version
                    != version.chunk_contract_version
                    or chunk.chunk_id != expected_chunk_id
                    or chunk.content_sha256 != expected_content_sha256
                    or chunk.chunk_version != expected_chunk_version
                ):
                    incomplete.append(
                        f"canonical_chunk_integrity_failed:{document.source_path}"
                    )
                    break
            chunk_set = [
                {
                    "chunk_id": chunk.chunk_id,
                    "chunk_version": chunk.chunk_version,
                    "content_sha256": chunk.content_sha256,
                    "source_locator": chunk.source_locator,
                }
                for chunk in sorted(
                    chunks,
                    key=lambda item: (
                        item.chunk_id,
                        item.chunk_version,
                        canonical_sha256(item.source_locator),
                    ),
                )
            ]
            document_rows.append(
                {
                    "document_key": document.document_key,
                    "version_key": version.version_key,
                    "source_path": document.source_path,
                    "document_status": document.status,
                    "source_version": version.source_version,
                    "source_sha256": version.source_sha256,
                    "source_format": document.source_format,
                    "parser_contract_version": version.parser_contract_version,
                    "parser_name": version.parser_name,
                    "parser_version": version.parser_version,
                    "parser_library": parser_library,
                    "parser_library_version": parser_library_version,
                    "chunk_contract_version": version.chunk_contract_version,
                    "execution_mode": version.execution_mode,
                    "provider_role": version.provider_role,
                    "formal_gate_refs": dict(
                        version.formal_gate_refs or {}
                    ),
                    "chunk_count": len(chunk_set),
                    "canonical_chunks": chunk_set,
                }
            )
            parser_key = (
                version.parser_name,
                version.parser_version,
                parser_library,
                parser_library_version,
            )
            parser_rows[parser_key] = {
                "parser_name": version.parser_name,
                "parser_version": version.parser_version,
                "parser_library": parser_library,
                "parser_library_version": parser_library_version,
            }
        source_set_payload = {
            "knowledge_base_id": knowledge_base_id,
            "data_scope": data_scope,
            "documents": document_rows,
        }
        parser_signature = {
            "contract_version": "knowledge.parser-signature.v1",
            "parsers": [
                parser_rows[key]
                for key in sorted(parser_rows)
            ],
        }
        chunker_signature = {
            "contract_version": CANONICAL_CHUNK_CONTRACT_VERSION,
            "identity_version": CHUNK_IDENTITY_VERSION,
            "strategy": "parser-section-v1",
        }
        payload = {
            "contract_version": INDEX_SIGNATURE_CONTRACT_VERSION,
            "lifecycle_contract_version": KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
            "knowledge_base_id": knowledge_base_id,
            "data_scope": data_scope,
            "documents": document_rows,
            "source_set_sha256": canonical_sha256(source_set_payload),
            "parser": parser_signature,
            "chunker": chunker_signature,
            "embedding": dict(
                embedding_signature
                if embedding_signature is not None
                else EMBEDDING_NONE_SIGNATURE
            ),
            "retrieval": dict(
                retrieval_config
                if retrieval_config is not None
                else KEYWORD_BASELINE_CONFIG
            ),
        }
        reasons = tuple(dict.fromkeys(incomplete))
        return IndexSignatureV1(
            payload=payload,
            sha256=canonical_sha256(payload),
            source_set_sha256=payload["source_set_sha256"],
            complete=not reasons,
            incomplete_reasons=reasons,
        )

    def _write_index_materializations(
        self,
        *,
        index: IndexVersion,
        embedding_provider: Any | None,
    ) -> str | None:
        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            materialize_chunks,
            serialize_embedding_vector,
        )

        if embedding_provider is None:
            return "embedding_provider_unavailable"
        try:
            provider_signature = dict(embedding_provider.signature)
        except Exception:
            return "embedding_signature_unavailable"
        if provider_signature != index.embedding_signature:
            return "embedding_signature_mismatch"
        associations = list(
            self.db.scalars(
                select(IndexDocumentVersion)
                .where(IndexDocumentVersion.index_version_id == index.id)
                .order_by(IndexDocumentVersion.document_order)
            )
        )
        canonical_rows: list[CanonicalChunk] = []
        for association in associations:
            canonical_rows.extend(
                self.db.scalars(
                    select(CanonicalChunk)
                    .where(
                        CanonicalChunk.document_version_id
                        == association.document_version_id,
                        CanonicalChunk.knowledge_base_id
                        == index.knowledge_base_id,
                        CanonicalChunk.data_scope == index.data_scope,
                    )
                    .order_by(CanonicalChunk.sequence_no)
                )
            )
        chunks = [
            _canonical_row_to_knowledge_chunk(self.db, row)
            for row in canonical_rows
        ]
        try:
            generated = materialize_chunks(
                chunks,
                embedding_provider,
                retrieval_config=index.retrieval_config,
            )
        except EmbeddingError as exc:
            return exc.code
        except Exception:
            return "embedding_materialization_failed"
        generated_by_identity = {
            (item.chunk_id, item.chunk_version): item for item in generated
        }
        if len(generated_by_identity) != len(canonical_rows):
            return "index_materialization_count_mismatch"
        dimensions = int(index.embedding_signature.get("dimensions") or 0)
        try:
            for row in canonical_rows:
                generated_row = generated_by_identity[
                    (row.chunk_id, row.chunk_version)
                ]
                blob = serialize_embedding_vector(
                    generated_row.embedding_vector
                )
                embedding_sha256 = hashlib.sha256(blob).hexdigest()
                if embedding_sha256 != generated_row.embedding_sha256:
                    return "embedding_vector_hash_mismatch"
                term_frequencies = dict(generated_row.term_frequencies)
                materialization_hash = (
                    compute_index_chunk_materialization_sha256(
                        index_version_id=index.id,
                        canonical_chunk_id=row.id,
                        document_version_id=row.document_version_id,
                        knowledge_base_id=index.knowledge_base_id,
                        data_scope=index.data_scope,
                        document_length=generated_row.document_length,
                        term_frequencies=term_frequencies,
                        embedding_dimensions=dimensions,
                        embedding_sha256=embedding_sha256,
                    )
                )
                self.db.add(
                    IndexChunkMaterialization(
                        index_version_id=index.id,
                        canonical_chunk_id=row.id,
                        document_version_id=row.document_version_id,
                        knowledge_base_id=index.knowledge_base_id,
                        data_scope=index.data_scope,
                        document_length=generated_row.document_length,
                        term_frequencies=term_frequencies,
                        embedding_dimensions=dimensions,
                        embedding_vector=blob,
                        embedding_sha256=embedding_sha256,
                        materialization_sha256=materialization_hash,
                    )
                )
            self.db.flush()
        except (KeyError, ValueError):
            return "index_materialization_invalid"
        return None

    def validate_index(self, index_version_id: int) -> IndexValidationResult:
        index = self.db.get(IndexVersion, index_version_id)
        if index is None:
            raise KnowledgeLifecycleError("index_version_not_found")
        if index.status not in {"built", "validated"}:
            return IndexValidationResult(
                index.id, False, index.status, index.failure_code
            )
        associations = list(
            self.db.scalars(
                select(IndexDocumentVersion)
                .where(IndexDocumentVersion.index_version_id == index.id)
                .order_by(IndexDocumentVersion.document_order)
            )
        )
        versions: list[DocumentVersion] = []
        failure_code: str | None = None
        for expected_order, association in enumerate(associations, start=1):
            version = self.db.get(
                DocumentVersion, association.document_version_id
            )
            if (
                version is None
                or association.document_order != expected_order
                or association.source_sha256 != version.source_sha256
                or association.knowledge_base_id != index.knowledge_base_id
                or association.data_scope != index.data_scope
            ):
                failure_code = "index_document_binding_invalid"
                break
            versions.append(version)
        rebuilt = self.build_index_signature(
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            document_versions=versions,
            embedding_signature=index.embedding_signature,
            retrieval_config=index.retrieval_config,
        )
        if failure_code is None and not rebuilt.complete:
            failure_code = rebuilt.incomplete_reasons[0]
        if failure_code is None and (
            rebuilt.sha256 != index.signature_sha256
            or rebuilt.payload != index.signature_payload
            or rebuilt.source_set_sha256 != index.source_set_sha256
            or index.parser_signature != rebuilt.payload["parser"]
            or index.chunker_signature != rebuilt.payload["chunker"]
            or index.embedding_signature != rebuilt.payload["embedding"]
            or index.retrieval_config != rebuilt.payload["retrieval"]
        ):
            failure_code = "index_signature_mismatch"
        if failure_code is None:
            materialization_reasons = self.index_materialization_reasons(index)
            if materialization_reasons:
                failure_code = materialization_reasons[0]
        if failure_code is not None:
            index.status = "failed"
            index.signature_complete = False
            index.failure_code = failure_code
            self.db.flush()
            return IndexValidationResult(index.id, False, index.status, failure_code)
        index.status = "validated"
        index.signature_complete = True
        index.failure_code = None
        index.validated_at = datetime.now(UTC)
        self.db.flush()
        return IndexValidationResult(index.id, True, index.status, None)

    def activate_index(
        self,
        *,
        knowledge_base_id: str,
        index_version_id: int,
        expected_revision: int,
        index_key: str = DEFAULT_INDEX_KEY,
        data_scope: str = "formal",
        reason_code: str = "validated_activation",
        runtime_signature: Mapping[str, Any] | None = None,
    ) -> ActivationResult:
        return self._move_pointer(
            knowledge_base_id=knowledge_base_id,
            index_version_id=index_version_id,
            expected_revision=expected_revision,
            index_key=index_key,
            data_scope=data_scope,
            event_type="activated",
            reason_code=reason_code,
            runtime_signature=runtime_signature,
        )

    def rollback_index(
        self,
        *,
        knowledge_base_id: str,
        target_index_version_id: int,
        expected_revision: int,
        index_key: str = DEFAULT_INDEX_KEY,
        data_scope: str = "formal",
        reason_code: str = "manual_rollback",
        runtime_signature: Mapping[str, Any] | None = None,
    ) -> ActivationResult:
        pointer = self._pointer(
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            index_key=index_key,
        )
        if pointer is None:
            raise KnowledgeLifecycleError("index_pointer_not_found")
        if pointer.active_index_version_id == target_index_version_id:
            raise KnowledgeLifecycleError("rollback_target_already_active")
        was_previously_active = self.db.scalar(
            select(KnowledgeIndexEvent.id)
            .where(
                KnowledgeIndexEvent.pointer_id == pointer.id,
                KnowledgeIndexEvent.to_index_version_id
                == target_index_version_id,
            )
            .limit(1)
        )
        if was_previously_active is None:
            raise KnowledgeLifecycleError("rollback_target_not_previously_active")
        return self._move_pointer(
            knowledge_base_id=knowledge_base_id,
            index_version_id=target_index_version_id,
            expected_revision=expected_revision,
            index_key=index_key,
            data_scope=data_scope,
            event_type="rolled_back",
            reason_code=reason_code,
            runtime_signature=runtime_signature,
        )

    def get_status(
        self,
        *,
        knowledge_base_id: str,
        index_key: str = DEFAULT_INDEX_KEY,
        data_scope: str = "formal",
        runtime_signature: Mapping[str, Any] | None = None,
        mark_drift: bool = True,
    ) -> LifecycleStatus:
        pointer = self._pointer(
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            index_key=index_key,
        )
        if pointer is None:
            return LifecycleStatus(
                index_key=index_key,
                knowledge_base_id=knowledge_base_id,
                data_scope=data_scope,
                active_index_version_id=None,
                pointer_revision=0,
                index_status=None,
                signature_sha256=None,
                usable=False,
                reasons=("active_index_missing",),
            )
        index = (
            self.db.get(IndexVersion, pointer.active_index_version_id)
            if pointer.active_index_version_id is not None
            else None
        )
        reasons = self.index_usability_reasons(
            index,
            runtime_signature=runtime_signature,
        )
        if (
            index is not None
            and mark_drift
            and any(
                reason
                in {
                    "index_signature_corrupt",
                    "runtime_parser_signature_mismatch",
                    "runtime_chunker_signature_mismatch",
                    "runtime_embedding_signature_mismatch",
                    "runtime_retrieval_config_mismatch",
                    "runtime_parser_signature_unavailable",
                    "index_document_drift",
                    "index_materialization_count_mismatch",
                    "index_materialization_binding_invalid",
                    "index_materialization_vector_invalid",
                    "index_materialization_hash_mismatch",
                    "index_embedding_retrieval_representation_mismatch",
                }
                for reason in reasons
            )
        ):
            self.mark_index_needs_reindex(index.id, reason_code=reasons[0])
            reasons = tuple(dict.fromkeys((*reasons, "index_needs_reindex")))
        return LifecycleStatus(
            index_key=index_key,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            active_index_version_id=index.id if index is not None else None,
            pointer_revision=pointer.revision,
            index_status=index.status if index is not None else None,
            signature_sha256=index.signature_sha256 if index is not None else None,
            usable=not reasons,
            reasons=reasons,
        )

    def index_usability_reasons(
        self,
        index: IndexVersion | None,
        *,
        runtime_signature: Mapping[str, Any] | None = None,
        check_runtime: bool = True,
    ) -> tuple[str, ...]:
        if index is None:
            return ("active_index_missing",)
        reasons: list[str] = []
        if index.status != "validated":
            reasons.append(
                "index_needs_reindex"
                if index.status == "needs_reindex"
                else "active_index_not_validated"
            )
        if not index.signature_complete:
            reasons.append("index_signature_incomplete")
        if canonical_sha256(index.signature_payload) != index.signature_sha256:
            reasons.append("index_signature_corrupt")
        payload = (
            index.signature_payload
            if isinstance(index.signature_payload, Mapping)
            else {}
        )
        for key, stored in (
            ("parser", index.parser_signature),
            ("chunker", index.chunker_signature),
            ("embedding", index.embedding_signature),
            ("retrieval", index.retrieval_config),
        ):
            if payload.get(key) != stored:
                reasons.append("index_signature_corrupt")
        if check_runtime:
            try:
                supplied = _runtime_signature_for_index(index)
                if runtime_signature is not None:
                    supplied.update(dict(runtime_signature))
            except Exception:
                reasons.append("runtime_parser_signature_unavailable")
                supplied = {
                    "chunker": {
                        "contract_version": CANONICAL_CHUNK_CONTRACT_VERSION,
                        "identity_version": CHUNK_IDENTITY_VERSION,
                        "strategy": "parser-section-v1",
                    },
                    "embedding": dict(EMBEDDING_NONE_SIGNATURE),
                    "retrieval": dict(KEYWORD_BASELINE_CONFIG),
                }
            for key, stored in (
                ("parser", index.parser_signature),
                ("chunker", index.chunker_signature),
                ("embedding", index.embedding_signature),
                ("retrieval", index.retrieval_config),
            ):
                expected = supplied.get(key)
                if expected is not None and expected != stored:
                    label = (
                        "runtime_retrieval_config_mismatch"
                        if key == "retrieval"
                        else f"runtime_{key}_signature_mismatch"
                    )
                    reasons.append(label)
        associations = list(
            self.db.scalars(
                select(IndexDocumentVersion).where(
                    IndexDocumentVersion.index_version_id == index.id
                )
            )
        )
        if not associations:
            reasons.append("index_source_set_empty")
        associated_version_ids = {
            association.document_version_id for association in associations
        }
        expected_latest_ids: set[int] = set()
        active_documents = list(
            self.db.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.knowledge_base_id
                    == index.knowledge_base_id,
                    KnowledgeDocument.data_scope == index.data_scope,
                    KnowledgeDocument.status == "active",
                )
            )
        )
        for document in active_documents:
            latest_id = self.db.scalar(
                select(DocumentVersion.id)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.id.desc())
                .limit(1)
            )
            if latest_id is not None:
                expected_latest_ids.add(latest_id)
        if expected_latest_ids != associated_version_ids:
            reasons.append("index_document_drift")
        for association in associations:
            version = self.db.get(
                DocumentVersion, association.document_version_id
            )
            document = (
                self.db.get(KnowledgeDocument, version.document_id)
                if version is not None
                else None
            )
            if (
                version is None
                or document is None
                or document.status != "active"
                or version.parse_status != "parsed"
                or association.source_sha256 != version.source_sha256
            ):
                reasons.append("index_document_drift")
                break
        if associations:
            versions = [
                version
                for version in (
                    self.db.get(
                        DocumentVersion, association.document_version_id
                    )
                    for association in associations
                )
                if version is not None
            ]
            rebuilt = self.build_index_signature(
                knowledge_base_id=index.knowledge_base_id,
                data_scope=index.data_scope,
                document_versions=versions,
                embedding_signature=index.embedding_signature,
                retrieval_config=index.retrieval_config,
            )
            if (
                not rebuilt.complete
                or rebuilt.sha256 != index.signature_sha256
                or rebuilt.payload != index.signature_payload
            ):
                reasons.append("index_signature_corrupt")
        reasons.extend(self.index_materialization_reasons(index))
        return tuple(dict.fromkeys(reasons))

    def index_materialization_reasons(
        self,
        index: IndexVersion,
    ) -> tuple[str, ...]:
        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            deserialize_embedding_vector,
            normalized_retrieval_config,
            validate_embedding_vector,
            validate_embedding_retrieval_pair,
        )

        rows = list(
            self.db.scalars(
                select(IndexChunkMaterialization)
                .where(IndexChunkMaterialization.index_version_id == index.id)
                .order_by(IndexChunkMaterialization.canonical_chunk_id)
            )
        )
        normalized_config: dict[str, Any] | None = None
        if isinstance(index.retrieval_config, Mapping):
            try:
                normalized_config = normalized_retrieval_config(
                    index.retrieval_config
                )
            except (EmbeddingError, TypeError, ValueError):
                normalized_config = None
        if normalized_config is None:
            # Only the exact stage-5 keyword baseline may legitimately have
            # no hybrid materializations.  Any other unnormalizable config is
            # a signed retrieval-policy drift and must fail closed even if an
            # attacker also removed the materialization rows.
            if index.retrieval_config != KEYWORD_BASELINE_CONFIG:
                return (
                    "index_embedding_retrieval_representation_mismatch",
                )
            return (
                ("index_materialization_unexpected",)
                if rows
                else ()
            )
        try:
            _signature, normalized_config = validate_embedding_retrieval_pair(
                index.embedding_signature,
                index.retrieval_config,
            )
        except (EmbeddingError, TypeError, ValueError):
            return (
                "index_embedding_retrieval_representation_mismatch",
            )
        expected_chunk_ids = set(
            self.db.scalars(
                select(CanonicalChunk.id)
                .join(
                    IndexDocumentVersion,
                    IndexDocumentVersion.document_version_id
                    == CanonicalChunk.document_version_id,
                )
                .where(
                    IndexDocumentVersion.index_version_id == index.id,
                    CanonicalChunk.knowledge_base_id
                    == index.knowledge_base_id,
                    CanonicalChunk.data_scope == index.data_scope,
                )
            )
        )
        if not expected_chunk_ids or {
            row.canonical_chunk_id for row in rows
        } != expected_chunk_ids:
            return ("index_materialization_count_mismatch",)
        dimensions = int(index.embedding_signature.get("dimensions") or 0)
        reasons: list[str] = []
        for materialization in rows:
            canonical = self.db.get(
                CanonicalChunk,
                materialization.canonical_chunk_id,
            )
            if (
                canonical is None
                or materialization.document_version_id
                != canonical.document_version_id
                or materialization.knowledge_base_id
                != index.knowledge_base_id
                or materialization.data_scope != index.data_scope
                or dimensions != materialization.embedding_dimensions
            ):
                reasons.append("index_materialization_binding_invalid")
                continue
            expected_terms = _materialization_terms_for_retrieval_config(
                _canonical_row_to_knowledge_chunk(self.db, canonical),
                retrieval_config=normalized_config,
            ) or ("__empty__",)
            expected_frequencies: dict[str, int] = {}
            for term in expected_terms:
                expected_frequencies[term] = expected_frequencies.get(term, 0) + 1
            expected_frequencies = dict(sorted(expected_frequencies.items()))
            blob = bytes(materialization.embedding_vector)
            embedding_sha256 = hashlib.sha256(blob).hexdigest()
            expected_hash = compute_index_chunk_materialization_sha256(
                index_version_id=index.id,
                canonical_chunk_id=canonical.id,
                document_version_id=canonical.document_version_id,
                knowledge_base_id=index.knowledge_base_id,
                data_scope=index.data_scope,
                document_length=len(expected_terms),
                term_frequencies=expected_frequencies,
                embedding_dimensions=dimensions,
                embedding_sha256=embedding_sha256,
            )
            try:
                vector = deserialize_embedding_vector(
                    blob,
                    dimensions=dimensions,
                )
                validate_embedding_vector(vector, dimensions=dimensions)
            except Exception:
                reasons.append("index_materialization_vector_invalid")
                continue
            if (
                materialization.document_length != len(expected_terms)
                or materialization.term_frequencies != expected_frequencies
                or materialization.embedding_sha256 != embedding_sha256
                or materialization.materialization_sha256 != expected_hash
            ):
                reasons.append("index_materialization_hash_mismatch")
        return tuple(dict.fromkeys(reasons))

    def detect_source_drift(
        self,
        root_path: str | Path,
        *,
        knowledge_base_id: str,
        data_scope: str = "formal",
        runtime_signature: Mapping[str, Any] | None = None,
    ) -> DriftResult:
        from app.services.knowledge_parsers import DocumentParseError, SourceSnapshot

        root = Path(root_path).resolve()
        changed: list[int] = []
        missing: list[int] = []
        affected_indexes: set[int] = set()
        stale_count = 0
        documents = list(
            self.db.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.knowledge_base_id == knowledge_base_id,
                    KnowledgeDocument.data_scope == data_scope,
                    KnowledgeDocument.status != "retired",
                )
            )
        )
        for document in documents:
            latest = self.db.scalar(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.id.desc())
                .limit(1)
            )
            if latest is None:
                continue
            source_file = root.joinpath(*PurePosixPath(document.source_path).parts)
            reason: str | None = None
            if not source_file.is_file():
                document.status = "missing"
                missing.append(document.id)
                reason = "source_missing"
            else:
                try:
                    snapshot = SourceSnapshot.from_file(
                        source_file,
                        source_path=document.source_path,
                        source_version=latest.source_version,
                    )
                    current_hash = _source_hash_for_snapshot(snapshot)
                except (DocumentParseError, OSError):
                    current_hash = ""
                if current_hash != latest.source_sha256:
                    changed.append(document.id)
                    reason = "source_hash_mismatch"
                elif document.status == "missing":
                    document.status = "active"
            if reason is not None:
                index_ids, count = self._mark_indexes_for_document(
                    document.id, reason_code=reason
                )
                affected_indexes.update(index_ids)
                stale_count += count

        pointers = list(
            self.db.scalars(
                select(KnowledgeIndexPointer).where(
                    KnowledgeIndexPointer.knowledge_base_id == knowledge_base_id,
                    KnowledgeIndexPointer.data_scope == data_scope,
                    KnowledgeIndexPointer.active_index_version_id.is_not(None),
                )
            )
        )
        for pointer in pointers:
            index = self.db.get(IndexVersion, pointer.active_index_version_id)
            reasons = self.index_usability_reasons(
                index, runtime_signature=runtime_signature
            )
            runtime_reasons = [
                reason for reason in reasons if reason.startswith("runtime_")
            ]
            if index is not None and runtime_reasons:
                stale_count += self.mark_index_needs_reindex(
                    index.id, reason_code=runtime_reasons[0]
                )
                affected_indexes.add(index.id)
        self.db.flush()
        return DriftResult(
            changed_document_ids=tuple(sorted(set(changed))),
            missing_document_ids=tuple(sorted(set(missing))),
            affected_index_version_ids=tuple(sorted(affected_indexes)),
            stale_lineage_count=stale_count,
        )

    def mark_index_needs_reindex(
        self, index_version_id: int, *, reason_code: str
    ) -> int:
        index = self.db.get(IndexVersion, index_version_id)
        if index is None:
            raise KnowledgeLifecycleError("index_version_not_found")
        if index.status not in {"failed", "retired"}:
            index.status = "needs_reindex"
            index.failure_code = reason_code
        association_version_ids = list(
            self.db.scalars(
                select(IndexDocumentVersion.document_version_id).where(
                    IndexDocumentVersion.index_version_id == index.id
                )
            )
        )
        predicate = ArtifactSourceLineage.index_version_id == index.id
        if association_version_ids:
            predicate = predicate | ArtifactSourceLineage.document_version_id.in_(
                association_version_ids
            )
        result = self.db.execute(
            update(ArtifactSourceLineage)
            .where(
                predicate,
                ArtifactSourceLineage.freshness_status != "stale",
            )
            .values(
                freshness_status="stale",
                review_status="needs_review",
                stale_reason_code=reason_code,
            )
        )
        self.db.flush()
        return int(result.rowcount or 0)

    def backfill_evidence_sidecar_lineage(
        self,
        *,
        data_scope: str,
        knowledge_base_id: str | None = None,
        formal_gate_refs: Mapping[str, Any] | None = None,
    ) -> LineageBackfillResult:
        from app.schemas.evidence_sidecar import (
            EvidenceSidecar,
            EvidenceSidecarPointer,
            EvidenceSidecarPolicy,
        )
        from app.services.evidence_sidecar_service import (
            EvidenceSidecarIntegrityError,
            evidence_sidecar_agent_log_metadata,
            validate_evidence_sidecar,
        )
        from app.services.knowledge_authority import DatabaseKnowledgeAuthority

        if data_scope not in {"formal", "demo", "test"}:
            raise KnowledgeLifecycleError("backfill_data_scope_required")
        explicit_knowledge_base_id = str(
            knowledge_base_id or ""
        ).strip()
        logs = list(
            self.db.scalars(
                select(AgentLog)
                .where(
                    AgentLog.agent_key == "evidence_sidecar",
                    AgentLog.status == "success",
                )
                .order_by(AgentLog.id)
            )
        )
        invalid = 0
        created = 0
        reused = 0
        unresolved = 0
        resolved_gate_refs = dict(
            formal_gate_refs or DEFAULT_FORMAL_GATE_REFS
        )
        for log in logs:
            task = self.db.get(GenerationTask, log.task_id)
            if task is None:
                invalid += 1
                continue
            raw_output = log.output_data
            try:
                if (
                    log.agent_name != "EvidenceSidecarBuilder"
                    or log.error_message is not None
                    or not isinstance(raw_output, Mapping)
                    or set(raw_output)
                    != {"evidence_sidecar", "_evidence_sidecar_meta"}
                    or raw_output.get("_evidence_sidecar_meta")
                    != evidence_sidecar_agent_log_metadata()
                ):
                    raise EvidenceSidecarIntegrityError(
                        "sidecar log identity mismatch"
                    )
                raw_sidecar = raw_output.get("evidence_sidecar")
                sidecar = EvidenceSidecar.model_validate(raw_sidecar)
                validate_evidence_sidecar(sidecar)
                if sidecar.task_id != log.task_id:
                    raise EvidenceSidecarIntegrityError(
                        "sidecar task ownership mismatch"
                    )
                if (
                    task.status != "completed"
                    or task.result_course_id != sidecar.course_id
                ):
                    raise EvidenceSidecarIntegrityError(
                        "sidecar completed course ownership mismatch"
                    )
                log_input = log.input_data
                if (
                    not isinstance(log_input, Mapping)
                    or set(log_input) != {"policy"}
                ):
                    raise EvidenceSidecarIntegrityError(
                        "sidecar log policy shape mismatch"
                    )
                policy = EvidenceSidecarPolicy.model_validate(
                    log_input.get("policy")
                )
                options = (
                    task.generation_options
                    if isinstance(task.generation_options, Mapping)
                    else {}
                )
                persisted_policy = EvidenceSidecarPolicy.model_validate(
                    options.get("_evidence_sidecar_policy")
                )
                pointer = EvidenceSidecarPointer.model_validate(
                    options.get("_evidence_sidecar_meta")
                )
                if (
                    policy != persisted_policy
                    or policy.task_id != task.id
                    or policy.course_id != sidecar.course_id
                    or policy.phase4_package_sha256
                    != sidecar.phase4_package_sha256
                    or policy.artifact_binding_set_sha256
                    != sidecar.artifact_binding_set_sha256
                    or pointer.task_id != task.id
                    or pointer.course_id != sidecar.course_id
                    or pointer.agent_log_id != log.id
                    or pointer.sidecar_sha256 != sidecar.sidecar_sha256
                ):
                    raise EvidenceSidecarIntegrityError(
                        "sidecar policy or pointer mismatch"
                    )
            except (TypeError, ValueError, EvidenceSidecarIntegrityError):
                invalid += 1
                continue
            receipts = {
                receipt.raw_receipt_sha256: receipt
                for receipt in sidecar.receipt_summaries
            }
            chains = {
                chain.generation_unit_id: chain
                for chain in sidecar.attempt_chains
            }
            log_invalid = False
            pending_operations: list[
                tuple[str, str, str, str, list[dict[str, Any]], str, str]
            ] = []
            for binding in sidecar.artifact_bindings:
                chain = chains.get(binding.generation_unit_id)
                receipt = (
                    receipts.get(chain.contributing_receipt_sha256)
                    if chain is not None
                    else None
                )
                truth = _truth_from_receipt(receipt)
                if truth is None:
                    log_invalid = True
                    break
                execution_mode, provider_role = truth
                refs_by_base: dict[str, list[dict[str, Any]]] = {}
                for ref in binding.canonical_chunk_refs:
                    payload = ref.model_dump(mode="json")
                    refs_by_base.setdefault(ref.knowledge_base_id, []).append(payload)
                if explicit_knowledge_base_id and any(
                    base_id != explicit_knowledge_base_id
                    for base_id in refs_by_base
                ):
                    raise KnowledgeLifecycleError(
                        "backfill_knowledge_base_id_mismatch"
                    )
                if not refs_by_base:
                    if not explicit_knowledge_base_id:
                        raise KnowledgeLifecycleError(
                            "backfill_knowledge_base_id_required"
                        )
                    refs_by_base[explicit_knowledge_base_id] = [
                        {
                            "knowledge_base_id": explicit_knowledge_base_id,
                            "knowledge_base_version": "unresolved",
                            "artifact_selector": binding.artifact_selector,
                            "generation_unit_id": binding.generation_unit_id,
                            "reason_code": "knowledge_insufficient",
                        }
                    ]
                for knowledge_base_id, refs in refs_by_base.items():
                    pending_operations.append(
                        (
                            knowledge_base_id,
                            f"evidence_sidecar_{binding.artifact_kind}",
                            f"{log.id}:{binding.artifact_selector}",
                            binding.artifact_version,
                            refs,
                            execution_mode,
                            provider_role,
                        )
                    )
            if log_invalid:
                invalid += 1
                continue
            log_created = 0
            log_reused = 0
            log_unresolved = 0
            try:
                with self.db.begin_nested():
                    for (
                        operation_base_id,
                        artifact_type,
                        artifact_id,
                        artifact_version,
                        refs,
                        execution_mode,
                        provider_role,
                    ) in pending_operations:
                        authority = DatabaseKnowledgeAuthority(
                            self.db,
                            knowledge_base_id=operation_base_id,
                            data_scope=data_scope,
                        )
                        records = authority.record_lineage(
                            artifact_type=artifact_type,
                            artifact_id=artifact_id,
                            artifact_version=artifact_version,
                            canonical_refs=refs,
                            execution_mode=execution_mode,
                            provider_role=provider_role,
                            formal_gate_refs=resolved_gate_refs,
                            strict_current_index=False,
                        )
                        for record, was_created in records:
                            log_created += int(was_created)
                            log_reused += int(not was_created)
                            log_unresolved += int(
                                record.resolution_status == "unresolved"
                            )
            except (IntegrityError, ValueError):
                invalid += 1
                continue
            created += log_created
            reused += log_reused
            unresolved += log_unresolved
        return LineageBackfillResult(
            scanned_sidecar_count=len(logs),
            invalid_sidecar_count=invalid,
            created_lineage_count=created,
            reused_lineage_count=reused,
            unresolved_lineage_count=unresolved,
        )

    def _persist_parsed_chunks(
        self,
        *,
        document: KnowledgeDocument,
        version: DocumentVersion,
        parsed: Any,
        knowledge_base_version: str,
        legacy_chunks: Sequence[Any] | None,
    ) -> int:
        parsed_sections = {
            (
                tuple(section.heading_path),
                int(section.occurrence_index),
                section.content_sha256,
            ): section
            for section in parsed.sections
        }
        source_rows: list[dict[str, Any]] = []
        if legacy_chunks is not None:
            for legacy in legacy_chunks:
                section = parsed_sections.get(
                    (
                        tuple(legacy.heading_path),
                        int(legacy.occurrence_index),
                        legacy.content_sha256,
                    )
                )
                if section is None:
                    raise KnowledgeLifecycleError("legacy_chunk_parser_mismatch")
                source_rows.append(
                    {
                        "chunk_id": legacy.chunk_id,
                        "chunk_version": legacy.chunk_version,
                        "identity_version": legacy.identity_version,
                        "heading_path": list(legacy.heading_path),
                        "occurrence_index": legacy.occurrence_index,
                        "source_locator": dict(section.locator),
                        "content": legacy.content,
                        "excerpt": legacy.excerpt,
                        "content_sha256": legacy.content_sha256,
                        "metadata_payload": {
                            "document_title": legacy.document_title,
                            "heading": legacy.heading,
                            "domain": legacy.domain,
                            "difficulty": legacy.difficulty,
                            "knowledge_tags": list(legacy.knowledge_tags),
                            "prerequisites": list(legacy.prerequisites),
                        },
                        "verification_status": legacy.verification_status,
                        "verification_reasons": list(legacy.verification_reasons),
                    }
                )
        else:
            for section in parsed.sections:
                heading_path = list(section.heading_path)
                chunk_id = compute_chunk_id(
                    source_path=document.source_path,
                    heading_path=heading_path,
                    occurrence_index=section.occurrence_index,
                )
                chunk_version = compute_chunk_version(
                    chunk_id=chunk_id,
                    parser_version=parsed.parser_version,
                    source_version=version.source_version,
                    content_sha256=section.content_sha256,
                )
                source_rows.append(
                    {
                        "chunk_id": chunk_id,
                        "chunk_version": chunk_version,
                        "identity_version": CHUNK_IDENTITY_VERSION,
                        "heading_path": heading_path,
                        "occurrence_index": section.occurrence_index,
                        "source_locator": dict(section.locator),
                        "content": section.content,
                        "excerpt": _excerpt(section.content),
                        "content_sha256": section.content_sha256,
                        "metadata_payload": {
                            "document_title": heading_path[0]
                            if heading_path
                            else Path(document.source_path).stem,
                            "heading": section.title,
                            "knowledge_tags": [section.title]
                            if section.title
                            else [],
                            "domain": "",
                            "difficulty": "",
                            "prerequisites": [],
                        },
                        "verification_status": "verified",
                        "verification_reasons": [],
                    }
                )
        for sequence, row in enumerate(source_rows, start=1):
            self.db.add(
                CanonicalChunk(
                    document_version_id=version.id,
                    knowledge_base_id=version.knowledge_base_id,
                    knowledge_base_version=knowledge_base_version,
                    data_scope=version.data_scope,
                    chunk_id=row["chunk_id"],
                    chunk_version=row["chunk_version"],
                    identity_version=row["identity_version"],
                    source_path=document.source_path,
                    source_version=version.source_version,
                    parser_version=version.parser_version,
                    chunk_contract_version=CANONICAL_CHUNK_CONTRACT_VERSION,
                    sequence_no=sequence,
                    heading_path=row["heading_path"],
                    occurrence_index=row["occurrence_index"],
                    source_locator=row["source_locator"],
                    content=row["content"],
                    excerpt=row["excerpt"],
                    content_sha256=row["content_sha256"],
                    metadata_payload=row["metadata_payload"],
                    verification_status=row["verification_status"],
                    verification_reasons=row["verification_reasons"],
                )
            )
        self.db.flush()
        return len(source_rows)

    def _move_pointer(
        self,
        *,
        knowledge_base_id: str,
        index_version_id: int,
        expected_revision: int,
        index_key: str,
        data_scope: str,
        event_type: str,
        reason_code: str,
        runtime_signature: Mapping[str, Any] | None = None,
    ) -> ActivationResult:
        if expected_revision < 0:
            raise KnowledgeLifecycleError("expected_revision_invalid")
        target = self.db.get(IndexVersion, index_version_id)
        if target is None:
            raise KnowledgeLifecycleError("index_version_not_found")
        if (
            target.index_key != index_key
            or target.knowledge_base_id != knowledge_base_id
            or target.data_scope != data_scope
        ):
            raise KnowledgeLifecycleError("index_activation_scope_mismatch")
        if data_scope == "formal" and target.data_scope != "formal":
            raise KnowledgeLifecycleError("non_formal_index_activation_forbidden")
        if data_scope == "formal" and not _formal_index_provenance_allowed(
            target
        ):
            raise KnowledgeLifecycleError(
                "formal_index_provenance_forbidden"
            )
        if data_scope == "formal" and dict(
            target.formal_gate_refs or {}
        ) != DEFAULT_FORMAL_GATE_REFS:
            raise KnowledgeLifecycleError("formal_gate_state_mismatch")
        if data_scope == "formal":
            document_versions = list(
                self.db.scalars(
                    select(DocumentVersion)
                    .join(
                        IndexDocumentVersion,
                        IndexDocumentVersion.document_version_id
                        == DocumentVersion.id,
                    )
                    .where(
                        IndexDocumentVersion.index_version_id == target.id
                    )
                )
            )
            if any(
                version.execution_mode != "human_authored"
                or version.provider_role != "parser"
                or dict(version.formal_gate_refs or {})
                != DEFAULT_FORMAL_GATE_REFS
                for version in document_versions
            ):
                raise KnowledgeLifecycleError(
                    "formal_document_provenance_forbidden"
                )
        reasons = self.index_usability_reasons(
            target,
            runtime_signature=runtime_signature,
        )
        if reasons:
            raise KnowledgeLifecycleError(reasons[0])
        pointer = self._pointer(
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            index_key=index_key,
        )
        if pointer is None:
            if expected_revision != 0:
                raise KnowledgeIndexCASConflict()
            pointer = KnowledgeIndexPointer(
                index_key=index_key,
                knowledge_base_id=knowledge_base_id,
                data_scope=data_scope,
                active_index_version_id=None,
                revision=0,
            )
            try:
                with self.db.begin_nested():
                    self.db.add(pointer)
                    self.db.flush()
            except IntegrityError as exc:
                raise KnowledgeIndexCASConflict() from exc
            except OperationalError as exc:
                if _is_sqlite_lock_conflict(self.db, exc):
                    raise KnowledgeIndexCASConflict() from exc
                raise
        if pointer.revision != expected_revision:
            raise KnowledgeIndexCASConflict()
        previous_id = pointer.active_index_version_id
        try:
            result = self.db.execute(
                update(KnowledgeIndexPointer)
                .where(
                    KnowledgeIndexPointer.id == pointer.id,
                    KnowledgeIndexPointer.revision == expected_revision,
                )
                .values(
                    active_index_version_id=target.id,
                    revision=expected_revision + 1,
                )
            )
        except OperationalError as exc:
            if _is_sqlite_lock_conflict(self.db, exc):
                raise KnowledgeIndexCASConflict() from exc
            raise
        if result.rowcount != 1:
            raise KnowledgeIndexCASConflict()
        event = KnowledgeIndexEvent(
            pointer_id=pointer.id,
            index_key=index_key,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            event_type=event_type,
            from_index_version_id=previous_id,
            to_index_version_id=target.id,
            from_revision=expected_revision,
            to_revision=expected_revision + 1,
            reason_code=reason_code,
            event_metadata={
                "contract_version": KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
                "signature_sha256": target.signature_sha256,
            },
        )
        self.db.add(event)
        self.db.flush()
        return ActivationResult(
            pointer_id=pointer.id,
            index_version_id=target.id,
            revision=expected_revision + 1,
            event_id=event.id,
        )

    def _pointer(
        self, *, knowledge_base_id: str, data_scope: str, index_key: str
    ) -> KnowledgeIndexPointer | None:
        return self.db.scalar(
            select(KnowledgeIndexPointer).where(
                KnowledgeIndexPointer.index_key == index_key,
                KnowledgeIndexPointer.knowledge_base_id == knowledge_base_id,
                KnowledgeIndexPointer.data_scope == data_scope,
            )
        )

    def _mark_superseded_indexes(
        self,
        *,
        document_id: int,
        current_document_version_id: int,
        reason_code: str,
    ) -> tuple[tuple[int, ...], int]:
        old_version_ids = list(
            self.db.scalars(
                select(DocumentVersion.id).where(
                    DocumentVersion.document_id == document_id,
                    DocumentVersion.id != current_document_version_id,
                )
            )
        )
        if not old_version_ids:
            return (), 0
        index_ids = list(
            self.db.scalars(
                select(IndexDocumentVersion.index_version_id)
                .where(
                    IndexDocumentVersion.document_version_id.in_(old_version_ids)
                )
                .distinct()
            )
        )
        stale_count = 0
        for index_id in index_ids:
            stale_count += self.mark_index_needs_reindex(
                index_id, reason_code=reason_code
            )
        return tuple(sorted(set(index_ids))), stale_count

    def _mark_indexes_for_document(
        self, document_id: int, *, reason_code: str
    ) -> tuple[tuple[int, ...], int]:
        version_ids = list(
            self.db.scalars(
                select(DocumentVersion.id).where(
                    DocumentVersion.document_id == document_id
                )
            )
        )
        if not version_ids:
            return (), 0
        index_ids = list(
            self.db.scalars(
                select(IndexDocumentVersion.index_version_id)
                .where(
                    IndexDocumentVersion.document_version_id.in_(version_ids)
                )
                .distinct()
            )
        )
        count = 0
        for index_id in index_ids:
            count += self.mark_index_needs_reindex(
                index_id, reason_code=reason_code
            )
        return tuple(sorted(set(index_ids))), count

    def _mark_scope_indexes(
        self,
        *,
        knowledge_base_id: str,
        data_scope: str,
        reason_code: str,
    ) -> tuple[tuple[int, ...], int]:
        index_ids = list(
            self.db.scalars(
                select(IndexVersion.id).where(
                    IndexVersion.knowledge_base_id == knowledge_base_id,
                    IndexVersion.data_scope == data_scope,
                    IndexVersion.status.in_(
                        {"building", "built", "validated", "needs_reindex"}
                    ),
                )
            )
        )
        count = 0
        for index_id in index_ids:
            count += self.mark_index_needs_reindex(
                index_id, reason_code=reason_code
            )
        return tuple(sorted(set(index_ids))), count


def bootstrap_legacy_manifest(
    db: Session, root_path: str | Path, **kwargs: Any
) -> BootstrapResult:
    return KnowledgeLifecycleService(db).bootstrap_legacy_manifest(root_path, **kwargs)


def build_knowledge_index(
    db: Session, knowledge_base_id: str, **kwargs: Any
) -> IndexBuildResult:
    return KnowledgeLifecycleService(db).build_index(knowledge_base_id, **kwargs)


def validate_knowledge_index(
    db: Session, index_version_id: int
) -> IndexValidationResult:
    return KnowledgeLifecycleService(db).validate_index(index_version_id)


def activate_knowledge_index(db: Session, **kwargs: Any) -> ActivationResult:
    return KnowledgeLifecycleService(db).activate_index(**kwargs)


def rollback_knowledge_index(db: Session, **kwargs: Any) -> ActivationResult:
    return KnowledgeLifecycleService(db).rollback_index(**kwargs)


def knowledge_index_status(db: Session, **kwargs: Any) -> LifecycleStatus:
    return KnowledgeLifecycleService(db).get_status(**kwargs)


def detect_knowledge_source_drift(
    db: Session, root_path: str | Path, **kwargs: Any
) -> DriftResult:
    return KnowledgeLifecycleService(db).detect_source_drift(root_path, **kwargs)


def backfill_evidence_sidecar_lineage(
    db: Session, **kwargs: Any
) -> LineageBackfillResult:
    return KnowledgeLifecycleService(db).backfill_evidence_sidecar_lineage(**kwargs)


def select_count(column: Any) -> Select[tuple[int]]:
    from sqlalchemy import func

    return select(func.count(column))


def _index_build_result(index: IndexVersion, *, reused: bool) -> IndexBuildResult:
    return IndexBuildResult(
        index_version_id=index.id,
        version_key=index.version_key,
        signature_sha256=index.signature_sha256,
        status=index.status,
        reused=reused,
        failure_code=index.failure_code,
    )


def _version_sort_key(db: Session, version: DocumentVersion) -> tuple[str, int]:
    document = db.get(KnowledgeDocument, version.document_id)
    return (
        document.source_path if document is not None else "",
        version.id or 0,
    )


def _document_version_knowledge_base_version(
    db: Session, version: DocumentVersion
) -> str | None:
    value = db.scalar(
        select(CanonicalChunk.knowledge_base_version)
        .where(CanonicalChunk.document_version_id == version.id)
        .order_by(CanonicalChunk.sequence_no)
        .limit(1)
    )
    if value is not None:
        return str(value)
    metadata = (
        version.parse_metadata
        if isinstance(version.parse_metadata, Mapping)
        else {}
    )
    stored = str(metadata.get("knowledge_base_version") or "").strip()
    return stored or None


def _source_hash_for_snapshot(snapshot: Any) -> str:
    from app.services.knowledge_parsers import DocumentParseError, parse_document

    try:
        return str(parse_document(snapshot).source_sha256).lower()
    except DocumentParseError:
        return ""


def _runtime_signature_for_index(index: IndexVersion) -> dict[str, Any]:
    from app.services.knowledge_parsers import parser_signature

    available = parser_signature()
    parser_rows: list[dict[str, str]] = []
    stored_rows = (
        index.parser_signature.get("parsers")
        if isinstance(index.parser_signature, Mapping)
        else None
    )
    for stored in stored_rows if isinstance(stored_rows, list) else ():
        if not isinstance(stored, Mapping):
            continue
        parser_name = str(stored.get("parser_name") or "").strip()
        actual = available.get(parser_name)
        if actual is None:
            continue
        parser_rows.append(
            {
                "parser_name": parser_name,
                "parser_version": actual["parser_version"],
                "parser_library": actual["parser_library"],
                "parser_library_version": actual["parser_library_version"],
            }
        )
    parser_rows.sort(
        key=lambda item: (
            item["parser_name"],
            item["parser_version"],
            item["parser_library"],
            item["parser_library_version"],
        )
    )
    return {
        "parser": {
            "contract_version": "knowledge.parser-signature.v1",
            "parsers": parser_rows,
        },
        "chunker": {
            "contract_version": CANONICAL_CHUNK_CONTRACT_VERSION,
            "identity_version": CHUNK_IDENTITY_VERSION,
            "strategy": "parser-section-v1",
        },
        "embedding": dict(EMBEDDING_NONE_SIGNATURE),
        "retrieval": dict(KEYWORD_BASELINE_CONFIG),
    }


def _canonical_row_to_knowledge_chunk(
    db: Session,
    row: CanonicalChunk,
) -> Any:
    from app.services.markdown_knowledge_service import (
        KnowledgeChunk,
        _normalize_list,
    )

    metadata = (
        dict(row.metadata_payload)
        if isinstance(row.metadata_payload, Mapping)
        else {}
    )
    version = db.get(DocumentVersion, row.document_version_id)
    heading_path = [
        str(item) for item in (row.heading_path or []) if str(item).strip()
    ]
    return KnowledgeChunk(
        chunk_id=row.chunk_id,
        chunk_version=row.chunk_version,
        identity_version=row.identity_version,
        document_title=str(
            metadata.get("document_title")
            or (heading_path[0] if heading_path else row.source_path)
        ),
        heading=str(
            metadata.get("heading")
            or (heading_path[-1] if heading_path else "")
        ),
        source_path=row.source_path,
        domain=str(metadata.get("domain") or ""),
        difficulty=str(metadata.get("difficulty") or ""),
        knowledge_tags=_normalize_list(metadata.get("knowledge_tags")),
        prerequisites=_normalize_list(metadata.get("prerequisites")),
        excerpt=row.excerpt,
        content=row.content,
        heading_path=heading_path,
        occurrence_index=row.occurrence_index,
        parser_version=row.parser_version,
        source_version=row.source_version,
        source_sha256=version.source_sha256 if version is not None else "",
        content_sha256=row.content_sha256,
        knowledge_base_id=row.knowledge_base_id,
        knowledge_base_version=row.knowledge_base_version,
        verification_status=row.verification_status,
        verification_reasons=list(row.verification_reasons or []),
    )


def _materialization_terms_for_retrieval_config(
    chunk: Any,
    *,
    retrieval_config: Mapping[str, Any],
) -> tuple[str, ...]:
    """Rebuild the exact lexical view signed by an index configuration.

    The v2 candidate deliberately excludes document-level metadata from BM25,
    while legacy v1 materializations included it.  Validation must select the
    frozen view from the stored index configuration, not the currently active
    candidate, so historical retrieval rows stay auditable and a v2 index is
    never accepted with v1 term statistics.
    """

    from app.services.knowledge_retrieval_service import (
        LEGACY_HYBRID_RETRIEVAL_CONFIG_V1,
        _tokens_for_config,
        embedding_text,
        lexical_materialization_text,
        normalized_retrieval_config,
    )

    config = normalized_retrieval_config(retrieval_config)
    lexical_text = (
        embedding_text(chunk)
        if config["tokenizer"]
        == LEGACY_HYBRID_RETRIEVAL_CONFIG_V1["tokenizer"]
        else lexical_materialization_text(chunk)
    )
    return _tokens_for_config(
        lexical_text,
        config=config,
        query=False,
    )


def _truth_from_receipt(receipt: Any) -> tuple[str, str] | None:
    if receipt is None:
        return None
    outcome = str(getattr(receipt, "outcome", "") or "").strip()
    mode = str(getattr(receipt, "invocation_mode", "") or "").strip()
    dispatch_count = int(getattr(receipt, "physical_dispatch_count", 0) or 0)
    if outcome == "missing":
        if mode == "rule_fallback" and dispatch_count == 0:
            return "fallback", "none"
        return None
    if outcome != "accepted":
        return None
    if mode == "live" and dispatch_count > 0:
        return "real_provider", "generation"
    if mode == "rule_fallback" and dispatch_count == 0:
        return "fallback", "none"
    if mode == "test_double":
        return "mock", "generation"
    return None


def _is_sqlite_lock_conflict(db: Session, exc: OperationalError) -> bool:
    bind = db.get_bind()
    if bind.dialect.name != "sqlite":
        return False
    message = str(getattr(exc, "orig", exc)).casefold()
    return "database is locked" in message or "database table is locked" in message


def _required_text(value: Any, code: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise KnowledgeLifecycleError(code)
    return normalized


def _index_version_key(
    *,
    signature_sha256: str,
    build_request_key: Any,
) -> str:
    normalized = _required_text(
        build_request_key, "build_request_key_missing"
    )
    if len(normalized) > 128:
        raise KnowledgeLifecycleError("build_request_key_too_long")
    signature = _sha256_text(
        signature_sha256, "index_signature_hash_invalid"
    )
    if normalized == "default":
        return f"index-{signature[:32]}"
    request_hash = canonical_sha256(
        {
            "contract_version": "knowledge.index-build-request.v1",
            "build_request_key": normalized,
        }
    )
    return f"index-{signature[:24]}-{request_hash[:16]}"


def _sha256_text(value: Any, code: str) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise KnowledgeLifecycleError(code)
    return normalized


def _is_within_excluded_runtime_roots(
    path: Path,
    roots: Sequence[Path],
) -> bool:
    """Return whether an already verified nested runtime bundle owns ``path``."""

    resolved = path.resolve()
    for root in roots:
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        return True
    return False


def _safe_source_path(value: Any) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    normalized = normalize_source_path(raw)
    path = PurePosixPath(normalized)
    if (
        not normalized
        or raw.startswith("/")
        or path.is_absolute()
        or ".." in path.parts
        or any(":" in part for part in path.parts)
    ):
        raise KnowledgeLifecycleError("source_path_invalid")
    return normalized


def _source_format(source_path: str, media_type: Any) -> str:
    suffix = PurePosixPath(source_path).suffix.lower()
    by_suffix = {
        ".md": "markdown",
        ".markdown": "markdown",
        ".pdf": "pdf",
        ".docx": "docx",
        ".pptx": "pptx",
        ".html": "html",
        ".htm": "html",
    }
    result = by_suffix.get(suffix)
    if result is not None:
        return result
    media = str(media_type or "").lower()
    if "markdown" in media:
        return "markdown"
    if media == "application/pdf":
        return "pdf"
    if "wordprocessingml" in media:
        return "docx"
    if "presentationml" in media:
        return "pptx"
    if "html" in media:
        return "html"
    raise KnowledgeLifecycleError("source_format_unsupported")


def _formal_index_provenance_allowed(index: IndexVersion) -> bool:
    embedding = (
        dict(index.embedding_signature)
        if isinstance(index.embedding_signature, Mapping)
        else {}
    )
    retrieval = (
        dict(index.retrieval_config)
        if isinstance(index.retrieval_config, Mapping)
        else {}
    )
    if (
        index.execution_mode == "offline_rule"
        and index.provider_role == "none"
    ):
        return (
            embedding == EMBEDDING_NONE_SIGNATURE
            and retrieval == KEYWORD_BASELINE_CONFIG
        )
    from app.services.knowledge_retrieval_service import (
        BGE_CODE_TOKEN_EMPHASIS_POLICY,
        BGE_DOCUMENT_SERIALIZATION_VERSION,
        BGE_LOCKED_DEPENDENCIES,
        BGE_MAX_LENGTH,
        BGE_MODEL_DIMENSIONS,
        BGE_MODEL_ID,
        BGE_MODEL_REVISION,
        BGE_MODEL_WEIGHTS_BYTES,
        BGE_MODEL_WEIGHTS_SHA256,
        BGE_QUERY_INSTRUCTION,
        BGE_QUERY_SERIALIZATION_VERSION,
        BGE_SNAPSHOT_FILE_COUNT,
        BGE_SNAPSHOT_MANIFEST_SHA256,
        EMBEDDING_SIGNATURE_CONTRACT_VERSION,
        HYBRID_RETRIEVAL_CONFIG,
        VECTOR_REPRESENTATION,
        VECTOR_REPRESENTATION_SHA256,
        VECTOR_SCORE_SPACE,
    )

    # Stage 6 permits a pinned, CPU-only local encoder for a formal-scope
    # index. This is real embedding execution, but it is neither a remote
    # Provider call nor evidence that REAL_LLM has been verified.
    return (
        index.execution_mode == "real_provider"
        and index.provider_role == "embedding"
        and retrieval == HYBRID_RETRIEVAL_CONFIG
        and embedding.get("contract_version")
        == EMBEDDING_SIGNATURE_CONTRACT_VERSION
        and embedding.get("provider_role") == "embedding"
        and embedding.get("mode") == "local"
        and embedding.get("provider") == "huggingface-transformers"
        and embedding.get("model") == BGE_MODEL_ID
        and embedding.get("revision") == BGE_MODEL_REVISION
        and embedding.get("weights_sha256") == BGE_MODEL_WEIGHTS_SHA256
        and embedding.get("weights_bytes") == BGE_MODEL_WEIGHTS_BYTES
        and embedding.get("snapshot_manifest_sha256")
        == BGE_SNAPSHOT_MANIFEST_SHA256
        and embedding.get("snapshot_file_count") == BGE_SNAPSHOT_FILE_COUNT
        and embedding.get("dimensions") == BGE_MODEL_DIMENSIONS
        and embedding.get("pooling") == "cls"
        and embedding.get("normalization") == "l2"
        and embedding.get("dtype") == "float32"
        and embedding.get("device") == "cpu"
        and embedding.get("max_length") == BGE_MAX_LENGTH
        and embedding.get("document_serialization_version")
        == BGE_DOCUMENT_SERIALIZATION_VERSION
        and embedding.get("query_serialization_version")
        == BGE_QUERY_SERIALIZATION_VERSION
        and embedding.get("query_code_token_emphasis")
        == BGE_CODE_TOKEN_EMPHASIS_POLICY
        and embedding.get("query_instruction") == BGE_QUERY_INSTRUCTION
        and embedding.get("vector_score_space") == VECTOR_SCORE_SPACE
        and embedding.get("vector_representation")
        == VECTOR_REPRESENTATION
        and embedding.get("vector_representation_sha256")
        == VECTOR_REPRESENTATION_SHA256
        and embedding.get("dependencies") == BGE_LOCKED_DEPENDENCIES
        and embedding.get("dependency_version_policy")
        == "exact-public-version-local-build-suffix-allowed"
        and embedding.get("local_files_only") is True
        and embedding.get("trust_remote_code") is False
    )


def _validate_truth_dimensions(
    data_scope: str, execution_mode: str, provider_role: str
) -> None:
    if data_scope not in {"formal", "demo", "test"}:
        raise KnowledgeLifecycleError("data_scope_invalid")
    if execution_mode not in {
        "real_provider",
        "offline_rule",
        "seed",
        "mock",
        "fallback",
        "human_authored",
    }:
        raise KnowledgeLifecycleError("execution_mode_invalid")
    if provider_role not in {
        "generation",
        "embedding",
        "reranker",
        "parser",
        "media",
        "none",
    }:
        raise KnowledgeLifecycleError("provider_role_invalid")


def _excerpt(content: str, *, limit: int = 260) -> str:
    text = " ".join(content.strip().split())
    return text if len(text) <= limit else f"{text[:limit].rstrip()}..."


def _document_title(parsed: Any, legacy_chunks: Sequence[Any] | None) -> str:
    if legacy_chunks:
        title = str(getattr(legacy_chunks[0], "document_title", "") or "").strip()
        if title:
            return title
    for section in parsed.sections:
        if section.heading_path:
            return str(section.heading_path[0])
        if section.title:
            return str(section.title)
    return Path(parsed.source_path).stem
