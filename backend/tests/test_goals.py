from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.generation import LearningGoal
from app.models.user import UserAccount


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-goal-tests-32-bytes")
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


def _login_user(client: TestClient, username: str = "goal-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def test_recognize_goal_saves_learning_goal(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习RAG应用开发，希望能做一个自己的知识库问答系统"},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "goal-recognize-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["trace_id"] == "goal-recognize-trace-id"
    assert data["learning_goal_id"] == 1
    assert data["domain"] == "AI应用开发"
    assert data["topic"] == "RAG应用开发"
    assert data["target_depth"] == "完成一个可运行Demo"
    assert data["intent_type"] == "项目实操"
    assert data["clarification_needed"] is False
    assert data["clarification_questions"] == []
    assert data["confidence"] >= 0.9
    assert data["fallback"] is True
    assert data["fallback_reason"] == "provider_disabled"
    assert data["llm_provider"] == "none"
    assert data["agent_trace"][0]["agent"] == "GoalRecognitionAgent"

    with TestingSessionLocal() as db:
        goal = db.scalar(select(LearningGoal))
        goal_count = db.scalar(select(func.count()).select_from(LearningGoal))

    assert goal_count == 1
    assert goal is not None
    assert goal.user_id == 1
    assert goal.raw_input == "我想学习RAG应用开发，希望能做一个自己的知识库问答系统"
    assert goal.confirmed is False


@pytest.mark.parametrize(
    "raw_input",
    [
        "我想学习 Python 数据分析",
        "我想准备考研数学",
        "我想学习 AI 应用开发，最好能做项目",
        "帮我生成一个前端学习路线",
        "随便看看",
    ],
)
def test_recognize_goal_provider_none_smoke_inputs(
    client: TestClient,
    raw_input: str,
):
    token = _login_user(client)

    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": raw_input},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["learning_goal_id"] == 1
    assert isinstance(data["domain"], str)
    assert isinstance(data["topic"], str)
    assert isinstance(data["target_depth"], str)
    assert isinstance(data["intent_type"], str)
    assert isinstance(data["clarification_questions"], list)
    assert isinstance(data["confidence"], float)
    assert data["fallback"] is True
    assert data["fallback_reason"] == "provider_disabled"
    assert data["llm_provider"] == "none"
    assert data["agent_trace"][0]["status"] == "fallback"


