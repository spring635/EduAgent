from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.knowledge import IndexVersion, KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION
from app.services.knowledge_authority import (
    DatabaseKnowledgeAuthority,
    KnowledgeAuthority,
)
from app.services.knowledge_lifecycle_service import (
    DEFAULT_INDEX_KEY,
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)
from app.services.markdown_knowledge_service import knowledge_base_path
from app.services.markdown_knowledge_service import KnowledgeSearchResult
from app.services.knowledge_retrieval_service import (
    EmbeddingError,
    EmbeddingProvider,
    HYBRID_RETRIEVAL_CONFIG,
    LocalBgeEmbeddingProvider,
    RetrievalRequestV1,
)


DEFAULT_KNOWLEDGE_BASE_ID = "eduagent-rag-demo"
DEFAULT_DATA_SCOPE = "formal"


class _UnavailableEmbeddingProvider:
    """Fail-closed provider preserving only an active index's safe signature."""

    def __init__(
        self,
        *,
        signature: Mapping[str, Any],
        reason_code: str,
    ) -> None:
        self._signature = dict(signature)
        self._reason_code = str(reason_code)

    @property
    def signature(self) -> Mapping[str, Any]:
        return self._signature

    def embed_documents(self, texts: Any) -> list[list[float]]:
        del texts
        raise EmbeddingError(self._reason_code)

    def embed_query(self, text: str) -> list[float]:
        del text
        raise EmbeddingError(self._reason_code)


