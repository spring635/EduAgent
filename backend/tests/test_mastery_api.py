from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers mastery metadata
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, CourseTestItem, UserCourse
from app.models.user import UserAccount
from app.services.mastery_projection_service import materialize_course_mastery_mappings


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(bind=engine, class_=Session, future=True)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "mastery-api-test-secret-key-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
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


def test_mastery_api_is_scope_explicit_and_never_falls_back_to_demo(client: TestClient):
    with TestingSessionLocal() as db:
        user = UserAccount(
            username="mastery-api-user",
            password_hash="hash",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        course = Course(
            user_id=user.id,
            title="RAG API 掌握度",
            domain="rag",
            topic="api",
            status="published",
            review_status="approved",
        )
        db.add(course)
        db.flush()
        db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
        db.add(
            CourseTestItem(
                course_id=course.id,
                question_type="single_choice",
                question="不应出现在掌握度读取接口的问题正文",
                options=[{"label": "A", "text": "正确"}],
                answer="正确",
                knowledge_tags=["rag_overview"],
                score=1,
            )
        )
        db.flush()
        materialize_course_mastery_mappings(
            db, course_id=course.id, data_scope="demo"
        )
        db.commit()
        token = create_access_token(subject=user.id, role=user.role)
        course_id = course.id

    headers = {"Authorization": f"Bearer {token}"}
    formal = client.get(
        "/api/v1/learning/mastery",
        params={"course_id": course_id, "data_scope": "formal"},
        headers=headers,
    )
    demo = client.get(
        "/api/v1/learning/mastery",
        params={"course_id": course_id, "data_scope": "demo"},
        headers=headers,
    )
    invalid = client.get(
        "/api/v1/learning/mastery",
        params={"course_id": course_id, "data_scope": "test"},
        headers=headers,
    )

    assert formal.status_code == 200
    assert formal.json()["data"]["data_scope"] == "formal"
    assert formal.json()["data"]["catalog_status"] == "not_materialized"
    assert demo.status_code == 200
    demo_data = demo.json()["data"]
    assert demo_data["data_scope"] == "demo"
    assert demo_data["catalog_status"] == "materialized"
    assert demo_data["items"][0]["status"] == "unmeasured"
    assert "不代表低掌握度" in demo_data["items"][0]["explanation"]
    serialized = str(demo_data)
    assert "问题正文" not in serialized
    assert "reference_answer_sha256" not in serialized
    assert invalid.status_code == 422
