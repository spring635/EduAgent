"""Regression tests for the formal learning-feedback projection.

The service under test consumes immutable, eligible formal truth plus a
canonical grounding receipt.  It is deliberately tested with an in-process
formal-evidence verifier double and has no Provider dispatch path.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course, CourseTestItem, LearningPath
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    LearningEventTruthMapping,
    QuestionKnowledgePointMapping,
)
from app.models.profile import LearnerProfile
from app.models.task7 import LearningRecommendation, TutorGroundingReceipt, TutorRequest, TutorSession
from app.models.user import UserAccount
from app.services.learning_decision_service import record_observation


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _canonical_evidence(receipt: TutorGroundingReceipt) -> dict[str, object]:
    return {
        "evidence_type": "canonical_chunk",
        "grounding_receipt_id": receipt.id,
        "grounding_receipt_sha256": receipt.receipt_sha256,
        "chunk_id": "rag-formal-chunk",
        "chunk_version": "a" * 64,
        "content_sha256": "b" * 64,
    }


def _seed_formal_truth(db: Session) -> tuple[LearningEventTruth, LearningPath, dict[str, object]]:
    user = UserAccount(username="formal-feedback-user", password_hash="x", role="user", status="active")
    db.add(user)
    db.flush()
    course = Course(user_id=user.id, title="Formal RAG", domain="RAG", status="published")
    db.add(course)
    db.flush()
    profile = LearnerProfile(
        user_id=user.id,
        current_level="beginner",
        ability_scores={},
        weak_points=[],
        strong_points=[],
        learning_preference={},
        recommended_difficulty="beginner",
        profile_source="diagnosed",
    )
    path = LearningPath(
        user_id=user.id,
        course_id=course.id,
        path_nodes=[],
        next_recommendation="continue formal course",
    )
    db.add_all((profile, path))
    db.flush()
    tutor_session = TutorSession(user_id=user.id, course_id=course.id, title="Formal tutor")
    db.add(tutor_session)
    db.flush()
    request = TutorRequest(
        user_id=user.id,
        course_id=course.id,
        client_request_id="formal-feedback-grounding",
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
                    "knowledge_base_id": "formal-rag-kb",
                    "knowledge_base_version": "v1",
                    "chunk_id": "rag-formal-chunk",
                    "chunk_version": "a" * 64,
                    "content_sha256": "b" * 64,
                    "document_title": "Reviewed RAG Guide",
                    "heading": "Retrieval",
                    "excerpt": "Retrieve verified canonical chunks before generation.",
                    "source_label": "Reviewed RAG Guide",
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
        knowledge_key="retrieval",
        label="Retrieval",
        observed_value="wrong_answer",
        measurement_status="measured",
        evidence_refs=(evidence,),
        reason_code="formal_assessment_wrong_answer",
        idempotency_key="formal-source-observation",
        source="real_llm",
        execution_mode="live",
    )
    point = KnowledgePoint(
        namespace="rag",
        knowledge_key="retrieval",
        label="Retrieval",
        data_scope="formal",
        version=1,
        status="active",
    )
    item = CourseTestItem(
        course_id=course.id,
        question_type="single_choice",
        question="Which source should ground RAG generation?",
        options=[],
        answer="verified canonical chunks",
        explanation="",
        knowledge_tags=["retrieval"],
        difficulty="beginner",
        score=1,
    )
    db.add_all((point, item))
    db.flush()
    mapping = QuestionKnowledgePointMapping(
        course_id=course.id,
        course_test_item_id=item.id,
        knowledge_point_id=point.id,
        data_scope="formal",
        mapping_version=1,
        weight=1.0,
        question_sha256="d" * 64,
        reference_answer_sha256="e" * 64,
        scoring_rule_sha256="f" * 64,
        grading_mode="automatic_exact",
        review_status="approved",
        formal_gate_refs={"gate": "formal-learning-truth"},
    )
    db.add(mapping)
    db.flush()
    truth = LearningEventTruth(
        learning_event_id=source_event.id,
        user_id=user.id,
        course_id=course.id,
        data_scope="formal",
        execution_mode="real_provider",
        provider_role="generation",
        event_kind="assessment",
        occurred_at=datetime.now(UTC),
        stable_event_key="formal-feedback-truth-001",
        course_test_item_id=item.id,
        question_sha256="d" * 64,
        reference_answer_sha256="e" * 64,
        scoring_rule_sha256="f" * 64,
        grading_mode="automatic_exact",
        is_correct=False,
        qualification_status="eligible",
        eligibility_reason_code="formal_truth_verified",
        formal_gate_refs={"gate": "formal-learning-truth"},
    )
    db.add(truth)
    db.flush()
    db.add(LearningEventTruthMapping(learning_event_truth_id=truth.id, question_mapping_id=mapping.id))
    db.flush()
    return truth, path, evidence


def test_eligible_formal_truth_with_canonical_evidence_projects_recommendation(monkeypatch) -> None:
    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import project_formal_learning_truth

    db, engine = _db()
    try:
        truth, path, evidence = _seed_formal_truth(db)
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: kwargs["truth"].id == truth.id,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "has_active_formal_course_knowledge_binding",
            lambda _db, *, course_id: course_id == truth.course_id,
        )
        result = project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            evidence_refs=(evidence,),
            idempotency_key="formal-feedback-projection-001",
        )
        db.flush()

        recommendation = db.scalar(select(LearningRecommendation))
        profile = db.scalar(select(LearnerProfile))
        assert result["status"] == "projected"
        assert recommendation is not None
        assert recommendation.status == "pending"
        assert profile is not None and "Retrieval" in (profile.weak_points or [])
        assert path.next_recommendation == recommendation.action_payload["title"]
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_missing_canonical_evidence_stays_observation_only_without_projection(monkeypatch) -> None:
    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import project_formal_learning_truth

    db, engine = _db()
    try:
        truth, path, _evidence = _seed_formal_truth(db)
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: True,
        )
        result = project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            evidence_refs=(),
            idempotency_key="formal-feedback-no-canonical-001",
        )
        profile = db.scalar(select(LearnerProfile))
        assert result["status"] == "observation_only"
        assert db.scalar(select(LearningRecommendation)) is None
        assert profile is not None and profile.weak_points == []
        assert path.next_recommendation == "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_unsealed_or_mismatched_formal_gate_never_projects(monkeypatch) -> None:
    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import project_formal_learning_truth

    db, engine = _db()
    try:
        truth, path, evidence = _seed_formal_truth(db)
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: False,
        )
        result = project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            evidence_refs=(evidence,),
            idempotency_key="formal-feedback-gate-fail-001",
        )
        assert result["status"] == "observation_only"
        assert result["reason_code"] == "formal_gate_unverified"
        assert db.scalar(select(LearningRecommendation)) is None
        assert path.next_recommendation == "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_missing_active_formal_course_binding_stays_observation_only(monkeypatch) -> None:
    """A sealed truth cannot update a path after its course authority expires."""

    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import project_formal_learning_truth

    db, engine = _db()
    try:
        truth, path, evidence = _seed_formal_truth(db)
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: True,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "has_active_formal_course_knowledge_binding",
            lambda _db, *, course_id: False,
        )
        result = project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            evidence_refs=(evidence,),
            idempotency_key="formal-feedback-binding-missing-001",
        )
        assert result["status"] == "observation_only"
        assert result["reason_code"] == "course_knowledge_binding_unverified"
        assert db.scalar(select(LearningRecommendation)) is None
        assert path.next_recommendation == "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_controlled_seal_command_derives_persisted_evidence_then_projects(monkeypatch) -> None:
    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import (
        seal_and_project_formal_learning_truth,
    )

    db, engine = _db()
    try:
        truth, path, _evidence = _seed_formal_truth(db)
        captured: dict[str, object] = {}

        def record_gate(_db, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                id=73,
                gate="learning_event_truth",
                artifact_hash="a" * 64,
                session_id="formal-accept-test-001",
                status="PASS",
            )

        monkeypatch.setattr(
            formal_learning_projection_service,
            "record_formal_gate_artifact",
            record_gate,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: kwargs["truth"].id == truth.id,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "has_active_formal_course_knowledge_binding",
            lambda _db, *, course_id: course_id == truth.course_id,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "_truth_matches_sealed_provider_run",
            lambda _db, *, truth, formal_acceptance_run_id: (
                truth.id > 0 and formal_acceptance_run_id == 19
            ),
        )
        result = seal_and_project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            formal_acceptance_run_id=19,
            artifact_hash="a" * 64,
            session_id="formal-accept-test-001",
        )
        db.flush()

        assert result["status"] == "projected"
        assert captured["subject_type"] == "learning_event_truth"
        assert captured["subject_identity"] == {
            "course_id": truth.course_id,
            "learning_event_truth_id": truth.id,
        }
        assert truth.formal_gate_refs == {
            "artifacts": [
                {
                    "artifact_id": 73,
                    "artifact_hash": "a" * 64,
                    "gate": "learning_event_truth",
                    "session_id": "formal-accept-test-001",
                    "status": "PASS",
                }
            ]
        }
        assert path.next_recommendation != "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_controlled_projection_never_uses_caller_evidence_when_event_has_none(monkeypatch) -> None:
    from app.models.task7 import LearningEvent
    from app.services import formal_learning_projection_service
    from app.services.formal_learning_projection_service import (
        project_sealed_formal_learning_truth,
    )

    db, engine = _db()
    try:
        truth, path, _evidence = _seed_formal_truth(db)
        event = db.get(LearningEvent, truth.learning_event_id)
        assert event is not None
        event.evidence_payload = {}
        monkeypatch.setattr(
            formal_learning_projection_service,
            "assert_formal_learning_truth_authority",
            lambda _db, **kwargs: True,
        )
        monkeypatch.setattr(
            formal_learning_projection_service,
            "has_active_formal_course_knowledge_binding",
            lambda _db, *, course_id: course_id == truth.course_id,
        )
        result = project_sealed_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
        )
        assert result["status"] == "observation_only"
        assert result["reason_code"] == "canonical_evidence_missing"
        assert db.scalar(select(LearningRecommendation)) is None
        assert path.next_recommendation == "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_provider_acceptance_cannot_be_reserved_without_preflight_authorization(monkeypatch) -> None:
    """A synthetic zero-call acceptance run cannot become feedback authority."""

    from app.services.formal_evidence_service import (
        FormalEvidenceError,
        reserve_formal_provider_session,
    )

    db, engine = _db()
    try:
        _truth, _path, _evidence = _seed_formal_truth(db)
        db.commit()
        monkeypatch.setenv("EDUAGENT_BUILD_SHA", "d" * 40)
        with pytest.raises(FormalEvidenceError, match="preflight_authorization_id"):
            reserve_formal_provider_session(
                db,
                run_id="formal-feedback-provider-run-001",
                run_kind="provider_acceptance",
                candidate_sha="d" * 40,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-accept-feedback-001",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                budget_limit_cny_micros=0,
                logical_dispatch_limit=0,
                physical_dispatch_limit=0,
                ticket_secret="formal-feedback-provider-ticket-secret-32bytes",
            )
    finally:
        db.close()
        Base.metadata.drop_all(engine)
