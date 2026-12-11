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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-course-content-32-bytes")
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


def _login_user(client: TestClient, username: str = "course-content-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _planning_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "我想学习 FastAPI 后端接口开发，并完成一个 Demo",
        "goal_recognition_result": {
            "domain": "后端开发",
            "topic": "FastAPI后端开发",
            "target_depth": "完成一个可运行Demo",
            "intent_type": "项目实操",
            "clarification_needed": False,
            "clarification_questions": [],
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "weaknesses": ["接口设计基础", "数据校验"],
            "recommended_difficulty": "入门到中级",
            "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
            "diagnosis_summary": "适合从最小接口案例入手。",
            "confidence": 0.82,
            "need_more_info": False,
            "clarification_questions": [],
        },
        "learning_preferences": ["项目实操"],
        "estimated_learning_time": "6小时",
    }


def test_course_chapter_generate_endpoint_uses_planning_chapter_and_returns_fallback(
    client: TestClient,
):
    token = _login_user(client)
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Request-ID": "course-content-trace-id",
    }

    planning_response = client.post(
        "/api/v1/courses/plan",
        json=_planning_payload(),
        headers=headers,
    )
    planning = planning_response.json()["data"]
    module = planning["modules"][0]
    chapter = module["chapters"][0]

    response = client.post(
        "/api/v1/courses/chapters/generate",
        json={
            "course_title": planning["course_title"],
            "module_title": module["module_title"],
            "chapter_title": chapter["chapter_title"],
            "chapter_goal": chapter["chapter_goal"],
            "key_points": chapter["key_points"],
            "difficulty": chapter["difficulty"],
            "profile_diagnosis_result": _planning_payload()["profile_diagnosis_result"],
        },
        headers=headers,
    )
    body = response.json()
    data = body["data"]

    assert planning_response.status_code == 200
    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "course-content-trace-id"
    assert data["chapter_title"] == chapter["chapter_title"]
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert 2 <= len(data["learning_objectives"]) <= 4
    assert 2 <= len(data["sections"]) <= 4
    assert {"section_title", "explanation", "key_terms"} <= data["sections"][0].keys()
    assert len(data["examples"]) >= 1
    assert "测验题" not in str(data)
    assert "TTS" not in str(data)


def test_course_chapter_generate_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/courses/chapters/generate",
        json={
            "course_title": "FastAPI 后端接口开发",
            "module_title": "接口基础",
            "chapter_title": "请求参数与响应结构",
            "chapter_goal": "理解接口输入输出",
            "key_points": ["路径参数", "响应模型"],
            "difficulty": "入门",
        },
        headers={"X-Request-ID": "course-content-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "course-content-no-token-trace-id",
    }
