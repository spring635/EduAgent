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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-course-mvp-32-bytes")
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


def _login_user(client: TestClient, username: str = "course-mvp-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _mvp_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "I want to learn FastAPI backend API development and complete a runnable demo",
        "questionnaire_answers": {
            "skill_tags": ["Python"],
            "project_experience": "small personal demo",
            "weekly_time": "5-10 hours",
            "learning_preference": ["project practice"],
        },
        "learning_preferences": ["project practice"],
        "estimated_learning_time": "6 hours",
    }


def test_generate_mvp_endpoint_runs_minimal_sequential_pipeline(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/courses/generate-mvp",
        json=_mvp_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-mvp-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "course-mvp-trace-id"
    assert data["pipeline_status"]["status"] == "success"
    assert data["pipeline_status"]["completed_steps"] == [
        "goal_recognition",
        "profile_diagnosis",
        "course_plan",
        "first_chapter_content",
        "first_chapter_assessment",
        "quality_audit",
    ]
    assert "retrieval" not in str(data["pipeline_status"])

    for step_key in data["pipeline_status"]["completed_steps"]:
        assert data[step_key]["status"] in {"success", "fallback"}
        assert data[step_key]["input"] is not None
        assert data[step_key]["output"] is not None
        assert data[step_key]["error"] is None

    assert data["goal_recognition"]["status"] == "fallback"
    assert data["profile_diagnosis"]["status"] == "fallback"
    assert data["course_plan"]["status"] == "fallback"
    assert data["first_chapter_content"]["status"] == "fallback"
    assert data["first_chapter_assessment"]["status"] == "fallback"
    assert data["quality_audit"]["status"] == "success"

    course_plan = data["course_plan"]["output"]
    first_module = course_plan["modules"][0]
    first_chapter = first_module["chapters"][0]
    first_content = data["first_chapter_content"]["output"]
    first_assessment = data["first_chapter_assessment"]["output"]

    assert 3 <= len(course_plan["modules"]) <= 5
    assert first_content["chapter_title"] == first_chapter["chapter_title"]
    assert 2 <= len(first_content["sections"]) <= 4
    assert len(first_assessment["quiz_questions"]) >= 3
    assert len(first_assessment["practice_tasks"]) == 1
    assert data["quality_audit"]["output"]["audit_status"] in {
        "pass",
        "warning",
        "failed",
    }
    assert len(data["agent_trace"]) == 6
    assert {item["source"] for item in data["agent_trace"]} == {"existing_step"}
    assert data["agent_trace"][0]["agent"] == "GoalRecognitionAgent"


def test_generate_mvp_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/courses/generate-mvp",
        json=_mvp_payload(),
        headers={"X-Request-ID": "course-mvp-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "course-mvp-no-token-trace-id",
    }


def test_generate_mvp_error_fields_are_sanitized(client: TestClient, monkeypatch):
    """隐私边界：规则 fallback 抛异常时，返回给前端的 error 只含白名单错误码，
    不得包含异常原文（可能含 Provider 原文、提示词片段或用户内容）。"""
    import app.services.course_generation_orchestrator as orchestrator

    sensitive = (
        "SECRET_PROVIDER_OUTPUT_7f3a91 原始响应正文不应外泄 "
        "api_key=sk-test-abc12345"
    )

    def _exploding_rules(raw_learning_goal: str):
        raise RuntimeError(sensitive)

    monkeypatch.setattr(orchestrator, "_recognize_by_rules", _exploding_rules)

    token = _login_user(client)
    response = client.post(
        "/api/v1/courses/generate-mvp",
        json=_mvp_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-mvp-sanitize-trace-id",
        },
    )
    body = response.text
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["pipeline_status"]["status"] == "failed"
    assert data["pipeline_status"]["failed_steps"] == ["goal_recognition"]
    assert data["goal_recognition"]["status"] == "failed"
    # 白名单错误码：未知异常 -> unknown_error
    assert data["goal_recognition"]["error"] == "unknown_error"
    # 敏感原文绝不出现在响应体
    assert sensitive not in body
    assert "SECRET_PROVIDER_OUTPUT" not in body
    assert "sk-test" not in body

