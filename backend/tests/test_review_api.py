from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register Stage 8 tables
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, CourseTestItem, UserCourse
from app.models.mastery import KnowledgePoint, QuestionKnowledgePointMapping
from app.models.review import ReviewCard, ReviewSession
from app.models.user import UserAccount
from app.services.review_scheduler_service import get_review_queue


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(bind=engine, class_=Session, future=True)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "review-api-test-secret-key-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def test_first_review_queue_read_commits_card_for_follow_up_session(client: TestClient):
    user_id, course_id, token = _seed_review_course()
    headers = {"Authorization": f"Bearer {token}"}

    formal = client.get(
        "/api/v1/learning/reviews",
        params={"course_id": course_id, "data_scope": "formal"},
        headers=headers,
    )
    assert formal.status_code == 200
    assert formal.json()["data"]["summary"]["due"] == 0

    queue = client.get(
        "/api/v1/learning/reviews",
        params={"course_id": course_id, "data_scope": "demo"},
        headers=headers,
    )
    assert queue.status_code == 200
    item = queue.json()["data"]["items"][0]
    card_id = item["card_id"]
    assert item["state"] == "due"
    assert "接口题目正文" not in json.dumps(queue.json(), ensure_ascii=False)

    # This verifies the GET commit, not just its response: the next request
    # uses an independent Session supplied by the dependency override.
    with TestingSessionLocal() as db:
        card = db.scalar(
            select(ReviewCard).where(ReviewCard.id == card_id, ReviewCard.user_id == user_id)
        )
        assert card is not None

    malformed_session = client.post(
        f"/api/v1/learning/reviews/{card_id}/sessions",
        json={"client_request_id": "api-session-bad-0001", "unexpected": True},
        headers={**headers, "Idempotency-Key": "api-session-bad-0001"},
    )
    assert malformed_session.status_code == 422
    session = client.post(
        f"/api/v1/learning/reviews/{card_id}/sessions",
        json={"client_request_id": "api-session-0001"},
        headers={**headers, "Idempotency-Key": "api-session-0001"},
    )
    assert session.status_code == 200
    data = session.json()["data"]
    assert data["card_id"] == card_id
    assert data["prompt"]["question"] == "接口题目正文"

    invalid_scope = client.get(
        "/api/v1/learning/reviews",
        params={"course_id": course_id, "data_scope": "test"},
        headers=headers,
    )
    assert invalid_scope.status_code == 422
    naive_as_of = client.get(
        "/api/v1/learning/reviews",
        params={"course_id": course_id, "data_scope": "demo", "as_of": "2026-08-03T08:00:00"},
        headers=headers,
    )
    assert naive_as_of.status_code == 422
    blocked_filter = client.get(
        "/api/v1/learning/reviews",
        params={"course_id": course_id, "data_scope": "demo", "status": "blocked"},
        headers=headers,
    )
    assert blocked_filter.status_code == 200


def test_direct_review_id_endpoints_reject_internal_test_scope(client: TestClient):
    user_id, course_id, token = _seed_review_course()
    test_card_id, test_session_id = _seed_internal_test_scope_review(
        user_id=user_id,
        course_id=course_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    create = client.post(
        f"/api/v1/learning/reviews/{test_card_id}/sessions",
        json={"client_request_id": "test-scope-api-session-0001"},
        headers={**headers, "Idempotency-Key": "test-scope-api-session-0001"},
    )
    assert create.status_code == 404
    logs = client.get(
        f"/api/v1/learning/reviews/{test_card_id}/logs",
        headers=headers,
    )
    assert logs.status_code == 404
    hint = client.post(
        f"/api/v1/learning/review-sessions/{test_session_id}/hint",
        headers=headers,
    )
    assert hint.status_code == 404
    attempt = client.post(
        f"/api/v1/learning/review-sessions/{test_session_id}/attempts",
        json={
            "answer": "姝ｇ‘",
            "client_request_id": "test-scope-api-attempt-0001",
        },
        headers={**headers, "Idempotency-Key": "test-scope-api-attempt-0001"},
    )
    assert attempt.status_code == 404


def _seed_review_course() -> tuple[int, int, str]:
    with TestingSessionLocal() as db:
        user = UserAccount(
            username="review-api-user",
            password_hash="hash",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        course = Course(
            user_id=user.id,
            title="API review course",
            domain="rag",
            status="published",
            review_status="approved",
        )
        db.add(course)
        db.flush()
        db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
        item = CourseTestItem(
            course_id=course.id,
            question_type="single_choice",
            question="接口题目正文",
            options=[{"label": "A", "text": "正确"}],
            answer="正确",
            explanation="安全解释",
            score=1,
        )
        point = KnowledgePoint(
            namespace="rag",
            knowledge_key="api_review",
            label="API review",
            data_scope="demo",
            version=1,
            status="active",
        )
        db.add_all([item, point])
        db.flush()
        db.add(
            QuestionKnowledgePointMapping(
                course_id=course.id,
                course_test_item_id=item.id,
                knowledge_point_id=point.id,
                data_scope="demo",
                mapping_version=1,
                weight=1,
                question_sha256=_hash(item.question),
                reference_answer_sha256=_hash(item.answer or ""),
                scoring_rule_sha256=_hash_json(
                    {
                        "question_type": item.question_type,
                        "options": item.options,
                        "score": item.score,
                    }
                ),
                grading_mode="option_match",
                review_status="approved",
            )
        )
        db.commit()
        return user.id, course.id, create_access_token(subject=user.id, role=user.role)


def _seed_internal_test_scope_review(*, user_id: int, course_id: int) -> tuple[int, int]:
    """Create a test-only card/session through internal service/model setup."""

    with TestingSessionLocal() as db:
        item = db.scalar(select(CourseTestItem).where(CourseTestItem.course_id == course_id))
        assert item is not None
        point = KnowledgePoint(
            namespace="rag",
            knowledge_key="api_review_internal_test",
            label="API review internal test",
            data_scope="test",
            version=1,
            status="active",
        )
        db.add(point)
        db.flush()
        db.add(
            QuestionKnowledgePointMapping(
                course_id=course_id,
                course_test_item_id=item.id,
                knowledge_point_id=point.id,
                data_scope="test",
                mapping_version=1,
                weight=1,
                question_sha256=_hash(item.question),
                reference_answer_sha256=_hash(item.answer or ""),
                scoring_rule_sha256=_hash_json(
                    {
                        "question_type": item.question_type,
                        "options": item.options,
                        "score": item.score,
                    }
                ),
                grading_mode="option_match",
                review_status="approved",
            )
        )
        db.flush()
        now = datetime.now(timezone.utc)
        queue = get_review_queue(
            db,
            user_id=user_id,
            course_id=course_id,
            data_scope="test",
            as_of=now,
        )
        card_id = queue["items"][0]["card_id"]
        card = db.get(ReviewCard, card_id)
        assert card is not None
        session = ReviewSession(
            review_card_id=card.id,
            user_id=user_id,
            course_id=course_id,
            data_scope="test",
            source_question_mapping_id=card.source_question_mapping_id,
            source_course_test_item_id=card.source_course_test_item_id,
            idempotency_key="api-internal-test-session-0001",
            status="open",
            opened_at=now,
            expires_at=now + timedelta(minutes=30),
            attempt_count=0,
            hint_used=False,
            attempt_receipts=[],
        )
        db.add(session)
        db.commit()
        return card.id, session.id


def _hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _hash_json(value: object) -> str:
    return _hash(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
