from collections.abc import Generator
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    future=True,
)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-resource-recommendation-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _login_user(client: TestClient, username: str = "resource-recommendation-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _payload() -> dict[str, object]:
    return {
        "goal_recognition_result": {
            "domain": "编程学习",
            "topic": "Python 编程基础",
            "target_depth": "完成入门学习",
            "intent_type": "系统学习",
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "baseline_level": "零基础",
            "recommended_difficulty": "入门",
            "knowledge_gaps": ["语法基础不足"],
        },
        "course_plan": {
            "course_title": "Python 编程基础学习计划",
            "difficulty": "入门",
            "modules": [
                {
                    "module_title": "基础阶段",
                    "chapters": [
                        {
                            "chapter_title": "Python 语法基础",
                            "key_points": ["Python", "编程基础"],
                        }
                    ],
                }
            ],
        },
        "candidate_resources": [],
    }


def _llm_result() -> dict[str, object]:
    return {
        "recommendations": [
            {
                "resource_id": "python_practice_002",
                "reason": "该资源适合用练习巩固 Python 基础语法。",
                "matched_tags": ["Python", "练习"],
                "priority": 1,
            },
            {
                "resource_id": "python_basic_001",
                "reason": "该资源适合先补齐 Python 基础概念。",
                "matched_tags": ["Python", "编程基础"],
                "priority": 2,
            },
        ],
        "recommendation_summary": "优先推荐 Python 基础资料和练习型资源。",
        "source": "llm",
    }


def test_agents_resources_recommend_endpoint_returns_fallback_result(
    client: TestClient,
):
    token = _login_user(client)

    response = client.post(
        "/api/v1/agents/resources/recommend",
        json=_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "resource-recommendation-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "resource-recommendation-trace-id"
    assert data["source"] == "fallback"
    assert 3 <= len(data["recommendations"]) <= 5
    assert data["recommendations"][0]["resource_id"] == "python_basic_001"
    assert "url" not in data["recommendations"][0]


def test_agents_resources_recommend_endpoint_can_use_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.agents.resource_recommendation_agent as resource_recommendation_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_result(), ensure_ascii=False)

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(resource_recommendation_agent, "chat", fake_chat)

    token = _login_user(client, username="resource-recommendation-llm-user")
    response = client.post(
        "/api/v1/agents/resources/recommend",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "llm"
    assert data["recommendations"][0]["resource_id"] == "python_practice_002"
    assert captured["response_format"] == "json_object"


def test_agents_resources_recommend_endpoint_falls_back_when_ollama_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.agents.resource_recommendation_agent as resource_recommendation_agent

    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(resource_recommendation_agent, "chat", unavailable_chat)

    token = _login_user(client, username="resource-recommendation-fallback-user")
    response = client.post(
        "/api/v1/agents/resources/recommend",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "fallback"
    assert data["recommendations"][0]["resource_id"].startswith("python_")


def test_agents_resources_recommend_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/agents/resources/recommend",
        json=_payload(),
        headers={"X-Request-ID": "resource-recommendation-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "resource-recommendation-no-token-trace-id",
    }