def database_knowledge_authority(
    db: Session,
    *,
    knowledge_base_id: str | None = None,
    data_scope: str | None = None,
    index_key: str | None = None,
    bootstrap_if_missing: bool = True,
    detect_source_drift: bool = True,
    runtime_signature: Mapping[str, Any] | None = None,
    settings: Settings | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> DatabaseKnowledgeAuthority:
    """Return the production database authority without a filesystem fallback.

    The repository-owned legacy manifest is imported only when the database has
    no active pointer. Once activated, current reads remain database-only and a
    source or runtime drift marks the active index ``needs_reindex``.
    """

    settings = settings or get_settings()
    knowledge_base_id = (
        settings.knowledge_base_id if knowledge_base_id is None else knowledge_base_id
    )
    data_scope = settings.knowledge_data_scope if data_scope is None else data_scope
    index_key = settings.knowledge_index_key if index_key is None else index_key
    service = KnowledgeLifecycleService(db)
    embedding_runtime_failure: str | None = None
    try:
        (
            configured_provider,
            configured_retrieval,
            configured_runtime_signature,
        ) = _configured_retrieval_runtime(
            settings,
            embedding_provider=embedding_provider,
        )
    except EmbeddingError as exc:
        embedding_runtime_failure = exc.code
        configured_retrieval = dict(HYBRID_RETRIEVAL_CONFIG)
        stored_status = service.get_status(
            knowledge_base_id=knowledge_base_id,
            index_key=index_key,
            data_scope=data_scope,
            runtime_signature=None,
            mark_drift=False,
        )
        stored_index = (
            db.get(IndexVersion, stored_status.active_index_version_id)
            if stored_status.active_index_version_id is not None
            else None
        )
        if stored_index is not None:
            configured_provider = _UnavailableEmbeddingProvider(
                signature=stored_index.embedding_signature,
                reason_code=embedding_runtime_failure,
            )
            configured_runtime_signature = {
                "embedding": dict(stored_index.embedding_signature),
                "retrieval": dict(stored_index.retrieval_config),
            }
        else:
            configured_provider = None
            configured_runtime_signature = None
    effective_runtime_signature = (
        dict(runtime_signature)
        if runtime_signature is not None
        else configured_runtime_signature
    )

    status = service.get_status(
        knowledge_base_id=knowledge_base_id,
        index_key=index_key,
        data_scope=data_scope,
        runtime_signature=effective_runtime_signature,
        mark_drift=detect_source_drift,
    )
    if (
        bootstrap_if_missing
        and embedding_runtime_failure is None
        and status.active_index_version_id is None
    ):
        try:
            with db.begin_nested():
                bootstrap = service.bootstrap_legacy_manifest(
                    knowledge_base_path(),
                    data_scope=data_scope,
                )
                if bootstrap.knowledge_base_id != knowledge_base_id:
                    raise KnowledgeLifecycleError(
                        "default_knowledge_base_identity_mismatch"
                    )
                build = service.build_index(
                    knowledge_base_id,
                    index_key=index_key,
                    data_scope=data_scope,
                    execution_mode=(
                        "real_provider"
                        if configured_provider is not None
                        else "offline_rule"
                    ),
                    provider_role=(
                        "embedding"
                        if configured_provider is not None
                        else "none"
                    ),
                    embedding_signature=(
                        dict(configured_provider.signature)
                        if configured_provider is not None
                        else None
                    ),
                    retrieval_config=configured_retrieval,
                    embedding_provider=configured_provider,
                )
                validation = service.validate_index(build.index_version_id)
                if not validation.valid:
                    raise KnowledgeLifecycleError(
                        validation.failure_code or "index_validation_failed"
                    )
                status = service.get_status(
                    knowledge_base_id=knowledge_base_id,
                    index_key=index_key,
                    data_scope=data_scope,
                    runtime_signature=runtime_signature,
                    mark_drift=False,
                )
                service.activate_index(
                    knowledge_base_id=knowledge_base_id,
                    index_version_id=build.index_version_id,
                    expected_revision=status.pointer_revision,
                    index_key=index_key,
                    data_scope=data_scope,
                    reason_code="initial_legacy_bootstrap",
                    runtime_signature=effective_runtime_signature,
                )
        except KnowledgeLifecycleError:
            # The nested transaction removes partial bootstrap rows. The
            # returned database authority will fail closed with no active index.
            pass

    if detect_source_drift:
        refreshed = service.get_status(
            knowledge_base_id=knowledge_base_id,
            index_key=index_key,
            data_scope=data_scope,
            runtime_signature=effective_runtime_signature,
            mark_drift=detect_source_drift,
        )
        if refreshed.active_index_version_id is not None:
            try:
                service.detect_source_drift(
                    knowledge_base_path(),
                    knowledge_base_id=knowledge_base_id,
                    data_scope=data_scope,
                    runtime_signature=effective_runtime_signature,
                )
            except (KnowledgeLifecycleError, OSError):
                service.mark_index_needs_reindex(
                    refreshed.active_index_version_id,
                    reason_code="source_drift_check_failed",
                )

    return DatabaseKnowledgeAuthority(
        db,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
        index_key=index_key,
        runtime_signature=effective_runtime_signature,
        embedding_provider=configured_provider,
        retrieval_config=configured_retrieval,
        allow_keyword_fallback=(
            settings.retrieval_allow_keyword_fallback
            and data_scope in {"demo", "test"}
        ),
    )


def knowledge_index_health_summary(
    db: Session,
    *,
    knowledge_base_id: str | None = None,
    data_scope: str | None = None,
    index_key: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Return a path- and content-free lifecycle health summary."""

    settings = settings or get_settings()
    knowledge_base_id = (
        settings.knowledge_base_id if knowledge_base_id is None else knowledge_base_id
    )
    data_scope = settings.knowledge_data_scope if data_scope is None else data_scope
    index_key = settings.knowledge_index_key if index_key is None else index_key
    embedding_runtime_status = (
        "disabled" if settings.knowledge_retrieval_mode != "hybrid" else "ready"
    )
    embedding_safety_reason_code = (
        "embedding_disabled_by_configuration"
        if settings.knowledge_retrieval_mode != "hybrid"
        else "embedding_local_snapshot_verified"
    )
    try:
        provider, _, runtime_signature = _configured_retrieval_runtime(settings)
        if isinstance(provider, LocalBgeEmbeddingProvider):
            provider.validate_local_runtime()
    except EmbeddingError as exc:
        runtime_signature = None
        embedding_runtime_status = "unavailable"
        embedding_safety_reason_code = exc.code

    status = KnowledgeLifecycleService(db).get_status(
        knowledge_base_id=knowledge_base_id,
        index_key=index_key,
        data_scope=data_scope,
        runtime_signature=runtime_signature,
        mark_drift=False,
    )
    active_index = (
        db.get(IndexVersion, status.active_index_version_id)
        if status.active_index_version_id is not None
        else None
    )
    active_strategy = (
        str(active_index.retrieval_config.get("strategy") or "").strip()
        if active_index is not None
        and isinstance(active_index.retrieval_config, Mapping)
        else ""
    )
    configured_strategy = (
        HYBRID_RETRIEVAL_CONFIG["strategy"]
        if settings.knowledge_retrieval_mode == "hybrid"
        else "deterministic-term-overlap"
    )
    reasons = list(status.reasons)
    if embedding_runtime_status == "unavailable":
        reasons.append(embedding_safety_reason_code)
    reasons = list(dict.fromkeys(reasons))
    usable = status.usable and embedding_runtime_status != "unavailable"
    return {
        "contract_version": KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
        "status": "ready" if usable else "degraded",
        "knowledge_base_id": status.knowledge_base_id,
        "data_scope": status.data_scope,
        "index_key": status.index_key,
        "active_index_version_id": status.active_index_version_id,
        "pointer_revision": status.pointer_revision,
        "index_status": status.index_status,
        "usable": usable,
        "reasons": reasons,
        "configured_retrieval_mode": settings.knowledge_retrieval_mode,
        "retrieval_strategy": active_strategy or configured_strategy,
        "retrieval_strategy_status": (
            "active"
            if active_strategy and usable
            else "configured_but_unavailable"
        ),
        "embedding_runtime_status": embedding_runtime_status,
        "embedding_safety_reason_code": embedding_safety_reason_code,
    }


def search_knowledge(
    authority: KnowledgeAuthority,
    *,
    query: str,
    required_points: list[str] | tuple[str, ...] | None = None,
    top_k: int = 6,
    purpose: str,
    subject_type: str,
    subject_id: str | int,
    settings: Settings | None = None,
) -> KnowledgeSearchResult:
    """Use the traced hybrid contract when configured, preserving old doubles."""

    settings = settings or get_settings()
    traced_search = getattr(authority, "search_with_trace", None)
    if (
        settings.knowledge_retrieval_mode != "hybrid"
        or not callable(traced_search)
    ):
        return authority.search(
            query=query,
            tags=list(required_points or ()),
            top_k=top_k,
        )
    request = RetrievalRequestV1(
        query=query,
        required_points=tuple(required_points or ()),
        top_k=top_k,
        purpose=purpose,
        subject_type=subject_type,
        subject_id=str(subject_id),
        allow_keyword_fallback=(
            settings.retrieval_allow_keyword_fallback
            and getattr(authority, "data_scope", "formal") in {"demo", "test"}
        ),
    )
    trace = traced_search(request)
    result = trace.search_result
    result.retrieval_strategy = trace.strategy
    result.retrieval_fallback_used = trace.fallback_used
    result.retrieval_hybrid_success = trace.hybrid_success
    result.retrieval_safety_reason_code = (
        trace.safety_reason_code or "retrieval_status_unavailable"
    )
    return result


def clear_knowledge_retrieval_runtime_cache() -> None:
    """Test/provisioning hook; model weights are never stored in the repository."""

    _cached_local_bge_provider.cache_clear()


def _configured_retrieval_runtime(
    settings: Settings,
    *,
    embedding_provider: EmbeddingProvider | None = None,
) -> tuple[
    EmbeddingProvider | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
]:
    if settings.knowledge_retrieval_mode != "hybrid":
        return None, None, None
    provider = embedding_provider or _cached_local_bge_provider(
        settings.embedding_model_path,
        settings.embedding_device,
    )
    retrieval_config = dict(HYBRID_RETRIEVAL_CONFIG)
    return (
        provider,
        retrieval_config,
        {
            "embedding": dict(provider.signature),
            "retrieval": retrieval_config,
        },
    )


@lru_cache(maxsize=4)
def _cached_local_bge_provider(
    model_path: str,
    device: str,
) -> LocalBgeEmbeddingProvider:
    return LocalBgeEmbeddingProvider(model_path, device=device)
