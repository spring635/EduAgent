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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-learning-assessment-32-bytes")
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


def _login_user(client: TestClient, username: str = "learning-assessment-user") -> str:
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
        "user_profile": {"nickname": "测试用户"},
        "course_plan": {
            "course_title": "Python 数据分析入门",
            "modules": [
                {
                    "module_index": 1,
                    "module_title": "基础",
                    "chapters": [
                        {"chapter_index": 1, "chapter_title": "环境搭建"},
                        {"chapter_index": 2, "chapter_title": "pandas 基础"},
                        {"chapter_index": 3, "chapter_title": "数据读取"},
                        {"chapter_index": 4, "chapter_title": "数据清洗"},
                        {"chapter_index": 5, "chapter_title": "简单可视化"},
                        {"chapter_index": 6, "chapter_title": "综合练习"},
                        {"chapter_index": 7, "chapter_title": "项目复盘"},
                        {"chapter_index": 8, "chapter_title": "后续提升"},
                        {"chapter_index": 9, "chapter_title": "报告输出"},
                        {"chapter_index": 10, "chapter_title": "课程总结"},
                    ],
                }
            ],
        },
        "learning_records": {
            "completed_chapters": 3,
            "total_chapters": 10,
            "study_minutes": 180,
            "last_study_time": "2099-01-01T00:00:00+00:00",
            "practice_results": [{"correct_rate": 0.75}],
        },
        "goal_recognition_result": {
            "topic": "Python 数据分析",
            "target_depth": "完成入门项目",
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "recommended_difficulty": "入门到中级",
        },
    }


def _llm_result() -> dict[str, object]:
    return {
        "overall_status": "正常推进",
        "completion_rate": 0.3,
        "mastery_level": "基础掌握中",
        "strengths": ["已完成基础章节学习"],
        "weaknesses": ["练习完成数量较少"],
        "risk_flags": [],
        "next_actions": ["复习最近两个章节", "完成一个小练习", "继续学习下一章节"],
        "review_suggestion": "建议每完成 2 个章节进行一次复盘。",
        "encouragement": "当前已经完成部分学习内容，建议保持稳定节奏。",
        "confidence": 0.72,
        "source": "llm",
    }


def test_agents_learning_assess_endpoint_returns_fallback_result(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/agents/learning/assess",
        json=_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "learning-assessment-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "learning-assessment-trace-id"
    assert data["source"] == "fallback"
    assert data["completion_rate"] == 0.3
    assert data["overall_status"] == "正常推进"
    assert data["next_actions"]


def test_agents_learning_assess_endpoint_can_use_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.agents.learning_assessment_agent as learning_assessment_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_result(), ensure_ascii=False)

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(learning_assessment_agent, "chat", fake_chat)

    token = _login_user(client, username="learning-assessment-llm-user")
    response = client.post(
        "/api/v1/agents/learning/assess",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "llm"
    assert data["overall_status"] == "正常推进"
    assert captured["response_format"] == "json_object"


def test_agents_learning_assess_endpoint_falls_back_when_ollama_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.agents.learning_assessment_agent as learning_assessment_agent

    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(learning_assessment_agent, "chat", unavailable_chat)

    token = _login_user(client, username="learning-assessment-fallback-user")
    response = client.post(
        "/api/v1/agents/learning/assess",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "fallback"
    assert data["overall_status"] == "正常推进"


def test_agents_learning_assess_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/agents/learning/assess",
        json=_payload(),
        headers={"X-Request-ID": "learning-assessment-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "learning-assessment-no-token-trace-id",
    }
