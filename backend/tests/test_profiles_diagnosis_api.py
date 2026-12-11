from collections.abc import Generator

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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-profile-diagnosis-32-bytes")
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


def _login_user(client: TestClient, username: str = "diagnosis-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def test_profiles_diagnose_returns_fallback_result_with_sparse_context(
    client: TestClient,
):
    token = _login_user(client)

    response = client.post(
        "/api/v1/profiles/diagnose",
        json={
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "RAG应用开发",
                "target_depth": "完成一个可运行Demo",
                "intent_type": "项目实操",
                "clarification_needed": False,
                "clarification_questions": [],
                "confidence": 0.85,
            },
            "raw_learning_goal": "我想学习RAG应用开发并做一个Demo",
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profiles-diagnose-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "profiles-diagnose-trace-id"
    assert data["base_level"] == "beginner"
    assert data["baseline_level"] == "零基础"
    assert data["knowledge_gaps"] == data["weaknesses"]
    assert "相关技术基础" in data["weaknesses"]
    assert data["estimated_daily_minutes"] == 60
    assert data["recommended_difficulty"] == "入门"
    assert data["need_more_info"] is True
    assert "当前画像信息不足，仅生成基础诊断结果" in data["diagnosis_summary"]
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True


def test_profiles_diagnose_accepts_user_profile_and_uses_llm_service(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.agents import profile_diagnosis_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return """
        {
          "base_level": "basic",
          "baseline_level": "入门基础",
          "knowledge_gaps": ["项目实践经验不足"],
          "weaknesses": ["项目实践经验不足"],
          "strengths": ["学习目标明确", "具备一定编程基础"],
          "recommended_difficulty": "入门到进阶",
          "learning_style_suggestion": "项目驱动 + 分阶段练习",
          "learning_style_suggestions": ["项目驱动 + 分阶段练习"],
          "estimated_daily_minutes": 60,
          "diagnosis_summary": "用户适合从基础知识复习开始，逐步进入项目实践。",
          "confidence": 0.78,
          "need_more_info": false,
          "clarification_questions": [],
          "source": "llm"
        }
        """

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(profile_diagnosis_agent, "chat", fake_chat)

    token = _login_user(client, username="diagnosis-llm-user")
    response = client.post(
        "/api/v1/profiles/diagnose",
        json={
            "user_profile": {
                "grade": "大三",
                "major": "计算机科学",
                "learning_base": "学过 Python 基础",
                "每日可学习时间": "60分钟",
                "学习偏好": ["项目实操", "分阶段练习"],
                "已掌握技能": ["Python", "HTML/CSS"],
            },
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "AI 应用开发",
                "target_depth": "完成一个可运行Demo",
                "intent_type": "项目实操",
                "confidence": 0.82,
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "llm"
    assert data["fallback_used"] is False
    assert data["base_level"] == "basic"
    assert data["knowledge_gaps"] == ["项目实践经验不足"]
    assert data["strengths"] == ["学习目标明确", "具备一定编程基础"]
    assert data["estimated_daily_minutes"] == 60
    assert captured["response_format"] == "json_object"
    assert "只输出合法 JSON" in captured["messages"][0]["content"]


def test_profiles_diagnose_falls_back_when_ollama_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.agents import profile_diagnosis_agent

    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(profile_diagnosis_agent, "chat", unavailable_chat)

    token = _login_user(client, username="diagnosis-ollama-down-user")
    response = client.post(
        "/api/v1/profiles/diagnose",
        json={
            "user_profile": {},
            "goal_recognition_result": {
                "domain": "前端开发",
                "topic": "前端学习路线",
                "target_depth": "入门",
                "intent_type": "course_generation",
                "confidence": 0.7,
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert data["estimated_daily_minutes"] == 60
    assert data["need_more_info"] is True


def test_profiles_diagnose_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/profiles/diagnose",
        json={
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "RAG应用开发",
                "target_depth": "完成一个可运行Demo",
                "intent_type": "项目实操",
                "confidence": 0.8,
            }
        },
        headers={"X-Request-ID": "profiles-diagnose-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "profiles-diagnose-no-token-trace-id",
    }


def test_profiles_diagnose_does_not_break_goal_recognition(client: TestClient):
    token = _login_user(client, username="diagnosis-goal-user")

    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 FastAPI 后端接口开发"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["domain"] == "后端开发"
    assert data["topic"] == "FastAPI后端开发"
    assert data["target_depth"] == "完成一个可运行Demo"
    assert data["intent_type"] == "项目实操"
