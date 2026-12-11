from collections.abc import Generator
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    Course,
    LearnerProfile,
    LearningEvent,
    LearningPath,
    LearningRecommendation,
    TutorGroundingReceipt,
    TutorRequest,
    TutorSession,
    UserAccount,
    UserFeedback,
)
from app.schemas.task7 import (
    RecommendationAcceptAction,
    RecommendationCompleteAction,
    RecommendationIgnoreAction,
    RecommendationLaterAction,
    RecommendationReopenAction,
    RecommendationUndoAction,
    RemedialExercisePayload,
    TutorCitationPublic,
)
from app.services.learning_decision_service import (
    apply_recommendation_action,
    create_recommendation,
    record_legacy_signal,
    record_observation,
    withdraw_recommendation,
)


engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-learning-decisions-32")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _seed(db: Session) -> tuple[UserAccount, Course, LearningPath, dict[str, object]]:
    user = UserAccount(username="decision-user", password_hash="x", role="user", status="active")
    db.add(user)
    db.flush()
    course = Course(user_id=user.id, title="Grounded RAG", domain="RAG", status="published")
    db.add(course)
    db.flush()
    profile = LearnerProfile(
        user_id=user.id,
        current_level="unknown",
        ability_scores={},
        weak_points=[],
        strong_points=[],
        learning_preference={},
        recommended_difficulty="unknown",
        profile_source="unknown",
    )
    path = LearningPath(
        user_id=user.id,
        course_id=course.id,
        path_nodes=[],
        next_recommendation="继续完成当前课程。",
    )
    db.add_all((profile, path))
    db.flush()
    session = TutorSession(user_id=user.id, course_id=course.id, title="Tutor")
    db.add(session)
    db.flush()
    request = TutorRequest(
        user_id=user.id,
        course_id=course.id,
        client_request_id="evidence-request",
        session_id=session.id,
        status="success",
    )
    db.add(request)
    db.flush()
    receipt = TutorGroundingReceipt(
        request_id=request.id,
        contract_version="task7.tutor-grounding-receipt.v1",
        receipt_sha256="c" * 64,
        receipt_payload={
            "used_chunk_refs": [
                {
                    "knowledge_base_id": "test-kb",
                    "knowledge_base_version": "v1",
                    "chunk_id": "rag-chunk",
                    "chunk_version": "a" * 64,
                    "content_sha256": "b" * 64,
                }
            ]
        },
    )
    db.add(receipt)
    db.flush()
    evidence = {
        "evidence_type": "canonical_chunk",
        "grounding_receipt_id": receipt.id,
        "grounding_receipt_sha256": receipt.receipt_sha256,
        "chunk_id": "rag-chunk",
        "chunk_version": "a" * 64,
        "content_sha256": "b" * 64,
    }
    return user, course, path, evidence


def _payload(observation_id: int) -> RemedialExercisePayload:
    return RemedialExercisePayload(
        recommendation_type="remedial_exercise",
        title="补强 RAG 检索",
        target_knowledge_keys=("retrieval",),
        learning_objectives=("识别检索链路的作用",),
        estimated_minutes=20,
        source_event_ids=(observation_id,),
        citations=(
            TutorCitationPublic(
                citation_id="cit_4d1f4161a2cdc94b993388da0a1aeb19eda772091fe2dbbe0ff9dc1e6bd9c0af",
                document_title="RAG Guide",
                heading="Retrieval",
                excerpt="Retrieve verified chunks before generating a response.",
                source_label="RAG Guide",
                knowledge_base_version="v1",
            ),
        ),
        completion_rule={"rule_type": "manual_confirm"},
        exercise_mode="evidence_derived",
        instructions=("根据引用复盘检索步骤。",),
        checkpoints=("能够说明检索的输入与输出。",),
    )


def _recommendation(db: Session) -> tuple[UserAccount, Course, LearningPath, LearningRecommendation]:
    user, course, path, evidence = _seed(db)
    observation = record_observation(
        db,
        user_id=user.id,
        course_id=course.id,
        observation_type="test_result",
        knowledge_key="retrieval",
        label="检索",
        observed_value="wrong_answer",
        measurement_status="measured",
        evidence_refs=(evidence,),
        reason_code="measured_wrong_answer",
        idempotency_key="observation-1",
    )
    recommendation = create_recommendation(
        db,
        user_id=user.id,
        course_id=course.id,
        payload=_payload(observation.id),
        evidence_refs=(evidence,),
        reason_code="measured_weak_point",
        idempotency_key="recommendation-1",
    )
    db.commit()
    return user, course, path, recommendation


def test_legacy_feedback_becomes_observation_without_mutating_profile_or_path(client: TestClient):
    with SessionLocal() as db:
        user, course, path, _ = _seed(db)
        path_id = path.id
        record_legacy_signal(
            db,
            user_id=user.id,
            course_id=course.id,
            event_type="user_feedback",
            signals={"user_feedback_id": _add_feedback(db, user.id, course.id)},
        )
        db.commit()
        profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user.id))
        persisted_path = db.get(LearningPath, path_id)
        events = db.scalars(select(LearningEvent).order_by(LearningEvent.id)).all()

    assert profile is not None
    assert profile.weak_points == []
    assert persisted_path is not None
    assert persisted_path.next_recommendation == "继续完成当前课程。"
    assert [event.event_type for event in events] == [
        "projection_baseline_user_profile",
        "projection_baseline_course_path",
        "learning_observation",
    ]
    assert all("反馈正文" not in str(event.event_payload) for event in events)


