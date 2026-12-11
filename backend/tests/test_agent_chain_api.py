from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.generation import AgentLog, GenerationTask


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-agent-chain-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("VOICE_PROVIDER", "mock")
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


def _login_user(client: TestClient, username: str = "agent-chain-user") -> str:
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
        "raw_learning_goal": "我想学习 Python 数据分析，最好能做一个小项目。",
        "user_basic_info": {"role": "career_switcher"},
        "questionnaire_answers": {
            "python_experience": "基础语法了解一点",
            "project_preference": "数据分析小项目",
        },
        "learning_preferences": ["项目驱动", "分阶段练习"],
        "course_duration_days": 14,
        "daily_minutes": 60,
        "preferred_style": "项目驱动",
        "learning_records": {"completed_chapters": 0, "study_minutes": 0},
    }


def test_generate_agent_chain_runs_all_steps_and_writes_logs(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/courses/generate-agent-chain",
        json=_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "agent-chain-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["trace_id"] == "agent-chain-trace-id"
    assert data["status"] == "completed"
    assert data["trace_id"] == "agent-chain-trace-id"
    assert data["task_id"] == 1
    assert data["learning_goal_id"] == 1

    step_keys = [step["agent_key"] for step in data["steps"]]
    assert step_keys == [
        "goal_recognition",
        "profile_diagnosis",
        "course_planning",
        "chapter_content_generation",
        "resource_recommendation",
        "learning_assessment",
        "voice_output",
    ]
    assert all(step["log_id"] > 0 for step in data["steps"])
    assert {step["source"] for step in data["steps"]} >= {"fallback", "mock"}
    assert data["steps"][0]["fallback_reason"] == "provider_disabled"
    assert data["outputs"]["course_planning"]["estimated_total_hours"] == pytest.approx(
        14.0
    )
    assert data["outputs"]["voice_output"]["source"] == "mock"

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, data["task_id"])
        logs = db.scalars(select(AgentLog).order_by(AgentLog.id)).all()

    assert task is not None
    assert task.status == "completed"
    assert task.learning_goal_id == 1
    assert len(logs) == 7
    assert [log.agent_key for log in logs] == step_keys
    assert all(log.output_data for log in logs)


def test_generate_agent_chain_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/courses/generate-agent-chain",
        json=_payload(),
        headers={"X-Request-ID": "agent-chain-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json()["trace_id"] == "agent-chain-no-token-trace-id"


def test_agent_chain_steps_expose_canonical_stage_codes_and_contract_version(
    client: TestClient,
):
    token = _login_user(client)
    response = client.post(
        "/api/v1/courses/generate-agent-chain",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )

    steps = response.json()["data"]["steps"]
    assert all(step["contract_version"] == "1.0" for step in steps)
    assert [step["stage_code"] for step in steps] == [
        "target_recognition",
        "profile_diagnosis",
        "planning",
        "content_generation",
        "retrieval",
        "assessment",
        "completed",
    ]
