from collections.abc import Generator
from decimal import Decimal

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, LearningRecord, TestSubmission, UserCourse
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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-learning-overview-32-bytes")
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


def test_learning_overview_marks_absent_assessment_as_not_measured(client: TestClient):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "overview-empty")
        db.commit()
        headers = _headers(learner)

    response = client.get("/api/v1/learning/overview", headers=headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["contract_version"] == "learning.overview.v1"
    assert data["stats"] == {
        "total_courses": 0,
        "total_learning_time_minutes": None,
        "avg_correct_rate": None,
        "weak_points": [],
    }
    assert data["metrics_status"] == "not_measured"
    assert data["metric_statuses"]["avg_correct_rate"] == "not_measured"
    assert data["sections"]["courses"]["status"] == "empty"
    assert data["sections"]["resources"]["status"] == "empty"


def test_learning_overview_keeps_measured_zero_percent_distinct_from_missing_data(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "overview-zero")
        course = Course(
            user_id=learner.id,
            title="RAG overview course",
            domain="AI 应用开发",
            topic="RAG",
            difficulty="medium",
            summary="overview test course",
            target_level="demo",
            status="published",
            review_status="passed",
        )
        db.add(course)
        db.flush()
        db.add(UserCourse(
            user_id=learner.id,
            course_id=course.id,
            status="learning",
            progress=Decimal("0"),
            current_slide_no=1,
        ))
        db.add(LearningRecord(
            user_id=learner.id,
            course_id=course.id,
            learning_time_seconds=0,
            completion_status="learning",
            progress=Decimal("0"),
            current_slide_no=1,
        ))
        db.add(TestSubmission(
            user_id=learner.id,
            course_id=course.id,
            answers={"items": []},
            score=Decimal("0"),
            correct_rate=Decimal("0"),
            wrong_items=[],
            weak_points=[],
        ))
        db.commit()
        headers = _headers(learner)

    response = client.get("/api/v1/learning/overview", headers=headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["stats"]["total_learning_time_minutes"] == 0
    assert data["stats"]["avg_correct_rate"] == 0
    assert data["metric_statuses"]["avg_correct_rate"] == "measured"
    assert data["metrics_status"] == "measured"


def test_learning_overview_isolates_a_failed_course_region(client: TestClient, monkeypatch):
    import app.services.learning_overview_service as overview_service

    def fail_course_loader(*args, **kwargs):
        raise RuntimeError("course backend unavailable")

    monkeypatch.setattr(overview_service, "get_my_courses", fail_course_loader)
    with TestingSessionLocal() as db:
        learner = _create_user(db, "overview-partial")
        db.commit()
        headers = _headers(learner)

    response = client.get("/api/v1/learning/overview", headers=headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sections"]["courses"] == {
        "status": "unavailable",
        "items": [],
        "message": "该区域暂不可用，请稍后刷新。",
    }
    assert data["sections"]["metrics"]["status"] == "available"
    assert data["sections"]["resources"]["status"] == "empty"


def _create_user(db: Session, username: str) -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: UserAccount) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}
