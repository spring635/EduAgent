"""Deterministic feedback projection for the local competition demonstration.

This is deliberately separate from the formal projection path.  It accepts
only a persisted ``LearningEventTruth`` identity and derives every learner
facing field from server-owned demo records: the completed generation task,
the provisioned synthetic profile, verified mapping rows, and canonical
grounding receipts.  It has no Provider client, formal-gate dependency, or
caller-supplied recommendation text/citations/provider truth.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course, LearningPath
from app.models.generation import GenerationTask
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    LearningEventTruthMapping,
    QuestionKnowledgePointMapping,
)
from app.models.profile import LearnerProfile, ProfileUpdateLog
from app.models.task7 import (
    LearnerWeakPoint,
    LearningEvent,
    LearningRecommendation,
    TutorGroundingReceipt,
    TutorRequest,
    TutorSession,
)
from app.schemas.task7 import ReviewTaskPayload, TutorCitationPublic
from app.services.generation_source_service import generation_source_for_task
from app.services.learning_decision_service import create_recommendation, record_observation


COMPETITION_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_FIXTURE_VERSION = "competition-rag-v1"
COMPETITION_SERVER_EVENT_SOURCE = "competition_local_server"
COMPETITION_PROJECTION_KIND = "deterministic_evidence_projection"
_PROJECTION_REASON = "competition_local_deterministic_evidence_projection"


class CompetitionLearningProjectionRejected(RuntimeError):
    """Raised when a competition-local record cannot safely influence a learner."""


def project_competition_learning_truth(
    db: Session,
    *,
    learning_event_truth_id: int,
) -> dict[str, Any]:
    """Project one server-owned demo truth into a deterministic next step.

    The only input is an immutable database identifier.  In particular, the
    caller cannot inject feedback prose, citations, knowledge keys, provider
    status, or a formal-gate result.  A rejection is fail-closed and produces
    no recommendation or compatibility-projection change.
    """

    truth = db.get(LearningEventTruth, learning_event_truth_id)
    if truth is None:
        raise CompetitionLearningProjectionRejected("competition_projection_truth_not_found")
    _assert_demo_truth(truth)

    course = db.get(Course, truth.course_id)
    event = db.get(LearningEvent, truth.learning_event_id)
    _assert_event_ownership(truth=truth, course=course, event=event)
    assert course is not None
    assert event is not None

    profile = _competition_synthetic_profile(db, user_id=truth.user_id)
    task = _completed_real_generation_task(db, truth=truth, course=course)
    canonical_refs = _server_canonical_refs(db, truth=truth, event=event)
    citations = _canonical_citations(db, truth=truth, canonical_refs=canonical_refs)
    points = _verified_demo_points(db, truth=truth)
    if not points:
        raise CompetitionLearningProjectionRejected("competition_projection_mapping_unverified")

    observation_events = [
        record_observation(
            db,
            user_id=truth.user_id,
            course_id=truth.course_id,
            observation_type="test_result",
            knowledge_key=point.knowledge_key,
            label=point.label,
            observed_value="competition_verified_wrong_answer",
            measurement_status="measured",
            evidence_refs=canonical_refs,
            reason_code=_PROJECTION_REASON,
            idempotency_key=(
                f"competition-projection:truth:{truth.id}:point:{point.knowledge_key}"
            ),
            # The recommendation is deterministic, not a second Provider output.
            source=COMPETITION_PROJECTION_KIND,
            execution_mode="offline_rule",
            fallback_used=False,
        )
        for point in points
    ]
    payload = _deterministic_review_payload(
        truth=truth,
        points=points,
        citations=citations,
        observation_event_ids=tuple(event.id for event in observation_events),
    )
    recommendation = create_recommendation(
        db,
        user_id=truth.user_id,
        course_id=truth.course_id,
        payload=payload,
        evidence_refs=canonical_refs,
        reason_code=_PROJECTION_REASON,
        idempotency_key=f"competition-projection:truth:{truth.id}:recommendation",
        source=COMPETITION_PROJECTION_KIND,
        execution_mode="offline_rule",
        fallback_used=False,
    )
    _project_compatibility_views(
        db,
        profile=profile,
        course_id=truth.course_id,
        points=points,
        recommendation=recommendation,
        source_truth_id=truth.id,
    )
    return {
        "status": "projected",
        "projection_kind": COMPETITION_PROJECTION_KIND,
        "reason_code": _PROJECTION_REASON,
        "formal_gate": "NOT_VERIFIED",
        "data_scope": "demo",
        "learning_event_truth_id": truth.id,
        "generation_task_id": task.id,
        "recommendation_id": recommendation.id,
        "observation_event_ids": [event.id for event in observation_events],
    }


def _assert_demo_truth(truth: LearningEventTruth) -> None:
    if truth.data_scope != "demo":
        raise CompetitionLearningProjectionRejected("competition_projection_demo_scope_required")
    if (
        truth.execution_mode != "real_provider"
        or truth.provider_role != "generation"
        or truth.qualification_status != "eligible"
        or truth.event_kind != "assessment"
        or truth.is_correct is not False
    ):
        raise CompetitionLearningProjectionRejected("competition_projection_truth_ineligible")


def _assert_event_ownership(
    *,
    truth: LearningEventTruth,
    course: Course | None,
    event: LearningEvent | None,
) -> None:
    if (
        course is None
        or event is None
        or course.user_id != truth.user_id
        or event.user_id != truth.user_id
        or event.course_id != truth.course_id
    ):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_event_ownership_invalid"
        )
    if (
        event.event_type != "learning_observation"
        or event.source != COMPETITION_SERVER_EVENT_SOURCE
        or event.execution_mode != "real_provider"
        or event.fallback_used
    ):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_server_event_untrusted"
        )


def _competition_synthetic_profile(db: Session, *, user_id: int) -> LearnerProfile:
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    meta = (
        profile.learning_preference.get("_profile_meta")
        if profile is not None and isinstance(profile.learning_preference, Mapping)
        else None
    )
    if (
        profile is None
        or profile.profile_source != "seed"
        or not isinstance(meta, Mapping)
        or meta.get("fixture_family") != COMPETITION_FIXTURE_FAMILY
        or meta.get("fixture_version") != COMPETITION_FIXTURE_VERSION
        or meta.get("competition_synthetic_fixture") is not True
    ):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_synthetic_profile_required"
        )
    return profile


def _completed_real_generation_task(
    db: Session,
    *,
    truth: LearningEventTruth,
    course: Course,
) -> GenerationTask:
    task_id = course.generation_task_id
    task = db.get(GenerationTask, task_id) if isinstance(task_id, int) else None
    if (
        task is None
        or task.id != course.generation_task_id
        or task.user_id != truth.user_id
        or task.result_course_id != course.id
        or task.status != "completed"
        or int(task.provider_request_count or 0) <= 0
    ):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_generation_incomplete"
        )
    summary = generation_source_for_task(db, task)
    if (
        summary.get("content_source") != "real_llm"
        or summary.get("execution_mode") != "live"
        or summary.get("output_complete") is not True
        or summary.get("fallback_used") is True
        or summary.get("seed_involved") is True
        or summary.get("synthetic_trace") is True
    ):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_generation_not_real_llm"
        )
    return task


def _server_canonical_refs(
    db: Session,
    *,
    truth: LearningEventTruth,
    event: LearningEvent,
) -> tuple[dict[str, object], ...]:
    payload = event.evidence_payload
    raw_refs = payload.get("evidence_refs") if isinstance(payload, Mapping) else None
    if not isinstance(raw_refs, Sequence) or isinstance(raw_refs, (str, bytes)):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_canonical_evidence_invalid"
        )
    refs = tuple(dict(item) for item in raw_refs if isinstance(item, Mapping))
    if not refs or len(refs) != len(raw_refs) or len(refs) > 8:
        raise CompetitionLearningProjectionRejected(
            "competition_projection_canonical_evidence_invalid"
        )
    if any(ref.get("evidence_type") != "canonical_chunk" for ref in refs):
        raise CompetitionLearningProjectionRejected(
            "competition_projection_canonical_evidence_invalid"
        )
    # This validates receipt identity, user/course ownership and every declared
    # canonical identity before it is used to create a citation or observation.
    _canonical_citations(db, truth=truth, canonical_refs=refs)
    return refs


def _canonical_citations(
    db: Session,
    *,
    truth: LearningEventTruth,
    canonical_refs: Sequence[Mapping[str, object]],
) -> tuple[TutorCitationPublic, ...]:
    citations: list[TutorCitationPublic] = []
    seen: set[str] = set()
    for ref in canonical_refs:
        receipt_id = ref.get("grounding_receipt_id")
        receipt_hash = ref.get("grounding_receipt_sha256")
        if isinstance(receipt_id, bool) or not isinstance(receipt_id, int):
            _reject_canonical_evidence()
        if not _is_sha256(receipt_hash):
            _reject_canonical_evidence()
        receipt = db.scalar(
            select(TutorGroundingReceipt).where(
                TutorGroundingReceipt.id == receipt_id,
                TutorGroundingReceipt.receipt_sha256 == receipt_hash,
            )
        )
        if receipt is None:
            _reject_canonical_evidence()
        request = db.scalar(
            select(TutorRequest).where(
                TutorRequest.id == receipt.request_id,
                TutorRequest.user_id == truth.user_id,
                TutorRequest.course_id == truth.course_id,
                TutorRequest.status == "success",
            )
        )
        if request is None:
            _reject_canonical_evidence()
        session = db.scalar(
            select(TutorSession).where(
                TutorSession.id == request.session_id,
                TutorSession.user_id == truth.user_id,
                TutorSession.course_id == truth.course_id,
            )
        )
        if session is None:
            _reject_canonical_evidence()
        used_rows = (receipt.receipt_payload or {}).get("used_chunk_refs", [])
        if not isinstance(used_rows, Sequence) or isinstance(used_rows, (str, bytes)):
            _reject_canonical_evidence()
        used = next(
            (
                row
                for row in used_rows
                if isinstance(row, Mapping)
                and row.get("chunk_id") == ref.get("chunk_id")
                and row.get("chunk_version") == ref.get("chunk_version")
                and row.get("content_sha256") == ref.get("content_sha256")
            ),
            None,
        )
        if not isinstance(used, Mapping):
            _reject_canonical_evidence()
        required = (
            "knowledge_base_id",
            "knowledge_base_version",
            "chunk_id",
            "chunk_version",
            "content_sha256",
            "document_title",
            "heading",
            "excerpt",
            "source_label",
        )
        if any(not isinstance(used.get(key), str) or not str(used[key]).strip() for key in required):
            _reject_canonical_evidence()
        if (
            not _is_sha256(used.get("chunk_version"))
            or not _is_sha256(used.get("content_sha256"))
        ):
            _reject_canonical_evidence()
        citation_id = "cit_" + sha256(
            "\n".join(
                (
                    str(used["knowledge_base_id"]),
                    str(used["knowledge_base_version"]),
                    str(used["chunk_id"]),
                    str(used["chunk_version"]),
                )
            ).encode("utf-8")
        ).hexdigest()
        if citation_id in seen:
            continue
        seen.add(citation_id)
        citations.append(
            TutorCitationPublic(
                citation_id=citation_id,
                document_title=str(used["document_title"]),
                heading=str(used["heading"]),
                excerpt=str(used["excerpt"]),
                source_label=str(used["source_label"]),
                knowledge_base_version=str(used["knowledge_base_version"]),
            )
        )
    if not citations:
        _reject_canonical_evidence()
    return tuple(citations)


def _verified_demo_points(
    db: Session,
    *,
    truth: LearningEventTruth,
) -> tuple[KnowledgePoint, ...]:
    if truth.course_test_item_id is None:
        return ()
    rows = db.execute(
        select(KnowledgePoint, QuestionKnowledgePointMapping)
        .join(
            QuestionKnowledgePointMapping,
            QuestionKnowledgePointMapping.knowledge_point_id == KnowledgePoint.id,
        )
        .join(
            LearningEventTruthMapping,
            LearningEventTruthMapping.question_mapping_id == QuestionKnowledgePointMapping.id,
        )
        .where(
            LearningEventTruthMapping.learning_event_truth_id == truth.id,
            KnowledgePoint.data_scope == "demo",
            KnowledgePoint.status == "active",
            QuestionKnowledgePointMapping.course_id == truth.course_id,
            QuestionKnowledgePointMapping.data_scope == "demo",
            QuestionKnowledgePointMapping.review_status == "approved",
        )
        .order_by(KnowledgePoint.knowledge_key, KnowledgePoint.id)
    ).all()
    points: dict[str, KnowledgePoint] = {}
    for point, mapping in rows:
        if mapping.course_test_item_id != truth.course_test_item_id:
            continue
        if truth.question_sha256 and mapping.question_sha256 != truth.question_sha256:
            continue
        if (
            truth.reference_answer_sha256
            and mapping.reference_answer_sha256 != truth.reference_answer_sha256
        ):
            continue
        if truth.scoring_rule_sha256 and mapping.scoring_rule_sha256 != truth.scoring_rule_sha256:
            continue
        points[point.knowledge_key] = point
    return tuple(points[key] for key in sorted(points))


def _deterministic_review_payload(
    *,
    truth: LearningEventTruth,
    points: Sequence[KnowledgePoint],
    citations: Sequence[TutorCitationPublic],
    observation_event_ids: tuple[int, ...],
) -> ReviewTaskPayload:
    labels = "、".join(point.label for point in points[:3])
    return ReviewTaskPayload(
        recommendation_type="review_task",
        title=f"基于已验证证据复习：{labels}",
        target_knowledge_keys=tuple(point.knowledge_key for point in points),
        learning_objectives=tuple(
            f"复习已验证资料中的 {point.label}" for point in points[:5]
        ),
        estimated_minutes=min(15 * len(points), 60),
        source_event_ids=observation_event_ids,
        citations=tuple(citations),
        completion_rule={"rule_type": "manual_confirm"},
        review_scope="competition_local_deterministic_evidence_projection",
        resource_refs=tuple(f"canonical:{citation.citation_id}" for citation in citations),
        review_steps=(
            "阅读已验证的 canonical 来源。",
            "用自己的话复述核心概念后再继续。",
        ),
    )


def _project_compatibility_views(
    db: Session,
    *,
    profile: LearnerProfile,
    course_id: int,
    points: Sequence[KnowledgePoint],
    recommendation: LearningRecommendation,
    source_truth_id: int,
) -> None:
    keys = {point.knowledge_key for point in points}
    rows = db.scalars(
        select(LearnerWeakPoint).where(
            LearnerWeakPoint.user_id == profile.user_id,
            LearnerWeakPoint.course_id == course_id,
            LearnerWeakPoint.knowledge_key.in_(keys),
        )
    ).all()
    for row in rows:
        if row.status != "active":
            row.status = "active"
            row.version += 1

    before = _profile_snapshot(profile)
    active_rows = db.scalars(
        select(LearnerWeakPoint)
        .where(
            LearnerWeakPoint.user_id == profile.user_id,
            LearnerWeakPoint.status == "active",
        )
        .order_by(LearnerWeakPoint.knowledge_key, LearnerWeakPoint.id)
    ).all()
    profile.weak_points = [row.label for row in active_rows[:8]]
    after = _profile_snapshot(profile)
    if before != after:
        db.add(
            ProfileUpdateLog(
                user_id=profile.user_id,
                profile_id=profile.id,
                before_snapshot=before,
                after_snapshot=after,
                update_reason=(
                    f"{_PROJECTION_REASON}:truth:{source_truth_id}"
                ),
            )
        )

    path = db.scalar(
        select(LearningPath)
        .where(
            LearningPath.user_id == profile.user_id,
            LearningPath.course_id == course_id,
        )
        .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
    )
    if path is not None:
        path.next_recommendation = str(
            (recommendation.action_payload or {}).get("title") or ""
        ) or None


def _profile_snapshot(profile: LearnerProfile) -> dict[str, object]:
    return {
        "id": profile.id,
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores or {},
        "weak_points": profile.weak_points or [],
        "strong_points": profile.strong_points or [],
        "recommended_difficulty": profile.recommended_difficulty,
        "profile_source": profile.profile_source,
    }


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _reject_canonical_evidence() -> None:
    raise CompetitionLearningProjectionRejected(
        "competition_projection_canonical_evidence_invalid"
    )
