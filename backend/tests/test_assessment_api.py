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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-assessment-tests-32-bytes")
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


def _login_user(client: TestClient, username: str = "assessment-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _assessment_payload() -> dict[str, object]:
    return {
        "chapter_title": "接口参数与响应结构",
        "chapter_content": {
            "intro": "本章讲解路径参数、请求体和响应模型。",
            "sections": [
                {
                    "section_title": "路径参数",
                    "explanation": "路径参数用于表达资源标识。",
                    "key_terms": ["URL", "路径参数"],
                },
                {
                    "section_title": "响应模型",
                    "explanation": "响应模型用于约束接口输出字段。",
                    "key_terms": ["JSON", "Schema"],
                },
            ],
        },
        "chapter_goal": "理解接口如何接收参数并返回稳定响应",
        "difficulty": "入门",
        "key_points": ["路径参数", "请求体", "响应模型"],
        "quiz_question_count": 3,
        "short_answer_question_count": 1,
    }


def test_assessment_generate_endpoint_returns_fallback_result(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/assessments/generate",
        json=_assessment_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "assessment-generate-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "assessment-generate-trace-id"
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert len(data["quiz_questions"]) == 3
    assert len(data["short_answer_questions"]) == 1
    assert len(data["practice_tasks"]) == 1
    assert len(data["reference_answers"]) == 5
    assert len(data["rubrics"]) == 5
    assert data["difficulty"] == "入门"
    assert data["estimated_minutes"] >= 10
    assert data["quiz_questions"][0]["related_chapter_goal"] == _assessment_payload()["chapter_goal"]


def test_assessment_generate_endpoint_validates_required_fields(client: TestClient):
    token = _login_user(client, username="assessment-validation-user")

    response = client.post(
        "/api/v1/assessments/generate",
        json={"chapter_content": "", "chapter_goal": "", "difficulty": ""},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 422


def test_assessment_generate_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/assessments/generate",
        json=_assessment_payload(),
        headers={"X-Request-ID": "assessment-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "assessment-no-token-trace-id",
    }
