from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeIndexPointer,
    KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
    RetrievalRun,
    RetrievalRunHit,
)
from app.services.canonical_hash_service import canonical_sha256, canonical_json_value
from app.services.knowledge_evidence_identity import (
    compute_content_sha256,
    normalize_source_path,
    parse_positive_occurrence_index,
)
from app.services.markdown_knowledge_service import (
    KnowledgeChunk,
    KnowledgeSearchResult,
    _coverage,
    _dedupe,
    _insufficiency_reasons,
    _keywords,
    _normalize_heading_path,
    _normalize_list,
    _score_chunk,
)


@runtime_checkable
class KnowledgeAuthority(Protocol):
    """Canonical authority consumed by generation, evidence and Tutor code."""

    def search(
        self,
        *,
        query: str,
        tags: list[str] | None = None,
        top_k: int = 6,
    ) -> KnowledgeSearchResult: ...

    def list_chunks(self) -> list[KnowledgeChunk]: ...

    def resolve_locator(
        self, locator: Mapping[str, Any]
    ) -> KnowledgeChunk | None: ...

    def resolve_selector(
        self, selector: Mapping[str, Any]
    ) -> KnowledgeChunk | None: ...


class DatabaseKnowledgeAuthority:
    """Database-only canonical authority.

    Current reads require a validated active index. Historical selector reads
    require exact ``chunk_id`` plus ``chunk_version`` and intentionally bypass
    the active pointer so old evidence remains replayable. No method scans a
    source directory or falls back to ``MarkdownKnowledgeBase``.
    """

    def __init__(
        self,
        db: Session,
        *,
        knowledge_base_id: str,
        data_scope: str = "formal",
        index_key: str = "canonical-keyword",
        runtime_signature: Mapping[str, Any] | None = None,
        embedding_provider: Any | None = None,
        retrieval_config: Mapping[str, Any] | None = None,
        allow_keyword_fallback: bool = False,
    ) -> None:
        self.db = db
        self.knowledge_base_id = str(knowledge_base_id).strip()
        self.data_scope = data_scope
        self.index_key = index_key
        self.runtime_signature = (
            dict(runtime_signature) if runtime_signature is not None else None
        )
        self.embedding_provider = embedding_provider
        self.retrieval_config = (
            dict(retrieval_config) if retrieval_config is not None else None
        )
        self.allow_keyword_fallback = bool(allow_keyword_fallback)
        if not self.knowledge_base_id:
            raise ValueError("knowledge_base_id is required")
        if data_scope not in {"formal", "demo", "test"}:
            raise ValueError("invalid data_scope")

    def search(
        self,
        *,
        query: str,
        tags: list[str] | None = None,
        top_k: int = 6,
    ) -> KnowledgeSearchResult:
        normalized_tags = _dedupe(_normalize_list(tags))
        query_terms = _dedupe([*_keywords(query), *normalized_tags])
        chunks, index, authority_reasons = self._current_chunks()
        if authority_reasons:
            return self._insufficient_result(
                query=query,
                tags=normalized_tags,
                reasons=authority_reasons,
                index=index,
            )

        from app.services.knowledge_term_policy import classify_required_points

        qualification = classify_required_points(normalized_tags, chunks)
        qualified_chunk_ids = {
            chunk_id
            for chunk_ids in qualification.supporting_chunk_ids_by_required_point.values()
            for chunk_id in chunk_ids
        }
        scored: list[KnowledgeChunk] = []
        for chunk in chunks:
            if normalized_tags and chunk.chunk_id not in qualified_chunk_ids:
                continue
            score = _score_chunk(chunk, query_terms)
            if score <= 0:
                continue
            scored.append(
                KnowledgeChunk(**{**chunk.__dict__, "score": round(score, 4)})
            )
        scored.sort(
            key=lambda item: (
                -item.score,
                item.source_path,
                tuple(item.heading_path),
                item.occurrence_index,
            )
        )
        retrieved = scored[: max(1, int(top_k))]
        found_blob = " ".join(
            " ".join(
                (
                    chunk.heading,
                    chunk.document_title,
                    " ".join(chunk.knowledge_tags),
                    chunk.excerpt,
                )
            )
            for chunk in retrieved
        ).lower()
        retrieved_classification = classify_required_points(
            normalized_tags, retrieved
        )
        missing_points = list(
            retrieved_classification.missing_required_points
        )
        coverage = _coverage(query_terms, found_blob)
        insufficiency_reasons = _insufficiency_reasons(
            retrieved=retrieved,
            coverage=coverage,
            normalized_tags=normalized_tags,
            missing_points=missing_points,
        )
        knowledge_base_version = (
            retrieved[0].knowledge_base_version
            if retrieved
            else _index_knowledge_base_version(self.db, index)
        )
        return KnowledgeSearchResult(
            query=query,
            tags=normalized_tags,
            retrieved_chunks=retrieved,
            missing_points=missing_points,
            knowledge_insufficient=bool(insufficiency_reasons),
            insufficiency_reasons=insufficiency_reasons,
            coverage=coverage,
            root_path=f"db://knowledge-index/{index.id}",
            knowledge_base_id=self.knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            manifest_status="verified",
            manifest_reasons=[],
            supported_required_points=list(
                retrieved_classification.supported_required_points
            ),
            missing_required_points=missing_points,
            supporting_chunk_ids_by_required_point={
                point: list(chunk_ids)
                for point, chunk_ids in (
                    retrieved_classification.supporting_chunk_ids_by_required_point.items()
                )
            },
        )

    def list_chunks(self) -> list[KnowledgeChunk]:
        chunks, _index, reasons = self._current_chunks()
        return [] if reasons else chunks

    def resolve_locator(
        self, locator: Mapping[str, Any]
    ) -> KnowledgeChunk | None:
        """Resolve a locator only inside the current validated index."""

        source_path = normalize_source_path(
            str(locator.get("source_path") or "")
        )
        heading_path = _normalize_heading_path(locator.get("heading_path"))
        occurrence_index, valid_occurrence = parse_positive_occurrence_index(
            locator.get("occurrence_index")
        )
        expected_source_version = str(
            locator.get("source_version") or ""
        ).strip()
        if (
            not source_path
            or not heading_path
            or not valid_occurrence
            or occurrence_index < 1
        ):
            return None
        chunks, _index, reasons = self._current_chunks()
        if reasons:
            return None
        matches = [
            chunk
            for chunk in chunks
            if chunk.source_path == source_path
            and chunk.heading_path == heading_path
            and chunk.occurrence_index == occurrence_index
            and (
                not expected_source_version
                or chunk.source_version == expected_source_version
            )
        ]
        return matches[0] if len(matches) == 1 else None

    def resolve_selector(
        self, selector: Mapping[str, Any]
    ) -> KnowledgeChunk | None:
        """Resolve an exact historical selector without consulting files."""

        row = self._resolve_selector_row(selector)
        return self._to_knowledge_chunk(row) if row is not None else None

    def record_lineage(
        self,
        *,
        artifact_type: str,
        artifact_id: str | int,
        artifact_version: str,
        canonical_refs: Sequence[Mapping[str, Any] | Any],
        execution_mode: str,
        provider_role: str,
        formal_gate_refs: Mapping[str, Any] | None = None,
        index_version_id: int | None = None,
        strict_current_index: bool = True,
    ) -> list[tuple[ArtifactSourceLineage, bool]]:
        """Idempotently bind artifact refs in the caller-owned transaction."""

        if not artifact_type or not str(artifact_id) or not artifact_version:
            raise ValueError("artifact identity is required")
        pointed_index = self._pointed_index()
        active_index = self._active_index(mark_drift=False)
        chosen_index_id = (
            index_version_id
            if index_version_id is not None
            else (
                pointed_index.id
                if strict_current_index and pointed_index is not None
                else None
            )
        )
        selected_index = (
            self.db.get(IndexVersion, chosen_index_id)
            if chosen_index_id is not None
            else None
        )
        if chosen_index_id is not None and (
            selected_index is None
            or selected_index.knowledge_base_id != self.knowledge_base_id
            or selected_index.data_scope != self.data_scope
        ):
            raise ValueError("lineage index scope mismatch")
        results: list[tuple[ArtifactSourceLineage, bool]] = []
        seen_hashes: set[str] = set()
        normalized_gate_refs = dict(formal_gate_refs or {})
        for raw_ref in canonical_refs:
            payload = canonical_json_value(raw_ref)
            if not isinstance(payload, dict):
                raise ValueError("canonical ref must be an object")
            payload = {str(key): value for key, value in payload.items()}
            ref_hash = canonical_sha256(payload)
            if ref_hash in seen_hashes:
                continue
            seen_hashes.add(ref_hash)
            existing = self.db.scalar(
                select(ArtifactSourceLineage).where(
                    ArtifactSourceLineage.artifact_type == artifact_type,
                    ArtifactSourceLineage.artifact_id == str(artifact_id),
                    ArtifactSourceLineage.artifact_version == artifact_version,
                    ArtifactSourceLineage.knowledge_base_id
                    == self.knowledge_base_id,
                    ArtifactSourceLineage.data_scope == self.data_scope,
                    ArtifactSourceLineage.canonical_ref_hash == ref_hash,
                )
            )
            if existing is not None:
                if (
                    existing.canonical_ref != payload
                    or existing.knowledge_base_id != self.knowledge_base_id
                    or existing.data_scope != self.data_scope
                    or existing.execution_mode != execution_mode
                    or existing.provider_role != provider_role
                    or dict(existing.formal_gate_refs or {})
                    != normalized_gate_refs
                ):
                    raise ValueError("artifact lineage identity conflict")
                results.append((existing, False))
                continue
            if (
                strict_current_index
                and index_version_id is not None
                and (
                    pointed_index is None
                    or pointed_index.id != index_version_id
                )
            ):
                raise ValueError("lineage index is not the active index")
            row = self._resolve_selector_row(payload)
            resolved = row is not None
            if (
                strict_current_index
                and row is not None
                and (
                    active_index is None
                    or active_index.id != chosen_index_id
                    or not self._index_contains_document_version(
                        chosen_index_id, row.document_version_id
                    )
                )
            ):
                raise ValueError(
                    "canonical ref is outside the active index"
                )
            lineage_index_id = chosen_index_id
            stale_reason_code: str | None = None
            stale_at_creation = (
                selected_index is not None
                and selected_index.status != "validated"
            )
            if not strict_current_index:
                if active_index is None:
                    stale_at_creation = True
                    stale_reason_code = (
                        pointed_index.failure_code
                        if pointed_index is not None
                        and pointed_index.failure_code
                        else (
                            "index_needs_reindex"
                            if pointed_index is not None
                            else "active_index_missing"
                        )
                    )
                elif row is None:
                    stale_at_creation = True
                    stale_reason_code = "canonical_ref_unresolved"
                elif not self._index_contains_document_version(
                    active_index.id, row.document_version_id
                ):
                    stale_at_creation = True
                    stale_reason_code = (
                        "historical_ref_outside_active_index"
                    )
            if (
                stale_at_creation
                and stale_reason_code is None
                and selected_index is not None
            ):
                stale_reason_code = (
                    selected_index.failure_code
                    or "index_needs_reindex"
                )
            lineage = ArtifactSourceLineage(
                contract_version=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
                artifact_type=artifact_type,
                artifact_id=str(artifact_id),
                artifact_version=artifact_version,
                knowledge_base_id=self.knowledge_base_id,
                canonical_ref_hash=ref_hash,
                canonical_ref=payload,
                document_version_id=row.document_version_id if row else None,
                canonical_chunk_id=row.id if row else None,
                index_version_id=lineage_index_id,
                resolution_status="resolved" if resolved else "unresolved",
                freshness_status="stale" if stale_at_creation else "fresh",
                review_status=(
                    "not_required"
                    if resolved and not stale_at_creation
                    else "needs_review"
                ),
                unresolved_reason_code=(
                    None if resolved else "canonical_ref_unresolved"
                ),
                stale_reason_code=stale_reason_code,
                data_scope=self.data_scope,
                execution_mode=execution_mode,
                provider_role=provider_role,
                formal_gate_refs=normalized_gate_refs,
            )
            self.db.add(lineage)
            self.db.flush()
            results.append((lineage, True))
        return results

    def _current_chunks(
        self,
    ) -> tuple[list[KnowledgeChunk], IndexVersion | None, tuple[str, ...]]:
        index, reasons = self._active_index_with_reasons(mark_drift=True)
        if index is None or reasons:
            return [], index, reasons
        associations = list(
            self.db.scalars(
                select(IndexDocumentVersion)
                .where(IndexDocumentVersion.index_version_id == index.id)
                .order_by(IndexDocumentVersion.document_order)
            )
        )
        chunks: list[KnowledgeChunk] = []
        for association in associations:
            rows = list(
                self.db.scalars(
                    select(CanonicalChunk)
                    .where(
                        CanonicalChunk.document_version_id
                        == association.document_version_id,
                        CanonicalChunk.knowledge_base_id
                        == self.knowledge_base_id,
                        CanonicalChunk.data_scope == self.data_scope,
                    )
                    .order_by(CanonicalChunk.sequence_no)
                )
            )
            chunks.extend(self._to_knowledge_chunk(row) for row in rows)
        if not chunks:
            return [], index, ("active_index_chunks_missing",)
        return chunks, index, ()

    def _active_index(
        self, *, mark_drift: bool
    ) -> IndexVersion | None:
        index, reasons = self._active_index_with_reasons(mark_drift=mark_drift)
        return index if not reasons else None

    def _pointed_index(self) -> IndexVersion | None:
        pointer = self.db.scalar(
            select(KnowledgeIndexPointer).where(
                KnowledgeIndexPointer.index_key == self.index_key,
                KnowledgeIndexPointer.knowledge_base_id
                == self.knowledge_base_id,
                KnowledgeIndexPointer.data_scope == self.data_scope,
            )
        )
        if pointer is None or pointer.active_index_version_id is None:
            return None
        return self.db.get(IndexVersion, pointer.active_index_version_id)

    def _active_index_with_reasons(
        self, *, mark_drift: bool
    ) -> tuple[IndexVersion | None, tuple[str, ...]]:
        from app.services.knowledge_lifecycle_service import (
            KnowledgeLifecycleService,
        )

        pointer = self.db.scalar(
            select(KnowledgeIndexPointer).where(
                KnowledgeIndexPointer.index_key == self.index_key,
                KnowledgeIndexPointer.knowledge_base_id
                == self.knowledge_base_id,
                KnowledgeIndexPointer.data_scope == self.data_scope,
            )
        )
        index = (
            self.db.get(IndexVersion, pointer.active_index_version_id)
            if pointer is not None
            and pointer.active_index_version_id is not None
            else None
        )
        service = KnowledgeLifecycleService(self.db)
        effective_runtime_signature = self.runtime_signature
        if (
            effective_runtime_signature is None
            and index is not None
            and self.embedding_provider is not None
        ):
            from app.services.knowledge_retrieval_service import (
                HYBRID_RETRIEVAL_CONFIG,
            )

            if (
                isinstance(index.retrieval_config, Mapping)
                and index.retrieval_config.get("contract_version")
                == HYBRID_RETRIEVAL_CONFIG["contract_version"]
            ):
                effective_runtime_signature = {
                    "embedding": dict(self.embedding_provider.signature),
                    "retrieval": dict(
                        self.retrieval_config or HYBRID_RETRIEVAL_CONFIG
                    ),
                }
        reasons = service.index_usability_reasons(
            index,
            runtime_signature=effective_runtime_signature,
            check_runtime=(
                effective_runtime_signature is not None
                or index is None
                or not (
                    isinstance(index.retrieval_config, Mapping)
                    and index.retrieval_config.get("contract_version")
                    == "knowledge.retrieval.v1"
                )
            ),
        )
        drift_reasons = [
            reason
            for reason in reasons
            if reason.startswith("runtime_")
            or reason
            in {
                "index_signature_corrupt",
                "index_document_drift",
                "index_materialization_count_mismatch",
                "index_materialization_binding_invalid",
                "index_materialization_vector_invalid",
                "index_materialization_hash_mismatch",
                "index_embedding_retrieval_representation_mismatch",
            }
        ]
        if index is not None and drift_reasons and mark_drift:
            service.mark_index_needs_reindex(
                index.id, reason_code=drift_reasons[0]
            )
            reasons = tuple(dict.fromkeys((*reasons, "index_needs_reindex")))
        return index, reasons

    def search_with_trace(
        self,
        request: Any,
        *,
        embedding_provider: Any | None = None,
    ) -> Any:
        """Run one frozen hybrid retrieval and persist its privacy-safe trace.

        The caller owns the surrounding transaction. This method flushes the
        immutable run and hit rows but never commits.
        """

        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            HYBRID_RETRIEVAL_CONFIG,
            HybridMaterialization,
            RetrievalHitV1,
            RetrievalRequestV1,
            TracedKnowledgeSearchResult,
            bm25_rank,
            deserialize_embedding_vector,
            elapsed_ms,
            hybrid_rank_with_signals,
            normalized_retrieval_config,
            query_sha256,
        )

        if not isinstance(request, RetrievalRequestV1):
            raise TypeError("request must be RetrievalRequestV1")
        started = __import__("time").perf_counter()
        tags = list(request.required_points)
        chunks, index, authority_reasons = self._current_chunks()
        strategy = (
            str(index.retrieval_config.get("strategy") or "unavailable")
            if index is not None
            and isinstance(index.retrieval_config, Mapping)
            else "unavailable"
        )
        if authority_reasons:
            result = self._insufficient_result(
                query=request.query,
                tags=tags,
                reasons=authority_reasons,
                index=index,
            )
            latency = elapsed_ms(started)
            run_id = self._persist_retrieval_run(
                request=request,
                index=index,
                hits=(),
                materialization_by_identity={},
                status="failed",
                candidate_count=0,
                latency_ms=latency,
                fallback_used=False,
                fallback_reason_code=None,
                safety_reason_code=authority_reasons[0],
                physical_call_count=0,
                execution_mode="offline_rule",
                provider_role="none",
                hybrid_success=False,
                result=result,
            )
            return TracedKnowledgeSearchResult(
                result=result,
                strategy=strategy,
                index_version_id=index.id if index is not None else None,
                query_sha256=query_sha256(request.query),
                latency_ms=latency,
                fallback_used=False,
                hybrid_success=False,
                safety_reason_code=authority_reasons[0],
                truth_dimensions=self._retrieval_truth_dimensions(
                    request=request,
                    execution_mode="offline_rule",
                    provider_role="none",
                    hybrid_success=False,
                    result=result,
                    safety_reason_code=authority_reasons[0],
                ),
                retrieval_run_id=run_id,
            )
        try:
            active_retrieval_config_matches = (
                index is not None
                and normalized_retrieval_config(index.retrieval_config)
                == normalized_retrieval_config(HYBRID_RETRIEVAL_CONFIG)
            )
        except (EmbeddingError, KeyError, TypeError, ValueError):
            active_retrieval_config_matches = False
        # A matching contract-version and strategy name are insufficient: the
        # lexical representation and refusal rules are signed retrieval
        # semantics.  Refuse an old materialization rather than silently
        # interpreting it with the current candidate.
        if not active_retrieval_config_matches:
            result = self._insufficient_result(
                query=request.query,
                tags=tags,
                reasons=("hybrid_index_not_active",),
                index=index,
            )
            return TracedKnowledgeSearchResult(
                result=result,
                strategy=strategy,
                index_version_id=index.id if index is not None else None,
                query_sha256=query_sha256(request.query),
                latency_ms=elapsed_ms(started),
                fallback_used=False,
                hybrid_success=False,
                safety_reason_code="hybrid_index_not_active",
                truth_dimensions=self._retrieval_truth_dimensions(
                    request=request,
                    execution_mode="offline_rule",
                    provider_role="none",
                    hybrid_success=False,
                    result=result,
                    safety_reason_code="hybrid_index_not_active",
                ),
            )

        existing_run = self.db.scalar(
            select(RetrievalRun).where(
                RetrievalRun.run_key
                == self._retrieval_run_key(request=request, index=index)
            )
        )
        if existing_run is not None:
            return self._replay_retrieval_run(
                request=request,
                index=index,
                existing=existing_run,
            )

        materializations, materialization_by_identity = (
            self._hybrid_materializations(index=index, chunks=chunks)
        )
        selected_provider = embedding_provider or self.embedding_provider
        provider_failure: str | None = None
        physical_call_count = 0
        if selected_provider is None:
            provider_failure = "embedding_provider_unavailable"
        else:
            try:
                if dict(selected_provider.signature) != index.embedding_signature:
                    provider_failure = "embedding_signature_mismatch"
            except Exception:
                provider_failure = "embedding_signature_unavailable"
        query_vector: Sequence[float] | None = None
        if provider_failure is None:
            try:
                physical_call_count = 1
                query_vector = selected_provider.embed_query(request.query)
            except EmbeddingError as exc:
                provider_failure = exc.code
            except Exception:
                provider_failure = "embedding_query_failed"

        fallback_allowed = (
            self.data_scope in {"demo", "test"}
            and self.allow_keyword_fallback
            and request.allow_keyword_fallback
        )
        if provider_failure is not None:
            if fallback_allowed:
                hits = bm25_rank(
                    chunks=chunks,
                    materializations=materializations,
                    query=request.query,
                    tags=request.required_points,
                    top_k=request.top_k,
                    config=index.retrieval_config,
                )
                result, canonical_hits = self._result_from_retrieval_hits(
                    request=request,
                    index=index,
                    hits=hits,
                )
                latency = elapsed_ms(started)
                safety_reason_code = self._result_safety_reason_code(
                    result,
                    default="keyword_fallback_used",
                )
                run_id = self._persist_retrieval_run(
                    request=request,
                    index=index,
                    hits=canonical_hits,
                    materialization_by_identity=materialization_by_identity,
                    status="completed",
                    candidate_count=len(chunks),
                    latency_ms=latency,
                    fallback_used=True,
                    fallback_reason_code=provider_failure,
                    safety_reason_code=safety_reason_code,
                    physical_call_count=physical_call_count,
                    execution_mode="fallback",
                    provider_role="none",
                    hybrid_success=False,
                    result=result,
                )
                return TracedKnowledgeSearchResult(
                    result=result,
                    strategy="bm25-keyword-fallback",
                    index_version_id=index.id,
                    query_sha256=query_sha256(request.query),
                    latency_ms=latency,
                    fallback_used=True,
                    hybrid_success=False,
                    safety_reason_code=safety_reason_code,
                    hits=canonical_hits,
                    truth_dimensions=self._retrieval_truth_dimensions(
                        request=request,
                        execution_mode="fallback",
                        provider_role="none",
                        hybrid_success=False,
                        result=result,
                        safety_reason_code=safety_reason_code,
                    ),
                    retrieval_run_id=run_id,
                )
            result = self._insufficient_result(
                query=request.query,
                tags=tags,
                reasons=(provider_failure,),
                index=index,
            )
            latency = elapsed_ms(started)
            run_id = self._persist_retrieval_run(
                request=request,
                index=index,
                hits=(),
                materialization_by_identity=materialization_by_identity,
                status="failed",
                candidate_count=len(chunks),
                latency_ms=latency,
                fallback_used=False,
                fallback_reason_code=None,
                safety_reason_code=provider_failure,
                physical_call_count=physical_call_count,
                execution_mode="real_provider",
                provider_role="embedding",
                hybrid_success=False,
                result=result,
            )
            return TracedKnowledgeSearchResult(
                result=result,
                strategy=strategy,
                index_version_id=index.id,
                query_sha256=query_sha256(request.query),
                latency_ms=latency,
                fallback_used=False,
                hybrid_success=False,
                safety_reason_code=provider_failure,
                truth_dimensions=self._retrieval_truth_dimensions(
                    request=request,
                    execution_mode="real_provider",
                    provider_role="embedding",
                    hybrid_success=False,
                    result=result,
                    safety_reason_code=provider_failure,
                ),
                retrieval_run_id=run_id,
            )

        try:
            ranked = hybrid_rank_with_signals(
                chunks=chunks,
                materializations=materializations,
                query=request.query,
                tags=request.required_points,
                query_vector=query_vector or (),
                top_k=request.top_k,
                config=index.retrieval_config,
            )
            hits = ranked.hits
            result, canonical_hits = self._result_from_retrieval_hits(
                request=request,
                index=index,
                hits=hits,
                decision_signals=ranked.decision_signals,
            )
        except EmbeddingError as exc:
            result = self._insufficient_result(
                query=request.query,
                tags=tags,
                reasons=(exc.code,),
                index=index,
            )
            latency = elapsed_ms(started)
            run_id = self._persist_retrieval_run(
                request=request,
                index=index,
                hits=(),
                materialization_by_identity=materialization_by_identity,
                status="failed",
                candidate_count=len(chunks),
                latency_ms=latency,
                fallback_used=False,
                fallback_reason_code=None,
                safety_reason_code=exc.code,
                physical_call_count=physical_call_count,
                execution_mode="real_provider",
                provider_role="embedding",
                hybrid_success=False,
                result=result,
            )
            return TracedKnowledgeSearchResult(
                result=result,
                strategy=strategy,
                index_version_id=index.id,
                query_sha256=query_sha256(request.query),
                latency_ms=latency,
                fallback_used=False,
                hybrid_success=False,
                safety_reason_code=exc.code,
                truth_dimensions=self._retrieval_truth_dimensions(
                    request=request,
                    execution_mode="real_provider",
                    provider_role="embedding",
                    hybrid_success=False,
                    result=result,
                    safety_reason_code=exc.code,
                ),
                retrieval_run_id=run_id,
            )

        latency = elapsed_ms(started)
        safety_reason_code = self._result_safety_reason_code(
            result,
            default=(
                "retrieval_supported_by_trusted_lexical"
                if self._trusted_low_vector_used(
                    request=request,
                    decision_signals=ranked.decision_signals,
                )
                else "retrieval_supported"
            ),
        )
        run_id = self._persist_retrieval_run(
            request=request,
            index=index,
            hits=canonical_hits,
            materialization_by_identity=materialization_by_identity,
            status="completed",
            candidate_count=len(chunks),
            latency_ms=latency,
            fallback_used=False,
            fallback_reason_code=None,
            safety_reason_code=safety_reason_code,
            physical_call_count=physical_call_count,
            execution_mode="real_provider",
            provider_role="embedding",
            hybrid_success=True,
            result=result,
            decision_signals=ranked.decision_signals,
        )
        return TracedKnowledgeSearchResult(
            result=result,
            strategy=strategy,
            index_version_id=index.id,
            query_sha256=query_sha256(request.query),
            latency_ms=latency,
            fallback_used=False,
            hybrid_success=True,
            safety_reason_code=safety_reason_code,
            hits=canonical_hits,
            truth_dimensions=self._retrieval_truth_dimensions(
                request=request,
                execution_mode="real_provider",
                provider_role="embedding",
                hybrid_success=True,
                result=result,
                safety_reason_code=safety_reason_code,
                decision_signals=ranked.decision_signals,
            ),
            retrieval_run_id=run_id,
        )

    def _hybrid_materializations(
        self,
        *,
        index: IndexVersion,
        chunks: Sequence[KnowledgeChunk],
    ) -> tuple[
        tuple[Any, ...],
        dict[tuple[str, str], IndexChunkMaterialization],
    ]:
        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            HybridMaterialization,
            deserialize_embedding_vector,
        )

        rows = list(
            self.db.scalars(
                select(IndexChunkMaterialization)
                .where(IndexChunkMaterialization.index_version_id == index.id)
                .order_by(IndexChunkMaterialization.canonical_chunk_id)
            )
        )
        by_identity: dict[
            tuple[str, str], IndexChunkMaterialization
        ] = {}
        materializations: list[HybridMaterialization] = []
        for row in rows:
            canonical = self.db.get(CanonicalChunk, row.canonical_chunk_id)
            if canonical is None:
                raise EmbeddingError("index_materialization_binding_missing")
            identity = (canonical.chunk_id, canonical.chunk_version)
            if identity in by_identity:
                raise EmbeddingError(
                    "index_materialization_binding_duplicate"
                )
            by_identity[identity] = row
            materializations.append(
                HybridMaterialization(
                    chunk_id=canonical.chunk_id,
                    chunk_version=canonical.chunk_version,
                    document_length=row.document_length,
                    term_frequencies=dict(row.term_frequencies),
                    embedding_vector=deserialize_embedding_vector(
                        bytes(row.embedding_vector),
                        dimensions=row.embedding_dimensions,
                    ),
                    embedding_sha256=row.embedding_sha256,
                )
            )
        expected = {(chunk.chunk_id, chunk.chunk_version) for chunk in chunks}
        if set(by_identity) != expected:
            raise EmbeddingError("index_materialization_count_mismatch")
        return tuple(materializations), by_identity

    def _result_from_retrieval_hits(
        self,
        *,
        request: Any,
        index: IndexVersion,
        hits: Sequence[Any],
        decision_signals: Any | None = None,
    ) -> tuple[KnowledgeSearchResult, tuple[Any, ...]]:
        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            RetrievalHitV1,
        )
        from app.services.knowledge_term_policy import classify_required_points

        canonical_hits: list[RetrievalHitV1] = []
        for hit in hits:
            canonical = self.resolve_selector(hit.chunk.selector())
            if (
                canonical is None
                or canonical.chunk_id != hit.chunk.chunk_id
                or canonical.chunk_version != hit.chunk.chunk_version
            ):
                raise EmbeddingError("canonical_chunk_revalidation_failed")
            canonical_hits.append(
                RetrievalHitV1(
                    chunk=KnowledgeChunk(
                        **{
                            **canonical.__dict__,
                            "score": hit.chunk.score,
                        }
                    ),
                    final_rank=hit.final_rank,
                    final_score=hit.final_score,
                    keyword_rank=hit.keyword_rank,
                    keyword_score=hit.keyword_score,
                    vector_rank=hit.vector_rank,
                    vector_score=hit.vector_score,
                    rrf_rank=hit.rrf_rank,
                    rrf_score=hit.rrf_score,
                )
            )
        retrieved = [hit.chunk for hit in canonical_hits]
        normalized_tags = list(request.required_points)
        query_terms = _dedupe([*_keywords(request.query), *normalized_tags])
        found_blob = " ".join(
            " ".join(
                (
                    chunk.heading,
                    chunk.document_title,
                    " ".join(chunk.knowledge_tags),
                    chunk.excerpt,
                )
            )
            for chunk in retrieved
        ).lower()
        classification = classify_required_points(normalized_tags, retrieved)
        missing_points = list(classification.missing_required_points)
        coverage = _coverage(query_terms, found_blob)
        vector_scores = [
            float(hit.vector_score)
            for hit in canonical_hits
            if hit.vector_score is not None
        ]
        support_mode = (
            "canonical-required-points"
            if normalized_tags
            else (
                "canonical-semantic-candidate"
                if vector_scores
                else "canonical-lexical-query"
            )
        )
        insufficiency_reasons: list[str] = []
        if not retrieved:
            insufficiency_reasons.append("no_retrieved_chunks")
        if any(
            chunk.verification_status != "verified"
            for chunk in retrieved
        ):
            insufficiency_reasons.append("canonical_chunk_unverified")
        all_required_points_missing = bool(normalized_tags) and len(
            missing_points
        ) == len(normalized_tags)
        from app.services.knowledge_term_policy import MIN_QUERY_COVERAGE

        # Explicit required points always require literal support from the
        # canonical chunks. With no explicit points, a verified canonical
        # semantic candidate may pass the lexical-coverage check, but the
        # vector score creates no supported point and is never evidence by
        # itself. Keyword fallback has no semantic route and therefore keeps
        # the legacy lexical fail-closed rule.
        if coverage < MIN_QUERY_COVERAGE and (
            (not normalized_tags and not vector_scores)
            or all_required_points_missing
        ):
            insufficiency_reasons.append("low_query_coverage")
        if all_required_points_missing:
            insufficiency_reasons.append("missing_required_tags")
        if missing_points:
            insufficiency_reasons.append("missing_required_points")
        trusted_low_vector_used = self._trusted_low_vector_used(
            request=request,
            decision_signals=decision_signals,
        )
        if vector_scores and decision_signals is None:
            insufficiency_reasons.append("retrieval_decision_signals_missing")
        elif (
            decision_signals is not None
            and bool(getattr(decision_signals, "vector_below_minimum", False))
            and not trusted_low_vector_used
        ):
            insufficiency_reasons.append("retrieval_low_confidence")
        semantic_only_ambiguous = (
            not normalized_tags
            and bool(
                getattr(
                    decision_signals,
                    "semantic_only_ambiguous",
                    False,
                )
            )
        )
        if semantic_only_ambiguous:
            insufficiency_reasons = list(
                dict.fromkeys(
                    (
                        *insufficiency_reasons,
                        "retrieval_semantic_only_ambiguous",
                    )
                )
            )
        knowledge_base_version = (
            retrieved[0].knowledge_base_version
            if retrieved
            else _index_knowledge_base_version(self.db, index)
        )
        public_retrieved = [] if insufficiency_reasons else retrieved
        result = KnowledgeSearchResult(
            query=request.query,
            tags=normalized_tags,
            retrieved_chunks=public_retrieved,
            missing_points=missing_points,
            knowledge_insufficient=bool(insufficiency_reasons),
            insufficiency_reasons=insufficiency_reasons,
            coverage=coverage,
            root_path=f"db://knowledge-index/{index.id}",
            knowledge_base_id=self.knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            manifest_status="verified",
            manifest_reasons=[],
            supported_required_points=list(
                classification.supported_required_points
            ),
            missing_required_points=missing_points,
            supporting_chunk_ids_by_required_point={
                point: list(chunk_ids)
                for point, chunk_ids in (
                    classification.supporting_chunk_ids_by_required_point.items()
                )
            },
            retrieval_support_mode=support_mode,
        )
        return result, tuple(canonical_hits)

    def _retrieval_run_key(
        self,
        *,
        request: Any,
        index: IndexVersion,
    ) -> str:
        from app.services.knowledge_term_policy import (
            STRICT_SUPPORT_POLICY_VERSION,
        )

        return "retrieval-" + canonical_sha256(
            {
                "contract_version": "knowledge.retrieval.v1",
                "strict_support_policy_version": (
                    STRICT_SUPPORT_POLICY_VERSION
                ),
                "purpose": request.purpose,
                "subject_type": request.subject_type,
                "subject_id_sha256": (
                    hashlib.sha256(
                        request.subject_id.encode("utf-8")
                    ).hexdigest()
                    if request.subject_id is not None
                    else None
                ),
                "query_sha256": hashlib.sha256(
                    request.query.encode("utf-8")
                ).hexdigest(),
                "required_points_sha256": canonical_sha256(
                    list(request.required_points)
                ),
                "effective_keyword_fallback_allowed": (
                    self.data_scope in {"demo", "test"}
                    and self.allow_keyword_fallback
                    and bool(request.allow_keyword_fallback)
                ),
                "top_k": request.top_k,
                "index_version_id": index.id,
                "index_signature_sha256": index.signature_sha256,
                "retrieval_config_sha256": canonical_sha256(
                    index.retrieval_config
                ),
            }
        )

    def _replay_retrieval_run(
        self,
        *,
        request: Any,
        index: IndexVersion,
        existing: RetrievalRun,
    ) -> Any:
        from app.services.knowledge_retrieval_service import (
            RetrievalHitV1,
            TracedKnowledgeSearchResult,
        )

        stored_hits = list(
            self.db.scalars(
                select(RetrievalRunHit)
                .where(RetrievalRunHit.retrieval_run_id == existing.id)
                .order_by(RetrievalRunHit.final_rank)
            )
        )
        hits: list[RetrievalHitV1] = []
        for stored in stored_hits:
            canonical = self.db.get(
                CanonicalChunk,
                stored.canonical_chunk_id,
            )
            if canonical is None:
                raise ValueError("retrieval_run_replay_chunk_missing")
            chunk = self._to_knowledge_chunk(canonical)
            hits.append(
                RetrievalHitV1(
                    chunk=KnowledgeChunk(
                        **{
                            **chunk.__dict__,
                            "score": stored.final_score,
                        }
                    ),
                    final_rank=stored.final_rank,
                    final_score=stored.final_score,
                    keyword_rank=stored.keyword_rank,
                    keyword_score=stored.keyword_score,
                    vector_rank=stored.vector_rank,
                    vector_score=stored.vector_score,
                    rrf_rank=stored.rrf_rank,
                    rrf_score=stored.rrf_score,
                )
            )
        truth_dimensions = dict(existing.truth_dimensions or {})
        identity_valid = (
            existing.run_key
            == self._retrieval_run_key(request=request, index=index)
            and existing.query_sha256
            == hashlib.sha256(request.query.encode("utf-8")).hexdigest()
            and existing.purpose == request.purpose
            and existing.knowledge_base_id == index.knowledge_base_id
            and existing.data_scope == index.data_scope
            and existing.index_version_id == index.id
            and existing.retrieval_config == index.retrieval_config
            and existing.top_k == request.top_k
        )
        decision_signals = None
        signal_payload = truth_dimensions.get("retrieval_decision_signals")
        expects_signals = (
            existing.status == "completed"
            and not existing.fallback_used
            and existing.provider_role == "embedding"
        )
        signals_valid = True
        try:
            if expects_signals:
                decision_signals = self._restore_retrieval_decision_signals(
                    payload=signal_payload,
                    request=request,
                    index=index,
                    existing=existing,
                    hits=hits,
                )
            elif signal_payload is not None:
                raise ValueError("unexpected_retrieval_decision_signals")
        except (KeyError, TypeError, ValueError):
            signals_valid = False

        if identity_valid and signals_valid and existing.status == "completed":
            result, canonical_hits = self._result_from_retrieval_hits(
                request=request,
                index=index,
                hits=hits,
                decision_signals=decision_signals,
            )
            replay_safety_reason_code = self._result_safety_reason_code(
                result,
                default=(
                    "keyword_fallback_used"
                    if existing.fallback_used
                    else (
                        "retrieval_supported_by_trusted_lexical"
                        if self._trusted_low_vector_used(
                            request=request,
                            decision_signals=decision_signals,
                        )
                        else "retrieval_supported"
                    )
                ),
            )
        elif identity_valid and signals_valid and existing.status == "failed":
            result = self._insufficient_result(
                query=request.query,
                tags=list(request.required_points),
                reasons=(existing.safety_reason_code,),
                index=index,
            )
            canonical_hits = tuple(hits)
            replay_safety_reason_code = existing.safety_reason_code
        else:
            result = self._insufficient_result(
                query=request.query,
                tags=list(request.required_points),
                reasons=("retrieval_support_policy_drift",),
                index=index,
            )
            canonical_hits = tuple(hits)
            replay_safety_reason_code = "retrieval_support_policy_drift"

        hybrid_success = bool(
            truth_dimensions.get("hybrid_success", False)
        )
        recomputed_truth_dimensions = self._retrieval_truth_dimensions(
            request=request,
            execution_mode=existing.execution_mode,
            provider_role=existing.provider_role,
            hybrid_success=hybrid_success,
            result=result,
            safety_reason_code=replay_safety_reason_code,
            decision_signals=decision_signals,
        )
        if (
            replay_safety_reason_code != "retrieval_support_policy_drift"
            and (
                existing.safety_reason_code != replay_safety_reason_code
                or truth_dimensions != recomputed_truth_dimensions
            )
        ):
            result = self._insufficient_result(
                query=request.query,
                tags=list(request.required_points),
                reasons=("retrieval_support_policy_drift",),
                index=index,
            )
            replay_safety_reason_code = "retrieval_support_policy_drift"
            truth_dimensions = {
                **truth_dimensions,
                "replay_fail_closed_reason_code": (
                    "retrieval_support_policy_drift"
                ),
            }
        if replay_safety_reason_code == "retrieval_support_policy_drift":
            truth_dimensions = {
                **truth_dimensions,
                "replay_fail_closed_reason_code": (
                    "retrieval_support_policy_drift"
                ),
            }
        return TracedKnowledgeSearchResult(
            result=result,
            strategy=(
                "bm25-keyword-fallback"
                if existing.fallback_used
                else str(index.retrieval_config.get("strategy") or "")
            ),
            index_version_id=index.id,
            query_sha256=existing.query_sha256,
            latency_ms=float(existing.latency_ms),
            fallback_used=existing.fallback_used,
            hybrid_success=hybrid_success,
            safety_reason_code=replay_safety_reason_code,
            runtime_network_dispatch_count=int(
                truth_dimensions.get(
                    "runtime_network_dispatch_count",
                    0,
                )
            ),
            external_call_count=existing.external_call_count,
            external_cost_usd=float(existing.external_cost_usd),
            hits=canonical_hits,
            truth_dimensions=truth_dimensions,
            retrieval_run_id=existing.id,
        )

    def _persist_retrieval_run(
        self,
        *,
        request: Any,
        index: IndexVersion | None,
        hits: Sequence[Any],
        materialization_by_identity: Mapping[
            tuple[str, str], IndexChunkMaterialization
        ],
        status: str,
        candidate_count: int,
        latency_ms: float,
        fallback_used: bool,
        fallback_reason_code: str | None,
        safety_reason_code: str,
        physical_call_count: int,
        execution_mode: str,
        provider_role: str,
        hybrid_success: bool,
        result: KnowledgeSearchResult,
        decision_signals: Any | None = None,
    ) -> int | None:
        if index is None:
            return None
        truth_dimensions = self._retrieval_truth_dimensions(
            request=request,
            execution_mode=execution_mode,
            provider_role=provider_role,
            hybrid_success=hybrid_success,
            result=result,
            safety_reason_code=safety_reason_code,
            decision_signals=decision_signals,
        )
        query_hash = hashlib.sha256(request.query.encode("utf-8")).hexdigest()
        run_key = self._retrieval_run_key(request=request, index=index)
        existing = self.db.scalar(
            select(RetrievalRun).where(RetrievalRun.run_key == run_key)
        )
        if existing is not None:
            self._verify_retrieval_run_replay(
                existing=existing,
                request=request,
                index=index,
                hits=hits,
                materialization_by_identity=materialization_by_identity,
                status=status,
                candidate_count=candidate_count,
                fallback_used=fallback_used,
                fallback_reason_code=fallback_reason_code,
                safety_reason_code=safety_reason_code,
                physical_call_count=physical_call_count,
                execution_mode=execution_mode,
                provider_role=provider_role,
                truth_dimensions=truth_dimensions,
                query_hash=query_hash,
            )
            return existing.id
        run = RetrievalRun(
            run_key=run_key,
            query_sha256=query_hash,
            purpose=request.purpose,
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            index_version_id=index.id,
            retrieval_config=dict(index.retrieval_config),
            truth_dimensions=truth_dimensions,
            top_k=request.top_k,
            status=status,
            candidate_count=max(0, int(candidate_count)),
            latency_ms=max(0, int(round(latency_ms))),
            fallback_used=fallback_used,
            fallback_reason_code=fallback_reason_code,
            safety_reason_code=safety_reason_code,
            physical_call_count=max(0, int(physical_call_count)),
            external_call_count=0,
            external_cost_usd=Decimal("0"),
            execution_mode=execution_mode,
            provider_role=provider_role,
        )
        self.db.add(run)
        self.db.flush()
        for hit in hits:
            identity = (hit.chunk.chunk_id, hit.chunk.chunk_version)
            materialization = materialization_by_identity.get(identity)
            if materialization is None:
                raise ValueError("retrieval hit materialization missing")
            self.db.add(
                RetrievalRunHit(
                    retrieval_run_id=run.id,
                    materialization_id=materialization.id,
                    index_version_id=index.id,
                    canonical_chunk_id=materialization.canonical_chunk_id,
                    knowledge_base_id=index.knowledge_base_id,
                    data_scope=index.data_scope,
                    final_rank=hit.final_rank,
                    final_score=hit.final_score,
                    keyword_rank=hit.keyword_rank,
                    keyword_score=hit.keyword_score,
                    vector_rank=hit.vector_rank,
                    vector_score=hit.vector_score,
                    rrf_rank=hit.rrf_rank,
                    rrf_score=hit.rrf_score,
                )
            )
        self.db.flush()
        return run.id

    def _verify_retrieval_run_replay(
        self,
        *,
        existing: RetrievalRun,
        request: Any,
        index: IndexVersion,
        hits: Sequence[Any],
        materialization_by_identity: Mapping[
            tuple[str, str], IndexChunkMaterialization
        ],
        status: str,
        candidate_count: int,
        fallback_used: bool,
        fallback_reason_code: str | None,
        safety_reason_code: str,
        physical_call_count: int,
        execution_mode: str,
        provider_role: str,
        truth_dimensions: Mapping[str, Any],
        query_hash: str,
    ) -> None:
        expected = (
            existing.query_sha256 == query_hash
            and existing.purpose == request.purpose
            and existing.knowledge_base_id == index.knowledge_base_id
            and existing.data_scope == index.data_scope
            and existing.index_version_id == index.id
            and existing.retrieval_config == index.retrieval_config
            and existing.truth_dimensions == dict(truth_dimensions)
            and existing.top_k == request.top_k
            and existing.status == status
            and existing.candidate_count == int(candidate_count)
            and existing.fallback_used is fallback_used
            and existing.fallback_reason_code == fallback_reason_code
            and existing.safety_reason_code == safety_reason_code
            and existing.physical_call_count == int(physical_call_count)
            and existing.external_call_count == 0
            and Decimal(existing.external_cost_usd) == Decimal("0")
            and existing.execution_mode == execution_mode
            and existing.provider_role == provider_role
        )
        stored_hits = list(
            self.db.scalars(
                select(RetrievalRunHit)
                .where(RetrievalRunHit.retrieval_run_id == existing.id)
                .order_by(RetrievalRunHit.final_rank)
            )
        )
        if expected and len(stored_hits) == len(hits):
            for stored, hit in zip(stored_hits, hits, strict=True):
                materialization = materialization_by_identity.get(
                    (hit.chunk.chunk_id, hit.chunk.chunk_version)
                )
                if materialization is None or (
                    stored.materialization_id != materialization.id
                    or stored.index_version_id != index.id
                    or stored.canonical_chunk_id
                    != materialization.canonical_chunk_id
                    or stored.final_rank != hit.final_rank
                    or stored.final_score != hit.final_score
                    or stored.keyword_rank != hit.keyword_rank
                    or stored.keyword_score != hit.keyword_score
                    or stored.vector_rank != hit.vector_rank
                    or stored.vector_score != hit.vector_score
                    or stored.rrf_rank != hit.rrf_rank
                    or stored.rrf_score != hit.rrf_score
                ):
                    expected = False
                    break
        else:
            expected = False
        if not expected:
            raise ValueError("retrieval_run_idempotency_conflict")

    def _retrieval_truth_dimensions(
        self,
        *,
        request: Any,
        execution_mode: str,
        provider_role: str,
        hybrid_success: bool,
        result: KnowledgeSearchResult,
        safety_reason_code: str,
        decision_signals: Any | None = None,
    ) -> dict[str, Any]:
        from app.services.knowledge_term_policy import (
            STRICT_SUPPORT_POLICY_VERSION,
        )

        decision_signals_payload = self._retrieval_decision_signals_payload(
            decision_signals
        )
        trusted_low_vector_used = self._trusted_low_vector_used(
            request=request,
            decision_signals=decision_signals,
        )
        support_decision = {
            "result": self._support_decision_payload(result),
            "retrieval_decision_signals_sha256": (
                canonical_sha256(decision_signals_payload)
                if decision_signals_payload is not None
                else None
            ),
            "required_points_present": bool(request.required_points),
            "trusted_low_vector_used": trusted_low_vector_used,
            "safety_reason_code": safety_reason_code,
        }
        output: dict[str, Any] = {
            "data_scope": self.data_scope,
            "execution_mode": execution_mode,
            "provider_role": provider_role,
            "embedding_mode": (
                "local" if provider_role == "embedding" else "none"
            ),
            "reranker_mode": "disabled",
            "query_rewrite_mode": "disabled",
            "graphrag_mode": "disabled",
            "hybrid_success": hybrid_success,
            "strict_support_policy_version": (
                STRICT_SUPPORT_POLICY_VERSION
            ),
            "support_mode": result.retrieval_support_mode,
            "knowledge_insufficient": result.knowledge_insufficient,
            "insufficiency_reason_codes": list(
                result.insufficiency_reasons
            ),
            "safety_reason_code": safety_reason_code,
            "retrieval_decision_signals": decision_signals_payload,
            "support_decision_sha256": canonical_sha256(
                support_decision
            ),
            "runtime_network_dispatch_count": 0,
            "external_call_count": 0,
            "external_cost_usd": 0,
        }
        if request.subject_type is not None:
            output["subject_type"] = request.subject_type
            output["subject_id_sha256"] = hashlib.sha256(
                request.subject_id.encode("utf-8")
            ).hexdigest()
        return output

    @staticmethod
    def _trusted_low_vector_used(
        *,
        request: Any,
        decision_signals: Any | None,
    ) -> bool:
        return bool(
            not request.required_points
            and decision_signals is not None
            and getattr(decision_signals, "vector_below_minimum", False)
            and getattr(decision_signals, "trusted_lexical_support", False)
        )

    @staticmethod
    def _retrieval_decision_signals_payload(
        decision_signals: Any | None,
    ) -> dict[str, Any] | None:
        if decision_signals is None:
            return None
        # v2 remains a replay-only contract.  New hybrid rankings expose v3;
        # the type distinction prevents a historic run from being serialized
        # with new refusal semantics during its own replay verification.
        from app.services.knowledge_retrieval_service import (
            RetrievalDecisionSignalsV3,
        )

        if not isinstance(decision_signals, RetrievalDecisionSignalsV3):
            return DatabaseKnowledgeAuthority._retrieval_decision_signals_v2_payload(
                decision_signals
            )
        if (
            getattr(decision_signals, "contract_version", None)
            != "knowledge.retrieval-decision-signals.v3"
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        output = {
            "contract_version": "knowledge.retrieval-decision-signals.v3",
            "positive_keyword_candidate_count": getattr(
                decision_signals,
                "positive_keyword_candidate_count",
            ),
            "vector_candidate_count": getattr(
                decision_signals,
                "vector_candidate_count",
            ),
            "max_vector_cosine": getattr(
                decision_signals,
                "max_vector_cosine",
            ),
            "second_vector_cosine": getattr(
                decision_signals,
                "second_vector_cosine",
            ),
            "top1_top2_vector_margin": getattr(
                decision_signals,
                "top1_top2_vector_margin",
            ),
            "vector_below_minimum": getattr(
                decision_signals,
                "vector_below_minimum",
            ),
            "trusted_lexical_support": getattr(
                decision_signals,
                "trusted_lexical_support",
            ),
            "trusted_lexical_route": getattr(
                decision_signals,
                "trusted_lexical_route",
            ),
            "top_candidate_keyword_rank": getattr(
                decision_signals,
                "top_candidate_keyword_rank",
            ),
            "top_candidate_vector_rank": getattr(
                decision_signals,
                "top_candidate_vector_rank",
            ),
            "top_candidate_keyword_score": getattr(
                decision_signals,
                "top_candidate_keyword_score",
            ),
            "top_candidate_vector_score": getattr(
                decision_signals,
                "top_candidate_vector_score",
            ),
            "top_candidate_ascii_leaf_heading_anchor": getattr(
                decision_signals,
                "top_candidate_ascii_leaf_heading_anchor",
            ),
            "semantic_only_ambiguous": getattr(
                decision_signals,
                "semantic_only_ambiguous",
            ),
            "meaningful_lexical_evidence": getattr(
                decision_signals,
                "meaningful_lexical_evidence",
            ),
            "lexical_evidence_strength": getattr(
                decision_signals,
                "lexical_evidence_strength",
            ),
            "weak_bigram_candidate_count": getattr(
                decision_signals,
                "weak_bigram_candidate_count",
            ),
            "strong_lexical_candidate_count": getattr(
                decision_signals,
                "strong_lexical_candidate_count",
            ),
            "query_strong_lexical_coverage": getattr(
                decision_signals,
                "query_strong_lexical_coverage",
            ),
            "top_keyword_margin": getattr(
                decision_signals,
                "top_keyword_margin",
            ),
            "keyword_vector_top1_agree": getattr(
                decision_signals,
                "keyword_vector_top1_agree",
            ),
            "top_candidate_complete_heading_match": getattr(
                decision_signals,
                "top_candidate_complete_heading_match",
            ),
            "top_candidate_complete_materialized_technical_match": getattr(
                decision_signals,
                "top_candidate_complete_materialized_technical_match",
            ),
            "top_candidate_rare_cjk_gram_match_count": getattr(
                decision_signals,
                "top_candidate_rare_cjk_gram_match_count",
            ),
            "complete_technical_materialized_candidate_count": getattr(
                decision_signals,
                "complete_technical_materialized_candidate_count",
            ),
            "unique_matching_weak_bigram_count": getattr(
                decision_signals,
                "unique_matching_weak_bigram_count",
            ),
            "generic_single_weak_lexical_ood": getattr(
                decision_signals,
                "generic_single_weak_lexical_ood",
            ),
            "lexical_top1_guard_applied": getattr(
                decision_signals,
                "lexical_top1_guard_applied",
            ),
            "lexical_top1_guard_policy_id": getattr(
                decision_signals,
                "lexical_top1_guard_policy_id",
            ),
            "query_aspect_count": getattr(
                decision_signals,
                "query_aspect_count",
            ),
            "selected_aspect_ids": list(
                getattr(decision_signals, "selected_aspect_ids")
            ),
            "aspect_coverage_selection_applied": getattr(
                decision_signals,
                "aspect_coverage_selection_applied",
            ),
            "final_selection_policy_id": getattr(
                decision_signals,
                "final_selection_policy_id",
            ),
            "semantic_dense_certified": getattr(
                decision_signals,
                "semantic_dense_certified",
            ),
        }
        DatabaseKnowledgeAuthority._validate_retrieval_decision_signals_v3_payload(
            output
        )
        return output

    @staticmethod
    def _retrieval_decision_signals_v2_payload(
        decision_signals: Any,
    ) -> dict[str, Any]:
        output = {
            "contract_version": "knowledge.retrieval-decision-signals.v2",
            "positive_keyword_candidate_count": getattr(
                decision_signals,
                "positive_keyword_candidate_count",
            ),
            "vector_candidate_count": getattr(
                decision_signals,
                "vector_candidate_count",
            ),
            "max_vector_cosine": getattr(
                decision_signals,
                "max_vector_cosine",
            ),
            "second_vector_cosine": getattr(
                decision_signals,
                "second_vector_cosine",
            ),
            "top1_top2_vector_margin": getattr(
                decision_signals,
                "top1_top2_vector_margin",
            ),
            "vector_below_minimum": getattr(
                decision_signals,
                "vector_below_minimum",
            ),
            "trusted_lexical_support": getattr(
                decision_signals,
                "trusted_lexical_support",
            ),
            "trusted_lexical_route": getattr(
                decision_signals,
                "trusted_lexical_route",
            ),
            "top_candidate_keyword_rank": getattr(
                decision_signals,
                "top_candidate_keyword_rank",
            ),
            "top_candidate_vector_rank": getattr(
                decision_signals,
                "top_candidate_vector_rank",
            ),
            "top_candidate_keyword_score": getattr(
                decision_signals,
                "top_candidate_keyword_score",
            ),
            "top_candidate_vector_score": getattr(
                decision_signals,
                "top_candidate_vector_score",
            ),
            "top_candidate_ascii_leaf_heading_anchor": getattr(
                decision_signals,
                "top_candidate_ascii_leaf_heading_anchor",
            ),
            "semantic_only_ambiguous": getattr(
                decision_signals,
                "semantic_only_ambiguous",
            ),
        }
        for key in (
            "positive_keyword_candidate_count",
            "vector_candidate_count",
        ):
            if type(output[key]) is not int or output[key] < 0:
                raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "vector_below_minimum",
            "trusted_lexical_support",
            "top_candidate_ascii_leaf_heading_anchor",
            "semantic_only_ambiguous",
        ):
            if type(output[key]) is not bool:
                raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "top_candidate_keyword_rank",
            "top_candidate_vector_rank",
        ):
            value = output[key]
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "max_vector_cosine",
            "second_vector_cosine",
            "top1_top2_vector_margin",
            "top_candidate_keyword_score",
            "top_candidate_vector_score",
        ):
            value = output[key]
            if value is not None and (
                type(value) is not float or not math.isfinite(value)
            ):
                raise ValueError("retrieval_decision_signals_invalid")
        route = output["trusted_lexical_route"]
        if route not in {
            None,
            "ascii_leaf_heading_anchor",
            "dual_route_near_floor",
        }:
            raise ValueError("retrieval_decision_signals_invalid")
        return output

    @staticmethod
    def _validate_retrieval_decision_signals_v3_payload(
        payload: Mapping[str, Any],
    ) -> None:
        """Validate the privacy-safe, immutable v3 audit payload.

        This checks both a fixed schema and value domains before the JSON is
        written into ``truth_dimensions``.  In particular, it never accepts a
        free-form query, selector, path, case id, required point, or evaluator
        label as an audit signal.
        """

        expected_keys = {
            "contract_version",
            "positive_keyword_candidate_count",
            "vector_candidate_count",
            "max_vector_cosine",
            "second_vector_cosine",
            "top1_top2_vector_margin",
            "vector_below_minimum",
            "trusted_lexical_support",
            "trusted_lexical_route",
            "top_candidate_keyword_rank",
            "top_candidate_vector_rank",
            "top_candidate_keyword_score",
            "top_candidate_vector_score",
            "top_candidate_ascii_leaf_heading_anchor",
            "semantic_only_ambiguous",
            "meaningful_lexical_evidence",
            "lexical_evidence_strength",
            "weak_bigram_candidate_count",
            "strong_lexical_candidate_count",
            "query_strong_lexical_coverage",
            "top_keyword_margin",
            "keyword_vector_top1_agree",
            "top_candidate_complete_heading_match",
            "top_candidate_complete_materialized_technical_match",
            "top_candidate_rare_cjk_gram_match_count",
            "complete_technical_materialized_candidate_count",
            "unique_matching_weak_bigram_count",
            "generic_single_weak_lexical_ood",
            "lexical_top1_guard_applied",
            "lexical_top1_guard_policy_id",
            "query_aspect_count",
            "selected_aspect_ids",
            "aspect_coverage_selection_applied",
            "final_selection_policy_id",
            "semantic_dense_certified",
        }
        if (
            set(payload) != expected_keys
            or payload.get("contract_version")
            != "knowledge.retrieval-decision-signals.v3"
        ):
            raise ValueError("retrieval_decision_signals_invalid")

        for key in (
            "positive_keyword_candidate_count",
            "vector_candidate_count",
            "weak_bigram_candidate_count",
            "strong_lexical_candidate_count",
            "top_candidate_rare_cjk_gram_match_count",
            "complete_technical_materialized_candidate_count",
            "unique_matching_weak_bigram_count",
            "query_aspect_count",
        ):
            value = payload[key]
            if type(value) is not int or value < 0:
                raise ValueError("retrieval_decision_signals_invalid")
        if (
            payload["positive_keyword_candidate_count"]
            > payload["vector_candidate_count"]
            or payload["weak_bigram_candidate_count"]
            > payload["vector_candidate_count"]
            or payload["strong_lexical_candidate_count"]
            > payload["vector_candidate_count"]
            or payload["complete_technical_materialized_candidate_count"]
            > payload["vector_candidate_count"]
            or payload["unique_matching_weak_bigram_count"] > 4096
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "vector_below_minimum",
            "trusted_lexical_support",
            "top_candidate_ascii_leaf_heading_anchor",
            "semantic_only_ambiguous",
            "meaningful_lexical_evidence",
            "keyword_vector_top1_agree",
            "top_candidate_complete_heading_match",
            "top_candidate_complete_materialized_technical_match",
            "generic_single_weak_lexical_ood",
            "lexical_top1_guard_applied",
            "aspect_coverage_selection_applied",
            "semantic_dense_certified",
        ):
            if type(payload[key]) is not bool:
                raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "top_candidate_keyword_rank",
            "top_candidate_vector_rank",
        ):
            value = payload[key]
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "max_vector_cosine",
            "second_vector_cosine",
            "top1_top2_vector_margin",
            "top_candidate_keyword_score",
            "top_candidate_vector_score",
            "query_strong_lexical_coverage",
            "top_keyword_margin",
        ):
            value = payload[key]
            if value is not None and (
                type(value) is not float or not math.isfinite(value)
            ):
                raise ValueError("retrieval_decision_signals_invalid")
        coverage = payload["query_strong_lexical_coverage"]
        if coverage < 0.0 or coverage > 1.0:
            raise ValueError("retrieval_decision_signals_invalid")
        if (
            payload["top_keyword_margin"] is not None
            and payload["top_keyword_margin"] < 0.0
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        route = payload["trusted_lexical_route"]
        if route not in {
            None,
            "ascii_leaf_heading_anchor",
            "materialized_technical_token",
            "dual_route_near_floor",
        }:
            raise ValueError("retrieval_decision_signals_invalid")
        for key in (
            "lexical_evidence_strength",
            "lexical_top1_guard_policy_id",
            "final_selection_policy_id",
        ):
            value = payload[key]
            if value is not None and (
                type(value) is not str
                or not value
                or len(value) > 160
                or any(character.isspace() for character in value)
            ):
                raise ValueError("retrieval_decision_signals_invalid")
        if type(payload["lexical_evidence_strength"]) is not str:
            raise ValueError("retrieval_decision_signals_invalid")
        selected_aspects = payload["selected_aspect_ids"]
        if (
            not isinstance(selected_aspects, list)
            or len(set(selected_aspects)) != len(selected_aspects)
            or any(
                type(value) is not str
                or not value
                or len(value) > 64
                or any(character.isspace() for character in value)
                for value in selected_aspects
            )
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if (
            payload["lexical_top1_guard_applied"]
            and payload["lexical_top1_guard_policy_id"] is None
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if (
            payload["aspect_coverage_selection_applied"]
            and payload["query_aspect_count"] < 2
        ):
            raise ValueError("retrieval_decision_signals_invalid")

    def _restore_retrieval_decision_signals(
        self,
        *,
        payload: Any,
        request: Any,
        index: IndexVersion,
        existing: RetrievalRun,
        hits: Sequence[Any],
    ) -> Any:
        if not isinstance(payload, Mapping):
            raise ValueError("retrieval_decision_signals_invalid")
        contract_version = payload.get("contract_version")
        if contract_version == "knowledge.retrieval-decision-signals.v2":
            return self._restore_retrieval_decision_signals_v2(
                payload=payload,
                request=request,
                index=index,
                existing=existing,
                hits=hits,
            )
        if contract_version == "knowledge.retrieval-decision-signals.v3":
            return self._restore_retrieval_decision_signals_v3(
                payload=payload,
                request=request,
                index=index,
                existing=existing,
                hits=hits,
            )
        raise ValueError("retrieval_decision_signals_invalid")

    def _restore_retrieval_decision_signals_v2(
        self,
        *,
        payload: Mapping[str, Any],
        request: Any,
        index: IndexVersion,
        existing: RetrievalRun,
        hits: Sequence[Any],
    ) -> Any:
        from app.services.knowledge_retrieval_service import (
            RetrievalDecisionSignalsV1,
            _ascii_leaf_heading_anchor_count,
            _ascii_whole_tokens,
            _trusted_lexical_route,
        )

        expected_keys = {
            "contract_version",
            "positive_keyword_candidate_count",
            "vector_candidate_count",
            "max_vector_cosine",
            "second_vector_cosine",
            "top1_top2_vector_margin",
            "vector_below_minimum",
            "trusted_lexical_support",
            "trusted_lexical_route",
            "top_candidate_keyword_rank",
            "top_candidate_vector_rank",
            "top_candidate_keyword_score",
            "top_candidate_vector_score",
            "top_candidate_ascii_leaf_heading_anchor",
            "semantic_only_ambiguous",
        }
        if (
            not isinstance(payload, Mapping)
            or set(payload) != expected_keys
            or payload.get("contract_version")
            != "knowledge.retrieval-decision-signals.v2"
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        signals = RetrievalDecisionSignalsV1(
            positive_keyword_candidate_count=payload[
                "positive_keyword_candidate_count"
            ],
            vector_candidate_count=payload["vector_candidate_count"],
            max_vector_cosine=payload["max_vector_cosine"],
            second_vector_cosine=payload["second_vector_cosine"],
            top1_top2_vector_margin=payload["top1_top2_vector_margin"],
            vector_below_minimum=payload["vector_below_minimum"],
            trusted_lexical_support=payload["trusted_lexical_support"],
            trusted_lexical_route=payload["trusted_lexical_route"],
            top_candidate_keyword_rank=payload[
                "top_candidate_keyword_rank"
            ],
            top_candidate_vector_rank=payload["top_candidate_vector_rank"],
            top_candidate_keyword_score=payload[
                "top_candidate_keyword_score"
            ],
            top_candidate_vector_score=payload[
                "top_candidate_vector_score"
            ],
            top_candidate_ascii_leaf_heading_anchor=payload[
                "top_candidate_ascii_leaf_heading_anchor"
            ],
            semantic_only_ambiguous=payload["semantic_only_ambiguous"],
        )
        if self._retrieval_decision_signals_v2_payload(signals) != dict(payload):
            raise ValueError("retrieval_decision_signals_invalid")

        candidate_count = int(existing.candidate_count)
        positive_count = signals.positive_keyword_candidate_count
        vector_count = signals.vector_candidate_count
        if (
            candidate_count < 0
            or vector_count != candidate_count
            or positive_count > vector_count
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if vector_count == 0:
            if (
                hits
                or any(
                    value is not None
                    for value in (
                        signals.max_vector_cosine,
                        signals.second_vector_cosine,
                        signals.top1_top2_vector_margin,
                        signals.top_candidate_keyword_rank,
                        signals.top_candidate_vector_rank,
                        signals.top_candidate_keyword_score,
                        signals.top_candidate_vector_score,
                        signals.trusted_lexical_route,
                    )
                )
                or signals.vector_below_minimum
                or signals.trusted_lexical_support
                or signals.top_candidate_ascii_leaf_heading_anchor
                or signals.semantic_only_ambiguous
            ):
                raise ValueError("retrieval_decision_signals_invalid")
            return signals

        if not hits or signals.max_vector_cosine is None:
            raise ValueError("retrieval_decision_signals_invalid")
        if [hit.final_rank for hit in hits] != list(range(1, len(hits) + 1)):
            raise ValueError("retrieval_decision_signals_invalid")
        if vector_count == 1:
            if (
                signals.second_vector_cosine is not None
                or signals.top1_top2_vector_margin is not None
            ):
                raise ValueError("retrieval_decision_signals_invalid")
        else:
            if (
                signals.second_vector_cosine is None
                or signals.top1_top2_vector_margin is None
                or signals.max_vector_cosine < signals.second_vector_cosine
                or not math.isclose(
                    signals.top1_top2_vector_margin,
                    signals.max_vector_cosine
                    - signals.second_vector_cosine,
                    rel_tol=0.0,
                    abs_tol=1e-15,
                )
            ):
                raise ValueError("retrieval_decision_signals_invalid")

        top_hit = hits[0]
        if (
            signals.top_candidate_keyword_rank != top_hit.keyword_rank
            or signals.top_candidate_vector_rank != top_hit.vector_rank
            or signals.top_candidate_vector_rank is None
            or signals.top_candidate_vector_rank > vector_count
            or (
                signals.top_candidate_keyword_rank is not None
                and signals.top_candidate_keyword_rank > positive_count
            )
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if signals.top_candidate_keyword_score is None:
            if top_hit.keyword_score is not None:
                raise ValueError("retrieval_decision_signals_invalid")
        elif top_hit.keyword_score is None or not math.isclose(
            round(signals.top_candidate_keyword_score, 8),
            float(top_hit.keyword_score),
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if (
            signals.top_candidate_vector_score is None
            or top_hit.vector_score is None
            or not math.isclose(
                signals.top_candidate_vector_score,
                float(top_hit.vector_score),
                rel_tol=0.0,
                abs_tol=1e-15,
            )
            or signals.top_candidate_vector_score
            > signals.max_vector_cosine + 1e-15
        ):
            raise ValueError("retrieval_decision_signals_invalid")

        confidence = index.retrieval_config["confidence"]
        ambiguity = confidence["semantic_only_ambiguity"]
        expected_below = signals.max_vector_cosine < float(
            confidence["minimum"]
        )
        expected_ambiguity = (
            not request.required_points
            and positive_count == 0
            and signals.max_vector_cosine >= float(confidence["minimum"])
            and signals.max_vector_cosine
            < float(ambiguity["near_floor_upper_exclusive"])
            and signals.top1_top2_vector_margin is not None
            and signals.top1_top2_vector_margin
            < float(ambiguity["minimum_margin"])
        )
        expected_anchor = bool(
            _ascii_leaf_heading_anchor_count(
                _ascii_whole_tokens(request.query),
                top_hit.chunk,
            )
        )
        expected_route = _trusted_lexical_route(
            vector_below_minimum=expected_below,
            has_required_points=bool(request.required_points),
            top_keyword_rank=signals.top_candidate_keyword_rank,
            top_keyword_score=signals.top_candidate_keyword_score,
            top_vector_rank=signals.top_candidate_vector_rank,
            top_vector_score=signals.top_candidate_vector_score,
            top_ascii_leaf_heading_anchor=expected_anchor,
            policy=confidence["trusted_lexical_support"],
        )
        if (
            signals.vector_below_minimum is not expected_below
            or signals.semantic_only_ambiguous is not expected_ambiguity
            or signals.top_candidate_ascii_leaf_heading_anchor
            is not expected_anchor
            or signals.trusted_lexical_route != expected_route
            or signals.trusted_lexical_support
            is not (expected_route is not None)
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        return signals

    def _restore_retrieval_decision_signals_v3(
        self,
        *,
        payload: Mapping[str, Any],
        request: Any,
        index: IndexVersion,
        existing: RetrievalRun,
        hits: Sequence[Any],
    ) -> Any:
        """Restore a v3 trace without applying its rules to v2 evidence."""

        del request
        self._validate_retrieval_decision_signals_v3_payload(payload)
        from app.services.knowledge_retrieval_service import (
            EmbeddingError,
            RetrievalDecisionSignalsV3,
            validate_retrieval_decision_signals_v3,
        )

        signals = RetrievalDecisionSignalsV3(
            contract_version=payload["contract_version"],
            positive_keyword_candidate_count=payload[
                "positive_keyword_candidate_count"
            ],
            vector_candidate_count=payload["vector_candidate_count"],
            max_vector_cosine=payload["max_vector_cosine"],
            second_vector_cosine=payload["second_vector_cosine"],
            top1_top2_vector_margin=payload["top1_top2_vector_margin"],
            vector_below_minimum=payload["vector_below_minimum"],
            trusted_lexical_support=payload["trusted_lexical_support"],
            trusted_lexical_route=payload["trusted_lexical_route"],
            top_candidate_keyword_rank=payload[
                "top_candidate_keyword_rank"
            ],
            top_candidate_vector_rank=payload["top_candidate_vector_rank"],
            top_candidate_keyword_score=payload[
                "top_candidate_keyword_score"
            ],
            top_candidate_vector_score=payload[
                "top_candidate_vector_score"
            ],
            top_candidate_ascii_leaf_heading_anchor=payload[
                "top_candidate_ascii_leaf_heading_anchor"
            ],
            semantic_only_ambiguous=payload["semantic_only_ambiguous"],
            meaningful_lexical_evidence=payload[
                "meaningful_lexical_evidence"
            ],
            lexical_evidence_strength=payload["lexical_evidence_strength"],
            weak_bigram_candidate_count=payload[
                "weak_bigram_candidate_count"
            ],
            strong_lexical_candidate_count=payload[
                "strong_lexical_candidate_count"
            ],
            query_strong_lexical_coverage=payload[
                "query_strong_lexical_coverage"
            ],
            top_keyword_margin=payload["top_keyword_margin"],
            keyword_vector_top1_agree=payload[
                "keyword_vector_top1_agree"
            ],
            top_candidate_complete_heading_match=payload[
                "top_candidate_complete_heading_match"
            ],
            top_candidate_complete_materialized_technical_match=payload[
                "top_candidate_complete_materialized_technical_match"
            ],
            top_candidate_rare_cjk_gram_match_count=payload[
                "top_candidate_rare_cjk_gram_match_count"
            ],
            complete_technical_materialized_candidate_count=payload[
                "complete_technical_materialized_candidate_count"
            ],
            unique_matching_weak_bigram_count=payload[
                "unique_matching_weak_bigram_count"
            ],
            generic_single_weak_lexical_ood=payload[
                "generic_single_weak_lexical_ood"
            ],
            lexical_top1_guard_applied=payload[
                "lexical_top1_guard_applied"
            ],
            lexical_top1_guard_policy_id=payload[
                "lexical_top1_guard_policy_id"
            ],
            query_aspect_count=payload["query_aspect_count"],
            selected_aspect_ids=tuple(payload["selected_aspect_ids"]),
            aspect_coverage_selection_applied=payload[
                "aspect_coverage_selection_applied"
            ],
            final_selection_policy_id=payload["final_selection_policy_id"],
            semantic_dense_certified=payload["semantic_dense_certified"],
        )
        if self._retrieval_decision_signals_payload(signals) != dict(payload):
            raise ValueError("retrieval_decision_signals_invalid")
        try:
            validate_retrieval_decision_signals_v3(
                signals,
                config=index.retrieval_config,
            )
        except EmbeddingError as exc:
            raise ValueError("retrieval_decision_signals_invalid") from exc
        self._validate_retrieval_decision_signals_v3_binding(
            signals=signals,
            candidate_count=int(existing.candidate_count),
            hits=hits,
        )
        return signals

    @staticmethod
    def _validate_retrieval_decision_signals_v3_binding(
        *,
        signals: Any,
        candidate_count: int,
        hits: Sequence[Any],
    ) -> None:
        """Bind persisted v3 summary values to immutable hit rows."""

        vector_count = signals.vector_candidate_count
        if candidate_count < 0 or vector_count != candidate_count:
            raise ValueError("retrieval_decision_signals_invalid")
        if signals.positive_keyword_candidate_count > vector_count:
            raise ValueError("retrieval_decision_signals_invalid")
        if vector_count == 0:
            if hits or any(
                value is not None
                for value in (
                    signals.max_vector_cosine,
                    signals.second_vector_cosine,
                    signals.top1_top2_vector_margin,
                    signals.top_candidate_keyword_rank,
                    signals.top_candidate_vector_rank,
                    signals.top_candidate_keyword_score,
                    signals.top_candidate_vector_score,
                )
            ):
                raise ValueError("retrieval_decision_signals_invalid")
            return
        if not hits or signals.max_vector_cosine is None:
            raise ValueError("retrieval_decision_signals_invalid")
        if [hit.final_rank for hit in hits] != list(range(1, len(hits) + 1)):
            raise ValueError("retrieval_decision_signals_invalid")
        if vector_count == 1:
            if (
                signals.second_vector_cosine is not None
                or signals.top1_top2_vector_margin is not None
            ):
                raise ValueError("retrieval_decision_signals_invalid")
        elif (
            signals.second_vector_cosine is None
            or signals.top1_top2_vector_margin is None
            or signals.max_vector_cosine < signals.second_vector_cosine
            or not math.isclose(
                signals.top1_top2_vector_margin,
                signals.max_vector_cosine - signals.second_vector_cosine,
                rel_tol=0.0,
                abs_tol=1e-15,
            )
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        top_hit = hits[0]
        if (
            signals.top_candidate_keyword_rank != top_hit.keyword_rank
            or signals.top_candidate_vector_rank != top_hit.vector_rank
            or signals.top_candidate_vector_rank is None
            or signals.top_candidate_vector_rank > vector_count
            or (
                signals.top_candidate_keyword_rank is not None
                and signals.top_candidate_keyword_rank
                > signals.positive_keyword_candidate_count
            )
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if signals.top_candidate_keyword_score is None:
            if top_hit.keyword_score is not None:
                raise ValueError("retrieval_decision_signals_invalid")
        elif top_hit.keyword_score is None or not math.isclose(
            round(signals.top_candidate_keyword_score, 8),
            float(top_hit.keyword_score),
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError("retrieval_decision_signals_invalid")
        if (
            signals.top_candidate_vector_score is None
            or top_hit.vector_score is None
            or not math.isclose(
                signals.top_candidate_vector_score,
                float(top_hit.vector_score),
                rel_tol=0.0,
                abs_tol=1e-15,
            )
            or signals.top_candidate_vector_score
            > signals.max_vector_cosine + 1e-15
        ):
            raise ValueError("retrieval_decision_signals_invalid")

    @staticmethod
    def _support_decision_payload(
        result: KnowledgeSearchResult,
    ) -> dict[str, Any]:
        supporting = {
            hashlib.sha256(point.encode("utf-8")).hexdigest(): list(
                chunk_ids
            )
            for point, chunk_ids in sorted(
                result.supporting_chunk_ids_by_required_point.items()
            )
        }
        return {
            "knowledge_insufficient": result.knowledge_insufficient,
            "insufficiency_reason_codes": list(
                result.insufficiency_reasons
            ),
            "coverage": round(float(result.coverage), 12),
            "support_mode": result.retrieval_support_mode,
            "public_chunk_ids": [
                chunk.chunk_id for chunk in result.retrieved_chunks
            ],
            "supported_required_points_sha256": canonical_sha256(
                list(result.supported_required_points)
            ),
            "missing_required_points_sha256": canonical_sha256(
                list(result.missing_required_points)
            ),
            "supporting_chunk_ids_sha256": canonical_sha256(supporting),
        }

    @staticmethod
    def _result_safety_reason_code(
        result: KnowledgeSearchResult,
        *,
        default: str,
    ) -> str:
        if result.knowledge_insufficient:
            return (
                str(result.insufficiency_reasons[0]).strip()
                if result.insufficiency_reasons
                else "knowledge_insufficient"
            )
        return default

    def _resolve_selector_row(
        self, selector: Mapping[str, Any]
    ) -> CanonicalChunk | None:
        chunk_id = str(selector.get("chunk_id") or "").strip()
        chunk_version = str(selector.get("chunk_version") or "").strip().lower()
        if not chunk_id or len(chunk_version) != 64:
            return None
        expected_base = str(
            selector.get("knowledge_base_id") or self.knowledge_base_id
        ).strip()
        if expected_base != self.knowledge_base_id:
            return None
        statement = (
            select(CanonicalChunk)
            .where(
                CanonicalChunk.knowledge_base_id == self.knowledge_base_id,
                CanonicalChunk.data_scope == self.data_scope,
                CanonicalChunk.chunk_id == chunk_id,
                CanonicalChunk.chunk_version == chunk_version,
            )
            .order_by(CanonicalChunk.id)
        )
        expected_base_version = str(
            selector.get("knowledge_base_version") or ""
        ).strip()
        if expected_base_version:
            statement = statement.where(
                CanonicalChunk.knowledge_base_version
                == expected_base_version
            )
        rows = list(self.db.scalars(statement))
        matches = [
            row
            for row in rows
            if _selector_matches_row(selector, row)
            and _document_version_integrity_matches(self.db, selector, row)
        ]
        return matches[0] if len(matches) == 1 else None

    def _to_knowledge_chunk(self, row: CanonicalChunk) -> KnowledgeChunk:
        metadata = (
            dict(row.metadata_payload)
            if isinstance(row.metadata_payload, Mapping)
            else {}
        )
        version = self.db.get(DocumentVersion, row.document_version_id)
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

    def _index_contains_document_version(
        self, index_version_id: int, document_version_id: int
    ) -> bool:
        return (
            self.db.scalar(
                select(IndexDocumentVersion.id)
                .where(
                    IndexDocumentVersion.index_version_id == index_version_id,
                    IndexDocumentVersion.document_version_id
                    == document_version_id,
                )
                .limit(1)
            )
            is not None
        )

    def _insufficient_result(
        self,
        *,
        query: str,
        tags: list[str],
        reasons: Sequence[str],
        index: IndexVersion | None,
    ) -> KnowledgeSearchResult:
        normalized_reasons = list(dict.fromkeys((*reasons, "knowledge_insufficient")))
        return KnowledgeSearchResult(
            query=query,
            tags=tags,
            retrieved_chunks=[],
            missing_points=list(tags),
            knowledge_insufficient=True,
            insufficiency_reasons=normalized_reasons,
            coverage=0.0,
            root_path="db://knowledge-index/unavailable",
            knowledge_base_id=self.knowledge_base_id,
            knowledge_base_version=(
                _index_knowledge_base_version(self.db, index)
                if index is not None
                else "unavailable"
            ),
            manifest_status="unverified",
            manifest_reasons=list(reasons),
            supported_required_points=[],
            missing_required_points=list(tags),
            supporting_chunk_ids_by_required_point={},
        )


def record_artifact_source_lineage(
    db: Session,
    *,
    knowledge_base_id: str,
    canonical_refs: Sequence[Mapping[str, Any] | Any],
    data_scope: str = "formal",
    **kwargs: Any,
) -> list[tuple[ArtifactSourceLineage, bool]]:
    return DatabaseKnowledgeAuthority(
        db,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
    ).record_lineage(canonical_refs=canonical_refs, **kwargs)


def _selector_matches_row(
    selector: Mapping[str, Any], row: CanonicalChunk
) -> bool:
    string_fields = (
        "chunk_id",
        "chunk_version",
        "identity_version",
        "source_path",
        "source_version",
        "parser_version",
        "content_sha256",
        "knowledge_base_id",
        "knowledge_base_version",
    )
    for field in string_fields:
        expected = str(selector.get(field) or "").strip()
        if not expected:
            continue
        actual = str(getattr(row, field))
        if field == "source_path":
            expected = normalize_source_path(expected)
        if field in {"chunk_version", "content_sha256"}:
            expected = expected.lower()
        if actual != expected:
            return False
    if "heading_path" in selector:
        if _normalize_heading_path(selector.get("heading_path")) != list(
            row.heading_path
        ):
            return False
    if "occurrence_index" in selector:
        occurrence, valid = parse_positive_occurrence_index(
            selector.get("occurrence_index")
        )
        if not valid or occurrence != row.occurrence_index:
            return False
    return True


def _document_version_integrity_matches(
    db: Session,
    selector: Mapping[str, Any],
    row: CanonicalChunk,
) -> bool:
    version = db.get(DocumentVersion, row.document_version_id)
    if (
        version is None
        or version.knowledge_base_id != row.knowledge_base_id
        or version.data_scope != row.data_scope
        or version.parse_status != "parsed"
        or version.source_version != row.source_version
        or version.parser_version != row.parser_version
        or version.source_size_bytes != len(version.source_snapshot)
    ):
        return False
    raw_sha256 = hashlib.sha256(version.source_snapshot).hexdigest()
    metadata = (
        version.parse_metadata
        if isinstance(version.parse_metadata, Mapping)
        else {}
    )
    expected_snapshot_sha256 = str(
        metadata.get("snapshot_sha256") or ""
    ).strip().lower()
    if expected_snapshot_sha256 and raw_sha256 != expected_snapshot_sha256:
        return False
    if version.parser_name in {"markdown", "html"}:
        try:
            source_text = version.source_snapshot.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
        actual_source_sha256 = compute_content_sha256(source_text)
    else:
        actual_source_sha256 = raw_sha256
    if actual_source_sha256 != version.source_sha256:
        return False
    selector_source_sha256 = str(
        selector.get("source_sha256") or ""
    ).strip().lower()
    if (
        selector_source_sha256
        and selector_source_sha256 != version.source_sha256
    ):
        return False
    return True


def _index_knowledge_base_version(
    db: Session, index: IndexVersion | None
) -> str:
    if index is None:
        return "unavailable"
    value = db.scalar(
        select(CanonicalChunk.knowledge_base_version)
        .join(
            IndexDocumentVersion,
            IndexDocumentVersion.document_version_id
            == CanonicalChunk.document_version_id,
        )
        .where(IndexDocumentVersion.index_version_id == index.id)
        .order_by(IndexDocumentVersion.document_order, CanonicalChunk.sequence_no)
        .limit(1)
    )
    return str(value or index.version_key)
