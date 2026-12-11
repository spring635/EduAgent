"""Contracts for the server-owned competition-local feedback projection.

These tests use only an in-memory SQLite database.  The projection must never
dispatch to a Provider or treat the synthetic competition fixture as a formal
acceptance signal.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course, CourseTestItem, LearningPath
from app.models.generation import GenerationTask
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    LearningEventTruthMapping,
    QuestionKnowledgePointMapping,
)
from app.models.profile import LearnerProfile, ProfileUpdateLog
from app.models.task7 import LearningEvent, LearningRecommendation, TutorGroundingReceipt, TutorRequest, TutorSession
from app.models.user import UserAccount
from app.services.generation_source_service import (
    REQUIRED_LLM_STAGES,
    build_generation_source_summary,
)
from app.services.learning_decision_service import record_observation


COMPETITION_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_FIXTURE_VERSION = "competition-rag-v1"


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _real_source_summary(*, fallback_used: bool = False) -> dict[str, object]:
    return build_generation_source_summary(
        stage_records=(
            {
                "stage_code": stage,
                "source": "llm",
                "execution_mode": "live",
                "provider": "openai_compatible",
                "model": "competition-model",
                "attempt_count": 1,
                "final_attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "fallback_used": fallback_used and stage == "review",
                "fallback_reason": "test_fallback" if fallback_used and stage == "review" else None,
                "output_complete": True,
                "contributes_to_result": True,
            }
            for stage in REQUIRED_LLM_STAGES
        ),
        profile_source="seed",
        current_stage="completed",
        execution_mode="live",
        output_complete=True,
    )


def _canonical_evidence(receipt: TutorGroundingReceipt) -> dict[str, object]:
    return {
        "evidence_type": "canonical_chunk",
        "grounding_receipt_id": receipt.id,
        "grounding_receipt_sha256": receipt.receipt_sha256,
        "chunk_id": "competition-rag-chunk-001",
        "chunk_version": "a" * 64,
        "content_sha256": "b" * 64,
    }


def _seed_projection_input(
    db: Session,
    *,
    task_fallback_used: bool = False,
    synthetic_profile: bool = True,
) -> tuple[LearningEventTruth, LearningPath, dict[str, object]]:
    user = UserAccount(
        username="competition-learning-projection-user",
        password_hash="x",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    profile = LearnerProfile(
        user_id=user.id,
        current_level="beginner",
        ability_scores={},
        weak_points=[],
        strong_points=[],
        learning_preference=(
            {
                "_profile_meta": {
                    "fixture_family": COMPETITION_FIXTURE_FAMILY,
                    "fixture_version": COMPETITION_FIXTURE_VERSION,
                    "competition_synthetic_fixture": True,
                }
            }
            if synthetic_profile
            else {}
        ),
        recommended_difficulty="beginner",
        profile_source="seed" if synthetic_profile else "questionnaire",
    )
    task = GenerationTask(
        user_id=user.id,
        status="completed",
        current_stage="completed",
        generation_options={"_task_meta": _real_source_summary(fallback_used=task_fallback_used)},
        provider_request_count=len(REQUIRED_LLM_STAGES),
        model_repair_count=0,
    )
    db.add_all((profile, task))
    db.flush()
    course = Course(
        user_id=user.id,
        generation_task_id=task.id,
        title="Competition RAG Course",
        domain="RAG",
        status="published",
    )
    db.add(course)
    db.flush()
    path = LearningPath(
        user_id=user.id,
        course_id=course.id,
        path_nodes=[],
        next_recommendation="continue course",
    )
    db.add(path)
    db.flush()
    task.result_course_id = course.id

    tutor_session = TutorSession(user_id=user.id, course_id=course.id, title="Competition")
    db.add(tutor_session)
    db.flush()
    request = TutorRequest(
        user_id=user.id,
        course_id=course.id,
        client_request_id="competition-projection-grounding",
        session_id=tutor_session.id,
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
                    "knowledge_base_id": "eduagent-competition-rag-demo",
                    "knowledge_base_version": COMPETITION_FIXTURE_VERSION,
                    "chunk_id": "competition-rag-chunk-001",
                    "chunk_version": "a" * 64,
                    "content_sha256": "b" * 64,
                    "document_title": "RAG Foundation",
                    "heading": "Canonical citations",
                    "excerpt": "Use verified canonical chunks for a RAG answer.",
                    "source_label": "Competition RAG Guide",
                }
            ]
        },
    )
    db.add(receipt)
    db.flush()
    evidence = _canonical_evidence(receipt)
    source_event = record_observation(
        db,
        user_id=user.id,
        course_id=course.id,
        observation_type="test_result",
        knowledge_key="canonical_citation",
        label="Canonical citation",
        observed_value="wrong_answer",
        measurement_status="measured",
        evidence_refs=(evidence,),
        reason_code="competition_local_server_feedback",
        idempotency_key="competition-projection-source-event",
        source="competition_local_server",
        execution_mode="real_provider",
        fallback_used=False,
    )
    point = KnowledgePoint(
        namespace="rag",
        knowledge_key="canonical_citation",
        label="Canonical citation",
        data_scope="demo",
        version=1,
        status="active",
    )
    item = CourseTestItem(
        course_id=course.id,
        question_type="single_choice",
        question="Which evidence may support a RAG answer?",
        options=[],
        answer="verified canonical chunks",
        explanation="",
        knowledge_tags=["canonical_citation"],
        difficulty="beginner",
        score=1,
    )
    db.add_all((point, item))
    db.flush()
    mapping = QuestionKnowledgePointMapping(
        course_id=course.id,
        course_test_item_id=item.id,
        knowledge_point_id=point.id,
        data_scope="demo",
        mapping_version=1,
        weight=1.0,
        question_sha256="d" * 64,
        reference_answer_sha256="e" * 64,
        scoring_rule_sha256="f" * 64,
        grading_mode="automatic_exact",
        review_status="approved",
    )
    db.add(mapping)
    db.flush()
    truth = LearningEventTruth(
        learning_event_id=source_event.id,
        user_id=user.id,
        course_id=course.id,
        data_scope="demo",
        execution_mode="real_provider",
        provider_role="generation",
        event_kind="assessment",
        occurred_at=datetime.now(UTC),
        stable_event_key="competition-projection-truth-001",
        course_test_item_id=item.id,
        question_sha256="d" * 64,
        reference_answer_sha256="e" * 64,
        scoring_rule_sha256="f" * 64,
        grading_mode="automatic_exact",
        is_correct=False,
        qualification_status="eligible",
        eligibility_reason_code="competition_server_feedback_verified",
    )
    db.add(truth)
    db.flush()
    db.add(LearningEventTruthMapping(learning_event_truth_id=truth.id, question_mapping_id=mapping.id))
    db.flush()
    return truth, path, evidence


def test_server_owned_demo_truth_projects_deterministic_recommendation() -> None:
    from app.services.competition_learning_projection_service import (
        project_competition_learning_truth,
    )

    db, engine = _db()
    try:
        truth, path, _evidence = _seed_projection_input(db)

        result = project_competition_learning_truth(
            db,
            learning_event_truth_id=truth.id,
        )
        db.flush()

        recommendation = db.scalar(select(LearningRecommendation))
        profile = db.scalar(select(LearnerProfile))
        assert result["status"] == "projected"
        assert result["projection_kind"] == "deterministic_evidence_projection"
        assert result["formal_gate"] == "NOT_VERIFIED"
        assert recommendation is not None
        assert recommendation.status == "pending"
        assert recommendation.action_payload["recommendation_type"] == "review_task"
        assert recommendation.action_payload["citations"][0]["document_title"] == "RAG Foundation"
        assert profile is not None and profile.weak_points == ["Canonical citation"]
        assert path.next_recommendation == recommendation.action_payload["title"]
        assert db.scalar(select(func.count()).select_from(ProfileUpdateLog)) == 1
        assert "deterministic_evidence_projection" in str(
            db.scalar(select(ProfileUpdateLog)).update_reason
        )
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_projection_is_idempotent_and_never_accepts_caller_recommendation_text() -> None:
    from app.services.competition_learning_projection_service import (
        project_competition_learning_truth,
    )

    db, engine = _db()
    try:
        truth, _path, _evidence = _seed_projection_input(db)

        first = project_competition_learning_truth(db, learning_event_truth_id=truth.id)
        second = project_competition_learning_truth(db, learning_event_truth_id=truth.id)
        db.flush()

        assert first["recommendation_id"] == second["recommendation_id"]
        assert db.scalar(select(func.count()).select_from(LearningRecommendation)) == 1
        events = list(db.scalars(select(LearningEvent).order_by(LearningEvent.id)))
        assert all("caller recommendation" not in str(event.event_payload) for event in events)
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("non_demo", "competition_projection_demo_scope_required"),
        ("fallback", "competition_projection_generation_not_real_llm"),
        ("non_synthetic", "competition_projection_synthetic_profile_required"),
        ("fake_citation", "competition_projection_canonical_evidence_invalid"),
        ("cross_user", "competition_projection_event_ownership_invalid"),
    ],
)
def test_projection_rejects_untrusted_or_cross_scope_inputs(
    mutation: str,
    reason: str,
) -> None:
    from app.services.competition_learning_projection_service import (
        CompetitionLearningProjectionRejected,
        project_competition_learning_truth,
    )

    db, engine = _db()
    try:
        truth, _path, _evidence = _seed_projection_input(
            db,
            task_fallback_used=mutation == "fallback",
            synthetic_profile=mutation != "non_synthetic",
        )
        source_event = db.get(LearningEvent, truth.learning_event_id)
        assert source_event is not None
        if mutation == "non_demo":
            truth.data_scope = "formal"
        elif mutation == "fake_citation":
            source_event.evidence_payload = {
                "evidence_refs": [
                    {
                        **source_event.evidence_payload["evidence_refs"][0],
                        "content_sha256": "0" * 64,
                    }
                ]
            }
        elif mutation == "cross_user":
            other = UserAccount(
                username="competition-cross-user",
                password_hash="x",
                role="user",
                status="active",
            )
            db.add(other)
            db.flush()
            source_event.user_id = other.id
        db.flush()

        with pytest.raises(CompetitionLearningProjectionRejected, match=reason):
            project_competition_learning_truth(db, learning_event_truth_id=truth.id)
        assert db.scalar(select(func.count()).select_from(LearningRecommendation)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)
