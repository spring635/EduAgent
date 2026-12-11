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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-quality-audit-32-bytes")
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


def _login_user(client: TestClient, username: str = "quality-audit-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _quality_audit_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "学习 FastAPI 接口开发",
        "goal_recognition_result": {
            "domain": "后端开发",
            "topic": "FastAPI 接口开发",
            "target_depth": "完成可运行 Demo",
            "intent_type": "项目实操",
            "confidence": 0.86,
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "recommended_difficulty": "入门到中级",
            "weaknesses": ["请求参数"],
            "confidence": 0.8,
        },
        "course_planning_result": {
            "course_title": "FastAPI 接口开发工作坊",
            "course_summary": "面向后端开发入门者的 FastAPI 接口开发课程。",
            "modules": [
                {
                    "module_title": "接口基础",
                    "chapters": [
                        {
                            "chapter_title": "请求参数与响应结构",
                            "chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                            "key_points": ["路径参数", "请求体", "响应模型"],
                            "difficulty": "入门到中级",
                        }
                    ],
                },
                {"module_title": "数据校验", "chapters": []},
                {"module_title": "实战项目", "chapters": []},
            ],
            "difficulty_progression": "入门到中级",
        },
        "chapter_content_result": {
            "chapter_title": "请求参数与响应结构",
            "learning_objectives": ["理解路径参数", "掌握请求体和响应模型"],
            "intro": "本章围绕 FastAPI 接口开发中的路径参数、请求体和响应模型展开。",
            "sections": [
                {
                    "section_title": "路径参数",
                    "explanation": "路径参数用于表达资源标识。",
                    "key_terms": ["路径参数"],
                },
                {
                    "section_title": "请求体与响应模型",
                    "explanation": "请求体承载结构化输入，响应模型约束稳定 JSON 输出。",
                    "key_terms": ["请求体", "响应模型"],
                },
            ],
            "summary": "本章覆盖路径参数、请求体和响应模型。",
        },
        "assessment_result": {
            "quiz_questions": [
                {"question": "路径参数用于什么？", "related_knowledge_points": ["路径参数"]},
                {"question": "请求体承载什么？", "related_knowledge_points": ["请求体"]},
                {"question": "响应模型约束什么？", "related_knowledge_points": ["响应模型"]},
            ],
            "short_answer_questions": [
                {"question": "说明请求体和响应模型的关系。", "related_knowledge_points": ["请求体", "响应模型"]}
            ],
            "practice_tasks": [
                {"title": "设计课程详情接口", "related_knowledge_points": ["路径参数", "请求体", "响应模型"]}
            ],
            "difficulty": "入门到中级",
        },
    }


def test_quality_audit_endpoint_returns_structured_rule_result(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/quality/audit",
        json=_quality_audit_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "quality-audit-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "quality-audit-trace-id"
    assert data["audit_status"] == "pass"
    assert data["risk_level"] == "low"
    assert data["issues"] == []
    assert data["should_regenerate"] is False
    assert data["source"] == "rules"
    assert data["fallback_used"] is False


def test_quality_audit_endpoint_validates_required_fields(client: TestClient):
    token = _login_user(client, username="quality-audit-validation-user")

    response = client.post(
        "/api/v1/quality/audit",
        json={"raw_learning_goal": ""},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 422


def test_quality_audit_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/quality/audit",
        json=_quality_audit_payload(),
        headers={"X-Request-ID": "quality-audit-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "quality-audit-no-token-trace-id",
    }
