import json
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deps import get_db
from app.core.response import success_response
from app.services.generation_runtime import generation_worker_status
from app.services.artifact_storage_service import artifact_storage_health
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleError
from app.services.knowledge_retrieval_service import EmbeddingError
from app.services.knowledge_runtime_service import knowledge_index_health_summary
from app.services.kokoro_tts_service import tts_sidecar_health

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live_check(request: Request) -> dict:
    """Process liveness only: it intentionally performs no dependency I/O."""

    return success_response(
        data={"status": "live"},
        trace_id=request.state.trace_id,
    )


@router.get("/health/ready")
async def ready_check(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    """Fail closed when a pre-production runtime dependency is unavailable."""

    components = {
        "database": _database_readiness(db),
        "migration": _migration_readiness(db),
        "worker": _worker_readiness(settings),
        "artifact_storage": artifact_storage_health(),
        "tts": tts_sidecar_health(),
    }
    ready = all(
        item["status"] in {"ready", "disabled"} for item in components.values()
    )
    status_code = 200 if ready else 503
    return JSONResponse(
        status_code=status_code,
        content=success_response(
            code=status_code,
            data={
                "status": "ready" if ready else "not_ready",
                "components": components,
            },
            trace_id=request.state.trace_id,
        ),
    )


@router.get("/health")
async def health_check(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    try:
        knowledge_index = knowledge_index_health_summary(db, settings=settings)
    except (
        EmbeddingError,
        KnowledgeLifecycleError,
        SQLAlchemyError,
        ValueError,
    ) as exc:
        reason_code = (
            exc.code
            if isinstance(exc, (EmbeddingError, KnowledgeLifecycleError))
            else "knowledge_index_status_unavailable"
        )
        knowledge_index = {
            "contract_version": "knowledge.lifecycle.v1",
            "status": "degraded",
            "usable": False,
            "reasons": [reason_code],
            "configured_retrieval_mode": settings.knowledge_retrieval_mode,
            "retrieval_strategy": (
                "bm25-exact-cosine-rrf"
                if settings.knowledge_retrieval_mode == "hybrid"
                else "deterministic-term-overlap"
            ),
            "retrieval_strategy_status": "configured_but_unavailable",
            "embedding_runtime_status": (
                "unavailable"
                if settings.knowledge_retrieval_mode == "hybrid"
                else "disabled"
            ),
            "embedding_safety_reason_code": reason_code,
        }
    return success_response(
        data={
            "status": "ok",
            "generation_worker": generation_worker_status(),
            "knowledge_index": knowledge_index,
            "knowledge_retrieval": _retrieval_health_summary(
                settings,
                knowledge_index,
            ),
        },
        trace_id=request.state.trace_id,
    )


def _retrieval_health_summary(
    settings: Settings,
    knowledge_index: dict[str, object],
) -> dict[str, object]:
    hybrid_enabled = settings.knowledge_retrieval_mode == "hybrid"
    embedding_runtime_status = str(
        knowledge_index.get("embedding_runtime_status")
        or ("ready" if hybrid_enabled else "disabled")
    )
    embedding_safety_reason_code = str(
        knowledge_index.get("embedding_safety_reason_code")
        or (
            "embedding_local_runtime_status_unavailable"
            if hybrid_enabled
            else "embedding_disabled_by_configuration"
        )
    )
    safety_codes = [
        embedding_safety_reason_code,
        "query_rewrite_deferred_with_reason",
        "reranker_deferred_with_reason",
        "graphrag_deferred_with_reason",
    ]
    if settings.retrieval_allow_keyword_fallback:
        safety_codes.append("keyword_fallback_demo_test_only")
    else:
        safety_codes.append("keyword_fallback_disabled")
    return {
        "contract_version": "knowledge.retrieval.v1",
        "status": (
            "ready"
            if bool(knowledge_index.get("usable"))
            and embedding_runtime_status in {"ready", "disabled"}
            else "degraded"
        ),
        "configured_mode": settings.knowledge_retrieval_mode,
        "strategy": str(
            knowledge_index.get("retrieval_strategy")
            or (
                "bm25-exact-cosine-rrf"
                if hybrid_enabled
                else "deterministic-term-overlap"
            )
        ),
        "strategy_status": str(
            knowledge_index.get("retrieval_strategy_status")
            or "configured_but_unavailable"
        ),
        "embedding_mode": (
            (
                f"local_bge_{settings.embedding_device}_float32"
                if embedding_runtime_status == "ready"
                else "local_bge_unavailable"
            )
            if hybrid_enabled
            else "disabled"
        ),
        "embedding_runtime_status": embedding_runtime_status,
        "reranker_mode": "deferred_with_reason",
        "safety_status_codes": safety_codes,
    }


def _database_readiness(db: Session) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return {"status": "not_ready", "reason": "database_query_failed"}
    return {"status": "ready", "reason": "query_ok"}


def _migration_readiness(db: Session) -> dict[str, str]:
    """Compare the database revision with the source tree's single head."""

    try:
        configured = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
        heads = tuple(ScriptDirectory.from_config(configured).get_heads())
        actual = tuple(
            str(row[0])
            for row in db.execute(text("SELECT version_num FROM alembic_version")).all()
        )
    except (OSError, SQLAlchemyError, ValueError):
        return {"status": "not_ready", "reason": "migration_revision_unavailable"}
    if len(heads) != 1:
        return {"status": "not_ready", "reason": "migration_source_has_multiple_heads"}
    if set(actual) != set(heads):
        return {"status": "not_ready", "reason": "migration_not_at_head"}
    return {"status": "ready", "reason": "single_head"}


def _worker_readiness(settings: Settings) -> dict[str, str]:
    if not settings.generation_worker_external:
        status = generation_worker_status()["status"]
        return (
            {"status": "ready", "reason": "embedded_worker_running"}
            if status == "running"
            else {"status": "not_ready", "reason": "generation_worker_not_running"}
        )

    token = settings.generation_worker_health_token.strip()
    url = settings.generation_worker_health_url.strip().rstrip("/")
    if not token or not _external_worker_health_url_allowed(settings, url):
        return {"status": "not_ready", "reason": "external_worker_health_unconfigured"}
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"X-EduAGent-Worker-Token": token},
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with closing(opener.open(request, timeout=5)) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return {"status": "not_ready", "reason": "external_worker_unavailable"}
    if payload.get("status") != "ready":
        return {"status": "not_ready", "reason": "external_worker_not_ready"}
    return {"status": "ready", "reason": "external_worker_running"}


def _external_worker_health_url_allowed(settings: Settings, url: str) -> bool:
    if url.startswith("http://worker:"):
        return True
    if str(getattr(settings, "app_env", "")).strip().lower() != "competition_local":
        return False
    parsed = urllib.parse.urlparse(url)
    return bool(
        parsed.scheme == "http"
        and parsed.hostname == "127.0.0.1"
        and parsed.username is None
        and parsed.password is None
        and parsed.path == "/internal/v1/health"
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )
