from fastapi import APIRouter, Query
from types import SimpleNamespace
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.core.config import DEFAULT_SECRET_KEY, Settings, get_settings
from app.core.exceptions import AppException
from app.core.response import success_response
from app.main import app
from app.services.knowledge_retrieval_service import EmbeddingError
from app.api.v1.health import _worker_readiness


internal_router = APIRouter()


@internal_router.get("/api/v1/__test__/app-exception")
async def raise_app_exception():
    raise AppException(
        code=400,
        message="参数错误",
        error={"field": "name", "reason": "不能为空"},
    )


@internal_router.get("/api/v1/__test__/validation")
async def validation_endpoint(page: int = Query(...)):
    return success_response(data={"page": page})


@internal_router.get("/api/v1/__test__/unhandled")
async def unhandled_exception_endpoint():
    raise RuntimeError("unexpected error")


@internal_router.get("/api/v1/__test__/db-operational-error")
async def db_operational_error_endpoint():
    raise OperationalError("select 1", {}, RuntimeError("database unavailable"))


@internal_router.get("/api/v1/__test__/db-timeout")
async def db_timeout_endpoint():
    raise SQLAlchemyTimeoutError("database request timed out")


app.include_router(internal_router)

client = TestClient(app)
error_client = TestClient(app, raise_server_exceptions=False)


def test_competition_local_readiness_accepts_only_loopback_worker(monkeypatch):
    response = type(
        "WorkerResponse",
        (),
        {
            "read": lambda self: b'{"status":"ready"}',
            "close": lambda self: None,
        },
    )()
    opener = type(
        "WorkerOpener",
        (),
        {"open": lambda self, request, timeout: response},
    )()
    monkeypatch.setattr(
        "app.api.v1.health.urllib.request.build_opener",
        lambda *_args, **_kwargs: opener,
    )
    settings = SimpleNamespace(
        app_env="competition_local",
        generation_worker_external=True,
        generation_worker_health_url=(
            "http://127.0.0.1:8091/internal/v1/health"
        ),
        generation_worker_health_token="local-worker-token",
    )

    assert _worker_readiness(settings) == {
        "status": "ready",
        "reason": "external_worker_running",
    }


def test_formal_readiness_rejects_loopback_external_worker():
    settings = SimpleNamespace(
        app_env="formal",
        generation_worker_external=True,
        generation_worker_health_url=(
            "http://127.0.0.1:8091/internal/v1/health"
        ),
        generation_worker_health_token="formal-worker-token",
    )

    assert _worker_readiness(settings) == {
        "status": "not_ready",
        "reason": "external_worker_health_unconfigured",
    }


def test_health_response_format(monkeypatch):
    monkeypatch.setattr(
        "app.api.v1.health.knowledge_index_health_summary",
        lambda _db, **_kwargs: {
            "contract_version": "knowledge.lifecycle.v1",
            "status": "ready",
            "knowledge_base_id": "eduagent-rag-demo",
            "data_scope": "formal",
            "index_key": "canonical-keyword",
            "active_index_version_id": 1,
            "pointer_revision": 1,
            "index_status": "validated",
            "usable": True,
            "reasons": [],
        },
    )
    response = client.get("/api/v1/health", headers={"X-Request-ID": "test-trace-id"})

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {
            "status": "ok",
            "generation_worker": {"status": "disabled"},
            "knowledge_index": {
                "contract_version": "knowledge.lifecycle.v1",
                "status": "ready",
                "knowledge_base_id": "eduagent-rag-demo",
                "data_scope": "formal",
                "index_key": "canonical-keyword",
                "active_index_version_id": 1,
                "pointer_revision": 1,
                "index_status": "validated",
                "usable": True,
                "reasons": [],
            },
            "knowledge_retrieval": {
                "contract_version": "knowledge.retrieval.v1",
                "status": "ready",
                "configured_mode": "keyword",
                "strategy": "deterministic-term-overlap",
                "strategy_status": "configured_but_unavailable",
                "embedding_mode": "disabled",
                "embedding_runtime_status": "disabled",
                "reranker_mode": "deferred_with_reason",
                "safety_status_codes": [
                    "embedding_disabled_by_configuration",
                    "query_rewrite_deferred_with_reason",
                    "reranker_deferred_with_reason",
                    "graphrag_deferred_with_reason",
                    "keyword_fallback_disabled",
                ],
            },
        },
        "trace_id": "test-trace-id",
    }
    assert response.headers["X-Request-ID"] == "test-trace-id"


def test_health_degrades_safely_when_local_embedding_preflight_fails(
    monkeypatch,
):
    def fail_embedding_health(_db, **_kwargs):
        raise EmbeddingError("embedding_model_snapshot_hash_mismatch")

    settings = Settings(
        knowledge_retrieval_mode="hybrid",
        embedding_provider="local_bge",
        embedding_model_path="D:/private/models/missing",
        embedding_device="cpu",
    )
    monkeypatch.setattr(
        "app.api.v1.health.knowledge_index_health_summary",
        fail_embedding_health,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["knowledge_index"]["status"] == "degraded"
    assert data["knowledge_index"]["usable"] is False
    assert data["knowledge_index"]["reasons"] == [
        "embedding_model_snapshot_hash_mismatch"
    ]
    assert data["knowledge_retrieval"] == {
        "contract_version": "knowledge.retrieval.v1",
        "status": "degraded",
        "configured_mode": "hybrid",
        "strategy": "bm25-exact-cosine-rrf",
        "strategy_status": "configured_but_unavailable",
        "embedding_mode": "local_bge_unavailable",
        "embedding_runtime_status": "unavailable",
        "reranker_mode": "deferred_with_reason",
        "safety_status_codes": [
            "embedding_model_snapshot_hash_mismatch",
            "query_rewrite_deferred_with_reason",
            "reranker_deferred_with_reason",
            "graphrag_deferred_with_reason",
            "keyword_fallback_disabled",
        ],
    }
    assert "D:/private/models/missing" not in response.text


def test_app_exception_response_format():
    response = client.get(
        "/api/v1/__test__/app-exception",
        headers={"X-Request-ID": "app-exception-trace-id"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": 400,
        "message": "参数错误",
        "error": {"field": "name", "reason": "不能为空"},
        "trace_id": "app-exception-trace-id",
    }


def test_validation_exception_response_format():
    response = client.get(
        "/api/v1/__test__/validation",
        headers={"X-Request-ID": "validation-trace-id"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == 422
    assert body["message"] == "数据校验失败"
    assert body["trace_id"] == "validation-trace-id"
    assert "details" in body["error"]


def test_unhandled_exception_response_format():
    response = error_client.get(
        "/api/v1/__test__/unhandled",
        headers={"X-Request-ID": "unhandled-trace-id"},
    )

    assert response.status_code == 500
    assert response.json() == {
        "code": 500,
        "message": "服务器内部错误",
        "error": {},
        "trace_id": "unhandled-trace-id",
    }


def test_database_operational_error_response_format():
    response = error_client.get(
        "/api/v1/__test__/db-operational-error",
        headers={"X-Request-ID": "db-operational-trace-id"},
    )

    assert response.status_code == 503
    assert response.json() == {
        "code": 503,
        "message": "数据库服务暂时不可用，请稍后重试",
        "error": {},
        "trace_id": "db-operational-trace-id",
    }


def test_database_timeout_response_format():
    response = error_client.get(
        "/api/v1/__test__/db-timeout",
        headers={"X-Request-ID": "db-timeout-trace-id"},
    )

    assert response.status_code == 504
    assert response.json() == {
        "code": 504,
        "message": "数据库请求超时，请稍后重试",
        "error": {},
        "trace_id": "db-timeout-trace-id",
    }


def test_cors_allows_frontend_dev_origin():
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_settings_parse_supported_env_values():
    settings = Settings(
        app_name="test-app",
        app_env="test",
        api_v1_prefix="api/v1",
        cors_origins="http://localhost:3000, http://127.0.0.1:3000",
        database_url="sqlite:///./test.db",
        secret_key="test-secret",
        access_token_expire_minutes="30",
    )

    assert settings.app_name == "test-app"
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.cors_origins == [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    assert settings.database_url == "sqlite:///./test.db"
    assert settings.secret_key == "test-secret"
    assert settings.access_token_expire_minutes == 30
    assert settings.knowledge_retrieval_mode == "keyword"
    assert settings.embedding_provider == "none"
    assert settings.embedding_device == "cpu"
    assert settings.retrieval_allow_keyword_fallback is False


def test_settings_accepts_local_hybrid_retrieval():
    settings = Settings(
        knowledge_retrieval_mode="HYBRID",
        embedding_provider="LOCAL_BGE",
        embedding_model_path="D:/models/bge-small-zh-v1.5",
        embedding_device="CPU",
        retrieval_allow_keyword_fallback=True,
    )

    assert settings.knowledge_retrieval_mode == "hybrid"
    assert settings.embedding_provider == "local_bge"
    assert settings.embedding_device == "cpu"
    assert settings.retrieval_allow_keyword_fallback is True


def test_settings_rejects_hybrid_without_local_embedding():
    with pytest.raises(ValueError, match="EMBEDDING_PROVIDER"):
        Settings(
            knowledge_retrieval_mode="hybrid",
            embedding_provider="none",
        )


def test_settings_rejects_hybrid_without_local_model_path():
    with pytest.raises(ValueError, match="EMBEDDING_MODEL_PATH"):
        Settings(
            knowledge_retrieval_mode="hybrid",
            embedding_provider="local_bge",
        )


@pytest.mark.parametrize("app_env", ["production", "formal", "competition"])
def test_settings_rejects_default_secret_key_in_protected_environments(app_env):
    with pytest.raises(ValueError):
        Settings(app_env=app_env, secret_key=DEFAULT_SECRET_KEY)


@pytest.mark.parametrize("app_env", ["production", "formal", "competition"])
def test_settings_rejects_short_secret_key_in_protected_environments(app_env):
    with pytest.raises(ValueError, match="at least 32 bytes"):
        Settings(app_env=app_env, secret_key="too-short")


def test_settings_requires_explicit_pricing_for_formal_real_provider() -> None:
    with pytest.raises(ValueError, match="pricing"):
        Settings(
            app_env="formal",
            secret_key="x" * 32,
            llm_provider="openai-compatible",
        )

    settings = Settings(
        app_env="formal",
        secret_key="x" * 32,
        llm_provider="openai-compatible",
        formal_generation_pricing_version="formal-price-v1",
        formal_generation_input_cny_micros_per_million_tokens=1,
        formal_generation_output_cny_micros_per_million_tokens=1,
    )

    assert settings.formal_generation_pricing_version == "formal-price-v1"
