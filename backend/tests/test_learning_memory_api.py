from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers Stage 8 metadata
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, UserCourse
from app.models.learning_memory import MemoryFact
from app.models.mastery import LearningEventTruth
from app.models.task7 import LearningEvent
from app.models.user import UserAccount
from app.services.learning_memory_service import (
    materialize_memory_fact_from_truth,
    record_memory_consent,
)


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(bind=engine, class_=Session, future=True)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "memory-api-test-secret-key-32-bytes")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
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


def test_memory_api_is_scope_explicit_strict_and_idempotent(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = UserAccount(
            username="memory-api-user",
            password_hash="hash",
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        course = Course(
            user_id=user.id,
            title="Evidence memory API",
            domain="rag",
            status="published",
            review_status="approved",
        )
        db.add(course)
        db.flush()
        db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
        db.commit()
        token = create_access_token(subject=user.id, role=user.role)
        user_id = user.id
        course_id = course.id

    headers = {"Authorization": f"Bearer {token}"}
    formal = client.get(
        "/api/v1/learning/memory",
        params={"course_id": course_id, "data_scope": "formal"},
        headers=headers,
    )
    assert formal.status_code == 200
    assert formal.json()["data"]["data_scope"] == "formal"
    assert formal.json()["data"]["facts"] == []
    assert all(
        consent["active"] is False
        for consent in formal.json()["data"]["consents"]
    )

    invalid_extra = client.put(
        "/api/v1/learning/memory/consents/scene_learning_memory",
        params={"data_scope": "demo"},
        json={"action": "grant", "unexpected": True},
        headers={**headers, "Idempotency-Key": "memory-consent-demo-0001"},
    )
    assert invalid_extra.status_code == 422
    invalid_scope = client.get(
        "/api/v1/learning/memory",
        params={"course_id": course_id, "data_scope": "test"},
        headers=headers,
    )
    assert invalid_scope.status_code == 422

    request_headers = {
        **headers,
        "Idempotency-Key": "memory-consent-demo-0001",
    }
    granted = client.put(
        "/api/v1/learning/memory/consents/scene_learning_memory",
        params={"data_scope": "demo"},
        json={"action": "grant"},
        headers=request_headers,
    )
    repeated = client.put(
        "/api/v1/learning/memory/consents/scene_learning_memory",
        params={"data_scope": "demo"},
        json={"action": "grant"},
        headers=request_headers,
    )
    assert granted.status_code == repeated.status_code == 200
    assert granted.json()["data"]["active"] is True
    assert repeated.json()["data"]["active"] is True

    demo = client.get(
        "/api/v1/learning/memory",
        params={"course_id": course_id, "data_scope": "demo"},
        headers=headers,
    )
    assert demo.status_code == 200
    assert next(
        consent
        for consent in demo.json()["data"]["consents"]
        if consent["purpose"] == "scene_learning_memory"
    )["active"] is True

    # Establish audited L1 evidence through the service boundary, then prove
    # the public correction endpoint treats its idempotency key as a payload
    # commitment rather than a way to create multiple replacements.
    with TestingSessionLocal() as db:
        event = LearningEvent(
            user_id=user_id,
            course_id=course_id,
            event_type="assessment",
            contract_version="mastery.learning-event.v1",
            source_entity_type="test_submission",
            source_entity_id="memory-api-correction-source",
            reason="safe test evidence",
            evidence_payload={},
            event_payload={},
            source="seed",
            execution_mode="seed",
            fallback_used=False,
            idempotency_key="memory-api-correction-source-key",
        )
        db.add(event)
        db.flush()
        truth = LearningEventTruth(
            learning_event_id=event.id,
            user_id=user_id,
            course_id=course_id,
            data_scope="demo",
            execution_mode="seed",
            provider_role="none",
            event_kind="assessment",
            occurred_at=datetime.now(timezone.utc),
            stable_event_key="memory-api-correction-truth",
            qualification_status="eligible",
            eligibility_reason_code="demo_seed_eligible",
            is_correct=False,
        )
        db.add(truth)
        db.flush()
        fact = materialize_memory_fact_from_truth(
            db,
            user_id=user_id,
            course_id=course_id,
            data_scope="demo",
            learning_event_truth_id=truth.id,
            fact_key="study_pace",
            value_code="baseline_pace",
        )
        assert fact is not None
        fact_id = fact["fact_id"]
        db.commit()

    correction_headers = {
        **headers,
        "Idempotency-Key": "memory-fact-correction-demo-0001",
    }
    first_correction = client.post(
        f"/api/v1/learning/memory/facts/{fact_id}/actions",
        json={"action": "correct", "value": "short_sessions"},
        headers=correction_headers,
    )
    replay_correction = client.post(
        f"/api/v1/learning/memory/facts/{fact_id}/actions",
        json={"action": "correct", "value": "short_sessions"},
        headers=correction_headers,
    )
    changed_payload = client.post(
        f"/api/v1/learning/memory/facts/{fact_id}/actions",
        json={"action": "correct", "value": "long_sessions"},
        headers=correction_headers,
    )
    assert first_correction.status_code == replay_correction.status_code == 200
    assert (
        first_correction.json()["data"]["fact_id"]
        == replay_correction.json()["data"]["fact_id"]
    )
    assert changed_payload.status_code == 409
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(MemoryFact)) == 2

    # ``test`` is an internal-only service rail.  The public endpoint accepts
    # no test scope parameter, and a guessed direct fact ID must not bypass
    # that boundary.
    with TestingSessionLocal() as db:
        record_memory_consent(
            db,
            user_id=user_id,
            data_scope="test",
            purpose="scene_learning_memory",
            decision="granted",
            stable_event_key="memory-api-test-scope-consent",
        )
        test_event = LearningEvent(
            user_id=user_id,
            course_id=course_id,
            event_type="assessment",
            contract_version="mastery.learning-event.v1",
            source_entity_type="test_submission",
            source_entity_id="memory-api-test-scope-source",
            reason="safe test evidence",
            evidence_payload={},
            event_payload={},
            source="seed",
            execution_mode="seed",
            fallback_used=False,
            idempotency_key="memory-api-test-scope-source-key",
        )
        db.add(test_event)
        db.flush()
        test_truth = LearningEventTruth(
            learning_event_id=test_event.id,
            user_id=user_id,
            course_id=course_id,
            data_scope="test",
            execution_mode="seed",
            provider_role="none",
            event_kind="assessment",
            occurred_at=datetime.now(timezone.utc),
            stable_event_key="memory-api-test-scope-truth",
            qualification_status="eligible",
            eligibility_reason_code="test_seed_eligible",
            is_correct=False,
        )
        db.add(test_truth)
        db.flush()
        test_fact = materialize_memory_fact_from_truth(
            db,
            user_id=user_id,
            course_id=course_id,
            data_scope="test",
            learning_event_truth_id=test_truth.id,
            fact_key="study_pace",
            value_code="baseline_pace",
        )
        assert test_fact is not None
        test_fact_id = test_fact["fact_id"]
        db.commit()
    test_scope_action = client.post(
        f"/api/v1/learning/memory/facts/{test_fact_id}/actions",
        json={"action": "withdraw"},
        headers={**headers, "Idempotency-Key": "memory-api-test-fact-0001"},
    )
    assert test_scope_action.status_code == 404
    with TestingSessionLocal() as db:
        assert db.scalar(
            select(func.count())
            .select_from(MemoryFact)
            .where(MemoryFact.id == test_fact_id)
        ) == 1

    forgotten = client.post(
        "/api/v1/learning/memory/actions",
        params={"data_scope": "demo"},
        json={"action": "forget_all"},
        headers={**headers, "Idempotency-Key": "memory-forget-demo-0001"},
    )
    assert forgotten.status_code == 200
    assert forgotten.json()["data"]["original_learning_records_deleted"] is False
    after = client.get(
        "/api/v1/learning/memory",
        params={"course_id": course_id, "data_scope": "demo"},
        headers=headers,
    )
    assert all(
        consent["active"] is False for consent in after.json()["data"]["consents"]
    )