def test_accept_complete_undo_are_append_only_and_rebuild_projections(client: TestClient):
    with SessionLocal() as db:
        user, course, path, recommendation = _recommendation(db)
        accepted = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationAcceptAction(
                action="accept", client_request_id="accept-1", expected_version=1
            ),
        )
        db.commit()
        assert accepted["recommendation"]["status"] == "accepted"
        assert path.next_recommendation == "补强 RAG 检索"
        profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user.id))
        assert profile is not None and profile.weak_points == ["检索"]

        feedback_id = _add_feedback(db, user.id, course.id)
        completed = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationCompleteAction(
                action="complete",
                client_request_id="complete-1",
                expected_version=2,
                evidence_refs=(
                    {
                        "evidence_type": "user_feedback",
                        "user_feedback_id": feedback_id,
                        "difficulty_feedback": "suitable",
                        "content_rating": 5,
                        "usefulness_rating": 5,
                    },
                ),
            ),
        )
        db.commit()
        assert completed["recommendation"]["status"] == "completed"
        assert path.next_recommendation is None

        undone = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationUndoAction(
                action="undo", client_request_id="undo-complete-1", expected_version=3
            ),
        )
        db.commit()
        assert undone["recommendation"]["status"] == "accepted"
        assert path.next_recommendation == "补强 RAG 检索"
        events = db.scalars(select(LearningEvent).order_by(LearningEvent.id)).all()

    assert [event.event_type for event in events][-3:] == [
        "recommendation_accepted",
        "recommendation_completed",
        "recommendation_undone",
    ]


def test_action_idempotency_conflict_and_api_owner_boundary(client: TestClient):
    with SessionLocal() as db:
        user, _course, _path, recommendation = _recommendation(db)
        recommendation_id = recommendation.id
        other = UserAccount(username="other-decision-user", password_hash="x", role="user", status="active")
        db.add(other)
        db.commit()
        headers = {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}
        other_headers = {"Authorization": f"Bearer {create_access_token(other.id, other.role)}"}

    accepted = client.post(
        f"/api/v1/learning/recommendations/{recommendation_id}/actions",
        json={"action": "accept", "client_request_id": "api-accept", "expected_version": 1},
        headers=headers,
    )
    replayed = client.post(
        f"/api/v1/learning/recommendations/{recommendation_id}/actions",
        json={"action": "accept", "client_request_id": "api-accept", "expected_version": 1},
        headers=headers,
    )
    stale = client.post(
        f"/api/v1/learning/recommendations/{recommendation_id}/actions",
        json={"action": "later", "client_request_id": "stale", "expected_version": 1, "snoozed_until": "2030-01-01T00:00:00Z"},
        headers=headers,
    )
    forbidden = client.get(
        f"/api/v1/learning/recommendations/{recommendation_id}", headers=other_headers
    )

    assert accepted.status_code == 200
    assert replayed.status_code == 200
    assert replayed.json()["data"]["replayed"] is True
    assert stale.status_code == 409
    assert forbidden.status_code == 404


def test_later_reopen_ignore_undo_and_system_withdraw_are_strict(client: TestClient):
    with SessionLocal() as db:
        user, _course, _path, recommendation = _recommendation(db)
        later = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationLaterAction(
                action="later",
                client_request_id="later-1",
                expected_version=1,
                snoozed_until=datetime.now(timezone.utc) + timedelta(days=1),
            ),
        )
        assert later["recommendation"]["status"] == "snoozed"
        reopened = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationReopenAction(
                action="reopen", client_request_id="reopen-1", expected_version=2
            ),
        )
        assert reopened["recommendation"]["status"] == "pending"
        ignored = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationIgnoreAction(
                action="ignore", client_request_id="ignore-1", expected_version=3
            ),
        )
        assert ignored["recommendation"]["status"] == "ignored"
        undone = apply_recommendation_action(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            action=RecommendationUndoAction(
                action="undo", client_request_id="undo-ignore-1", expected_version=4
            ),
        )
        assert undone["recommendation"]["status"] == "pending"
        result = withdraw_recommendation(
            db,
            user_id=user.id,
            recommendation_id=recommendation.id,
            withdrawal_reason_code="canonical_evidence_isolated",
            idempotency_key="withdraw-1",
        )
        db.commit()
        assert result["recommendation"]["status"] == "withdrawn"
        with pytest.raises(Exception):
            apply_recommendation_action(
                db,
                user_id=user.id,
                recommendation_id=recommendation.id,
                action=RecommendationAcceptAction(
                    action="accept", client_request_id="cannot-accept", expected_version=2
                ),
            )


def _add_feedback(db: Session, user_id: int, course_id: int) -> int:
    feedback = UserFeedback(
        user_id=user_id,
        course_id=course_id,
        difficulty_feedback="suitable",
        content_rating=5,
        usefulness_rating=5,
        feedback_text="反馈正文不应复制到 learning_event。",
    )
    db.add(feedback)
    db.flush()
    return feedback.id