def test_recognize_goal_ollama_provider_uses_unified_llm_chat(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.llm import goal_recognition_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return """
        {
          "domain": "AI应用开发",
          "topic": "AI应用开发项目",
          "target_depth": "完成一个可运行Demo",
          "intent_type": "项目实操",
          "clarification_questions": [],
          "confidence": 0.86
        }
        """

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(goal_recognition_agent, "chat", fake_chat)

    token = _login_user(client, username="goal-unified-llm-user")
    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 AI 应用开发，最好能做项目"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["domain"] == "AI应用开发"
    assert data["topic"] == "AI应用开发项目"
    assert data["target_depth"] == "完成一个可运行Demo"
    assert data["intent_type"] == "项目实操"
    assert data["confidence"] == 0.86
    assert data["fallback"] is False
    assert data["fallback_reason"] is None
    assert data["llm_provider"] == "ollama"
    assert data["model_name"] == "deepseek-r1:8b-llama-distill-q4_K_M"
    assert data["agent_trace"][0]["status"] == "success"
    assert captured["response_format"] == "json_object"
    assert captured["messages"][0]["role"] == "system"
    assert "只输出 JSON" in captured["messages"][0]["content"]


def test_recognize_goal_prefers_llm_agent(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services import goal_service

    class StubGoalRecognitionAgent:
        def recognize(self, raw_input: str) -> dict[str, object]:
            assert raw_input == "我想系统学习如何做AI助教"
            return {
                "domain": "AI应用开发",
                "topic": "AI助教应用开发",
                "target_depth": "完成一个可运行Demo",
                "intent_type": "项目实操",
                "clarification_needed": False,
                "clarification_questions": [],
                "confidence": 0.82,
            }

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(goal_service, "GoalRecognitionAgent", StubGoalRecognitionAgent)

    token = _login_user(client, username="goal-llm-user")
    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想系统学习如何做AI助教"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["domain"] == "AI应用开发"
    assert data["topic"] == "AI助教应用开发"
    assert data["target_depth"] == "完成一个可运行Demo"
    assert data["intent_type"] == "项目实操"
    assert data["clarification_needed"] is False
    assert data["clarification_questions"] == []
    assert data["confidence"] == 0.82
    assert data["fallback"] is False
    assert data["fallback_reason"] is None
    assert data["llm_provider"] == "ollama"
    assert data["model_name"] == "deepseek-r1:8b-llama-distill-q4_K_M"
    assert data["agent_trace"][0]["status"] == "success"

    with TestingSessionLocal() as db:
        goal = db.scalar(select(LearningGoal))

    assert goal is not None
    assert goal.topic == "AI助教应用开发"
    assert float(goal.confidence) == pytest.approx(0.82)


def test_recognize_goal_falls_back_to_rules_when_llm_agent_fails(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.llm.goal_recognition_agent import GoalRecognitionError
    from app.services import goal_service

    class FailingGoalRecognitionAgent:
        def recognize(self, raw_input: str) -> dict[str, object]:
            raise GoalRecognitionError("invalid model JSON")

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(goal_service, "GoalRecognitionAgent", FailingGoalRecognitionAgent)

    token = _login_user(client, username="goal-fallback-user")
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
    assert data["fallback"] is True
    assert data["fallback_reason"] == "schema_validation_failed"
    assert data["agent_trace"][0]["status"] == "fallback"

    with TestingSessionLocal() as db:
        goal = db.scalar(select(LearningGoal))

    assert goal is not None
    assert goal.topic == "FastAPI后端开发"


def test_recognize_goal_falls_back_when_unified_llm_service_returns_none(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.llm import goal_recognition_agent

    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(goal_recognition_agent, "chat", unavailable_chat)

    token = _login_user(client, username="goal-ollama-unavailable-user")
    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "帮我生成一个前端学习路线"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["fallback"] is True
    assert data["fallback_reason"] == "llm_empty_response"
    assert data["llm_provider"] == "ollama"
    assert data["agent_trace"][0]["status"] == "fallback"


def test_recognize_short_goal_falls_back_when_llm_omits_clarification(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services import goal_service

    class UnhelpfulGoalRecognitionAgent:
        async def recognize_async(self, raw_input: str) -> dict[str, object]:
            return {
                "domain": "",
                "topic": "",
                "target_depth": "",
                "intent_type": "",
                "clarification_needed": False,
                "clarification_questions": [],
                "confidence": 0.0,
            }

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    get_settings.cache_clear()
    monkeypatch.setattr(
        goal_service,
        "GoalRecognitionAgent",
        UnhelpfulGoalRecognitionAgent,
    )

    token = _login_user(client, username="goal-unhelpful-llm-user")
    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学点东西"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["fallback"] is True
    assert data["fallback_reason"] == "schema_validation_failed"
    assert data["clarification_needed"] is True
    assert data["clarification_questions"]


def test_recognize_short_goal_returns_clarification(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "学AI"},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["clarification_needed"] is True
    assert "请补充你想学习的具体主题、当前基础和期望产出。" in data[
        "clarification_questions"
    ]
    assert data["confidence"] < 0.8

    with TestingSessionLocal() as db:
        goal = db.scalar(select(LearningGoal))

    assert goal is not None
    assert goal.clarification_needed is True
    assert goal.clarification_questions == data["clarification_questions"]


def test_submit_clarification_saves_answers_and_updates_missing_fields(
    client: TestClient,
):
    token = _login_user(client)
    headers = {"Authorization": f"Bearer {token}"}
    recognize_response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习"},
        headers=headers,
    )
    goal_id = recognize_response.json()["data"]["learning_goal_id"]

    response = client.post(
        f"/api/v1/goals/{goal_id}/clarification",
        json={
            "answers": {
                "你希望学习的具体技术方向或主题是什么？": "RAG 应用开发",
                "你希望达到了解概念、完成练习还是做出项目 Demo？": "做一个可运行 Demo",
            }
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "goal-clarification-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["trace_id"] == "goal-clarification-trace-id"
    assert data["goal_id"] == goal_id
    assert data["clarification_needed"] is False
    assert data["clarification_answers"][
        "你希望学习的具体技术方向或主题是什么？"
    ] == "RAG 应用开发"

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)

    assert goal is not None
    assert goal.clarification_needed is False
    assert goal.topic == "RAG应用开发"
    assert goal.target_depth == "完成一个可运行Demo"


def test_confirm_goal_marks_current_users_goal_confirmed(client: TestClient):
    token = _login_user(client)
    recognize_response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 Vue 3 前端项目开发"},
        headers={"Authorization": f"Bearer {token}"},
    )
    goal_id = recognize_response.json()["data"]["learning_goal_id"]

    response = client.post(
        f"/api/v1/goals/{goal_id}/confirm",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "goal-confirm-trace-id",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {"goal_id": goal_id, "confirmed": True},
        "trace_id": "goal-confirm-trace-id",
    }

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)

    assert goal is not None
    assert goal.confirmed is True


def test_user_cannot_operate_other_users_goal(client: TestClient):
    owner_token = _login_user(client, username="goal-owner")
    other_token = _login_user(client, username="goal-other")
    recognize_response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 FastAPI 后端接口开发"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    goal_id = recognize_response.json()["data"]["learning_goal_id"]

    clarification_response = client.post(
        f"/api/v1/goals/{goal_id}/clarification",
        json={"answers": {"补充问题": "补充回答"}},
        headers={
            "Authorization": f"Bearer {other_token}",
            "X-Request-ID": "other-clarification-trace-id",
        },
    )
    confirm_response = client.post(
        f"/api/v1/goals/{goal_id}/confirm",
        headers={
            "Authorization": f"Bearer {other_token}",
            "X-Request-ID": "other-confirm-trace-id",
        },
    )

    assert clarification_response.status_code == 404
    assert clarification_response.json()["message"] == "learning goal not found"
    assert clarification_response.json()["trace_id"] == "other-clarification-trace-id"
    assert confirm_response.status_code == 404
    assert confirm_response.json()["message"] == "learning goal not found"
    assert confirm_response.json()["trace_id"] == "other-confirm-trace-id"

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)

    assert goal is not None
    assert goal.confirmed is False
    assert goal.clarification_answers is None


def test_goal_recognize_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 RAG 应用开发"},
        headers={"X-Request-ID": "goal-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "goal-no-token-trace-id",
    }


def test_goal_recognize_rejects_admin_role(client: TestClient):
    with TestingSessionLocal() as db:
        admin = UserAccount(
            username="goal-admin",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
        )
        db.add(admin)
        db.commit()

    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "goal-admin", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "我想学习 RAG 应用开发"},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "goal-admin-trace-id",
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "forbidden",
        "error": {},
        "trace_id": "goal-admin-trace-id",
    }
