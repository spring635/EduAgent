"""Append-only learning-decision truth and compatibility projections.

Task7 deliberately keeps the event stream as the truth.  ``LearnerProfile`` and
``LearningPath`` remain compatibility read models for the existing product and
are rebuilt only after an explicit recommendation action that permits it.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from app.core.exceptions import AppException
from app.models.course import (
    LearningPath,
    LearningRecord,
    PracticeSubmission,
    TestSubmission,
    UserFeedback,
)
from app.models.profile import LearnerProfile, ProfileUpdateLog
from app.models.task7 import (
    LearnerWeakPoint,
    LearningEvent,
    LearningRecommendation,
    RecommendationActionRequest,
    TutorGroundingReceipt,
    TutorMessage,
    TutorRequest,
)
from app.schemas.task7 import (
    LearningEvidenceRef,
    RecommendationActionPayload,
    RecommendationCompleteAction,
    RecommendationUserAction,
    TASK7_LEARNING_EVENT_CONTRACT_VERSION,
    validate_task7_event_payload,
)
from app.services.wrong_item_storage_adapter import wrong_items_or_empty


_EVENT_BASELINE_PROFILE = "projection_baseline_user_profile"
_EVENT_BASELINE_PATH = "projection_baseline_course_path"
_EVENT_OBSERVATION = "learning_observation"
_EVENT_RECOMMENDATION_CREATED = "recommendation_created"
_ACTION_EVENT_TYPES = {
    "accept": "recommendation_accepted",
    "ignore": "recommendation_ignored",
    "later": "recommendation_snoozed",
    "reopen": "recommendation_reopened",
    "complete": "recommendation_completed",
    "undo": "recommendation_undone",
}
_ACTION_TRANSITIONS: dict[str, dict[str, str]] = {
    "pending": {"accept": "accepted", "ignore": "ignored", "later": "snoozed"},
    "snoozed": {"reopen": "pending", "accept": "accepted", "ignore": "ignored", "undo": "pending"},
    "accepted": {"complete": "completed", "undo": "pending"},
    "ignored": {"undo": "pending"},
    "completed": {"undo": "accepted"},
}
_FORBIDDEN_TEXT_KEYS = {
    "answer",
    "answers",
    "citation_excerpt",
    "content",
    "excerpt",
    "feedback_text",
    "question",
    "reference_answer",
    "submission_text",
    "user_message",
}


def record_legacy_signal(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    event_type: str,
    signals: dict[str, Any],
) -> dict[str, Any]:
    """Bridge old learning writes into the unified append-only event stream.

    It intentionally does *not* change profile or path projections.  Old
    endpoints may continue to persist their source records, but those records
    now become observations/candidates until a learner explicitly accepts a
    recommendation with canonical evidence.
    """

    ensure_projection_baselines(db, user_id=user_id, course_id=course_id)
    evidence_refs = _legacy_evidence_refs(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=event_type,
        signals=signals,
    )
    if not evidence_refs:
        # Legacy sources without an identity cannot become a Task7 truth event.
        return {"event_ids": [], "recommendation_id": None, "status": "unverified"}

    knowledge_points = _legacy_knowledge_points(event_type=event_type, signals=signals)
    observation_type = {
        "learning_progress": "progress",
        "test_submission": "test_result",
        "practice_submission": "practice_result",
    }.get(event_type, event_type)
    event_ids: list[int] = []
    for knowledge_key, label, observed_value in knowledge_points:
        event = record_observation(
            db,
            user_id=user_id,
            course_id=course_id,
            observation_type=observation_type,
            knowledge_key=knowledge_key,
            label=label,
            observed_value=observed_value,
            measurement_status="measured",
            evidence_refs=evidence_refs,
            reason_code=f"legacy_{event_type}_recorded",
            idempotency_key=(
                f"legacy:{event_type}:{user_id}:{course_id}:"
                f"{_source_identity(signals)}:{knowledge_key}"
            ),
        )
        event_ids.append(event.id)

    # A recommendation must have canonical evidence.  Legacy progress, test,
    # practice and feedback records commonly do not, so this branch refuses to
    # invent instructional content or citations.
    return {
        "event_ids": event_ids,
        "recommendation_id": None,
        "status": "observed_no_canonical_recommendation",
    }


def ensure_projection_baselines(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
) -> None:
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    if profile is None:
        # Missing data is explicit; no learner segment or difficulty is assumed.
        profile = LearnerProfile(
            user_id=user_id,
            current_level="unknown",
            ability_scores={},
            weak_points=[],
            strong_points=[],
            learning_preference={},
            recommended_difficulty="unknown",
            profile_source="unknown",
        )
        db.add(profile)
        db.flush()

    _append_event(
        db,
        user_id=user_id,
        course_id=None,
        event_type=_EVENT_BASELINE_PROFILE,
        idempotency_key=f"baseline:user:{user_id}",
        reason="task7_projection_baseline",
        evidence_payload={},
        event_payload={
            "scope": "user_profile",
            "history_complete": False,
            "profile_id": profile.id,
            "profile_snapshot": _profile_snapshot(profile),
            "snapshot_sha256": _snapshot_sha256(_profile_snapshot(profile)),
        },
        source="unknown",
        execution_mode="live",
    )
    if course_id is None:
        return

    path = _course_path(db, user_id=user_id, course_id=course_id)
    path_snapshot = {
        "course_id": course_id,
        "learning_path_id": path.id if path else None,
        "next_recommendation": path.next_recommendation if path else None,
    }
    _append_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=_EVENT_BASELINE_PATH,
        idempotency_key=f"baseline:user:{user_id}:course:{course_id}",
        reason="task7_projection_baseline",
        evidence_payload={},
        event_payload={
            "scope": "course_path",
            "history_complete": False,
            **path_snapshot,
            "snapshot_sha256": _snapshot_sha256(path_snapshot),
        },
        source="unknown",
        execution_mode="live",
    )


def record_observation(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    observation_type: str,
    knowledge_key: str,
    label: str,
    observed_value: str | int | float | bool,
    measurement_status: str,
    evidence_refs: Iterable[LearningEvidenceRef | dict[str, Any]],
    reason_code: str,
    idempotency_key: str,
    source: str = "unknown",
    execution_mode: str = "live",
    fallback_used: bool = False,
) -> LearningEvent:
    """Persist one verified observation and its course-scoped weak-point view."""

    ensure_projection_baselines(db, user_id=user_id, course_id=course_id)
    refs = _normalise_and_verify_evidence(
        db,
        user_id=user_id,
        course_id=course_id,
        evidence_refs=evidence_refs,
    )
    if measurement_status == "model_suggested" and not any(
        ref["evidence_type"] == "tutor_interaction" for ref in refs
    ):
        raise AppException(code=400, message="model suggested observation requires tutor receipt")
    event = _append_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=_EVENT_OBSERVATION,
        idempotency_key=idempotency_key,
        reason=reason_code,
        evidence_payload={"evidence_refs": refs},
        event_payload={
            "observation_type": observation_type,
            "knowledge_key": knowledge_key,
            "label": label,
            "observed_value": observed_value,
            "measurement_status": measurement_status,
            "reason_code": reason_code,
        },
        source=source,
        execution_mode=execution_mode,
        fallback_used=fallback_used,
    )
    weak_point = db.scalar(
        select(LearnerWeakPoint).where(
            LearnerWeakPoint.user_id == user_id,
            LearnerWeakPoint.course_id == course_id,
            LearnerWeakPoint.knowledge_key == knowledge_key,
        )
    )
    if weak_point is None:
        weak_point = LearnerWeakPoint(
            user_id=user_id,
            course_id=course_id,
            knowledge_key=knowledge_key,
            label=label,
            status="observed",
            measurement_status=measurement_status,
            observation_count=1,
            first_event_id=event.id,
            latest_event_id=event.id,
        )
        db.add(weak_point)
    else:
        weak_point.label = label
        weak_point.measurement_status = measurement_status
        weak_point.observation_count += 1
        weak_point.latest_event_id = event.id
        weak_point.version += 1
    db.flush()
    return event


def record_tutor_interaction(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    session_id: int,
    request_id: int,
    user_message_id: int | None,
    assistant_message_id: int | None,
    terminal_status: str,
    knowledge_status: str,
    chapter_id: str | None,
    slide_no: int | None,
    grounding_receipt_id: int,
    grounding_receipt_sha256: str,
    recommendation_ids: Iterable[int] = (),
    source: str = "unknown",
    execution_mode: str = "live",
    fallback_used: bool = False,
) -> LearningEvent:
    """Persist a privacy-safe Tutor interaction identity, never its prose."""

    ensure_projection_baselines(db, user_id=user_id, course_id=course_id)
    receipt = _receipt_by_hash(
        db,
        receipt_id=grounding_receipt_id,
        receipt_sha256=grounding_receipt_sha256,
    )
    _assert_receipt_owns_course(db, receipt=receipt, user_id=user_id, course_id=course_id)
    recommendation_ids_tuple = tuple(dict.fromkeys(int(item) for item in recommendation_ids))
    return _append_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="tutor_interaction",
        idempotency_key=f"tutor_interaction:{request_id}",
        reason="tutor_terminal_interaction",
        evidence_payload={
            "grounding_receipt_id": grounding_receipt_id,
            "grounding_receipt_sha256": grounding_receipt_sha256,
        },
        event_payload={
            "session_id": session_id,
            "request_id": request_id,
            "user_message_id": user_message_id,
            "assistant_message_id": assistant_message_id,
            "terminal_status": terminal_status,
            "knowledge_status": knowledge_status,
            "chapter_id": chapter_id,
            "slide_no": slide_no,
            "grounding_receipt_id": grounding_receipt_id,
            "grounding_receipt_sha256": grounding_receipt_sha256,
            "recommendation_ids": list(recommendation_ids_tuple),
        },
        source=source,
        execution_mode=execution_mode,
        fallback_used=fallback_used,
        tutor_session_id=session_id,
        tutor_message_id=assistant_message_id,
    )


def create_recommendation(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    payload: RecommendationActionPayload,
    evidence_refs: Iterable[LearningEvidenceRef | dict[str, Any]],
    reason_code: str,
    idempotency_key: str,
    source: str = "unknown",
    execution_mode: str = "live",
    fallback_used: bool = False,
) -> LearningRecommendation:
    """Create a pending recommendation only when its canonical evidence verifies."""

    ensure_projection_baselines(db, user_id=user_id, course_id=course_id)
    refs = _normalise_and_verify_evidence(
        db,
        user_id=user_id,
        course_id=course_id,
        evidence_refs=evidence_refs,
    )
    if not any(ref["evidence_type"] == "canonical_chunk" for ref in refs):
        raise AppException(code=400, message="recommendation requires canonical evidence")
    _assert_recommendation_citations_match_canonical_evidence(
        db,
        payload=payload,
        evidence_refs=refs,
    )
    source_events = db.scalars(
        select(LearningEvent).where(
            LearningEvent.id.in_(payload.source_event_ids),
            LearningEvent.user_id == user_id,
            LearningEvent.course_id == course_id,
        )
    ).all()
    if len(source_events) != len(payload.source_event_ids):
        raise AppException(code=400, message="recommendation source events are not owned")
    if payload.recommendation_type == "retry_assessment_recommendation" and payload.course_id != course_id:
        raise AppException(code=400, message="recommendation course does not match")

    existing = _existing_event(
        db,
        user_id=user_id,
        event_type=_EVENT_RECOMMENDATION_CREATED,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        recommendation = db.scalar(
            select(LearningRecommendation).where(
                LearningRecommendation.source_event_id == existing.id
            )
        )
        if recommendation is not None:
            return recommendation

    event = _append_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=_EVENT_RECOMMENDATION_CREATED,
        idempotency_key=idempotency_key,
        reason=reason_code,
        evidence_payload={"evidence_refs": refs},
        event_payload={
            "decision_type": "recommend",
            "candidate_knowledge_keys": list(payload.target_knowledge_keys),
            "recommendation_type": payload.recommendation_type,
            "reason_code": reason_code,
            "source_event_ids": list(payload.source_event_ids),
        },
        source=source,
        execution_mode=execution_mode,
        fallback_used=fallback_used,
    )
    recommendation = LearningRecommendation(
        user_id=user_id,
        course_id=course_id,
        recommendation_type=payload.recommendation_type,
        status="pending",
        reason=reason_code,
        source_event_id=event.id,
        evidence_payload={"evidence_refs": refs},
        action_payload=payload.model_dump(mode="json"),
    )
    db.add(recommendation)
    db.flush()
    return recommendation


def apply_recommendation_action(
    db: Session,
    *,
    user_id: int,
    recommendation_id: int,
    action: RecommendationUserAction,
) -> dict[str, Any]:
    """Apply a strict action transition and append its compensating event if needed."""

    recommendation = db.scalar(
        select(LearningRecommendation).where(
            LearningRecommendation.id == recommendation_id,
            LearningRecommendation.user_id == user_id,
        )
    )
    if recommendation is None:
        raise AppException(code=404, message="recommendation not found")

    existing_request = db.scalar(
        select(RecommendationActionRequest).where(
            RecommendationActionRequest.user_id == user_id,
            RecommendationActionRequest.recommendation_id == recommendation_id,
            RecommendationActionRequest.client_request_id == action.client_request_id,
        )
    )
    if existing_request is not None:
        if (
            existing_request.action != action.action
            or existing_request.expected_version != action.expected_version
        ):
            raise AppException(code=409, message="idempotency key was reused")
        return _action_result(db, recommendation=recommendation, action_request=existing_request, replayed=True)

    if recommendation.version != action.expected_version:
        raise AppException(code=409, message="recommendation version conflict")
    target_status = _ACTION_TRANSITIONS.get(recommendation.status, {}).get(action.action)
    if target_status is None:
        raise AppException(code=409, message="recommendation action is invalid for current status")
    if action.action == "later" and action.snoozed_until <= _now():
        raise AppException(code=400, message="snoozed_until must be in the future")
    action_request = RecommendationActionRequest(
        user_id=user_id,
        recommendation_id=recommendation_id,
        client_request_id=action.client_request_id,
        action=action.action,
        expected_version=action.expected_version,
        status="running",
    )
    try:
        with db.begin_nested():
            db.add(action_request)
            db.flush()
    except IntegrityError:
        existing_request = db.scalar(
            select(RecommendationActionRequest).where(
                RecommendationActionRequest.user_id == user_id,
                RecommendationActionRequest.recommendation_id == recommendation_id,
                RecommendationActionRequest.client_request_id == action.client_request_id,
            )
        )
        if existing_request is None:
            raise
        return _action_result(db, recommendation=recommendation, action_request=existing_request, replayed=True)

    previous_status = recommendation.status
    resolved_knowledge_keys: list[str] = []
    if isinstance(action, RecommendationCompleteAction):
        resolved_knowledge_keys = _completion_result(
            db,
            recommendation=recommendation,
            evidence_refs=action.evidence_refs,
        )
    previous_event = _latest_action_event(db, recommendation_id=recommendation.id)
    event = _append_event(
        db,
        user_id=user_id,
        course_id=recommendation.course_id,
        event_type=_ACTION_EVENT_TYPES[action.action],
        idempotency_key=f"action:{recommendation.id}:{action.client_request_id}",
        reason=action.reason or f"user_{action.action}",
        evidence_payload=(
            {"evidence_refs": _normalise_and_verify_evidence(
                db,
                user_id=user_id,
                course_id=recommendation.course_id,
                evidence_refs=action.evidence_refs,
            )}
            if isinstance(action, RecommendationCompleteAction)
            else {}
        ),
        event_payload={
            "recommendation_id": recommendation.id,
            "action": action.action,
            "from_status": previous_status,
            "to_status": target_status,
            "expected_version": action.expected_version,
            "resulting_version": recommendation.version + 1,
            "action_request_id": action_request.id,
            "snoozed_until": (
                action.snoozed_until.isoformat() if action.action == "later" else None
            ),
            "resolved_knowledge_keys": resolved_knowledge_keys,
            "compensates_event_id": previous_event.id if action.action == "undo" and previous_event else None,
        },
        source="unknown",
        execution_mode="live",
        action_request_id=action_request.id,
        source_event_id=recommendation.source_event_id,
    )
    _transition_recommendation(
        recommendation,
        action=action.action,
        target_status=target_status,
        snoozed_until=(action.snoozed_until if action.action == "later" else None),
    )
    _project_weak_points(
        db,
        recommendation=recommendation,
        action=action.action,
        event=event,
        resolved_knowledge_keys=resolved_knowledge_keys,
    )
    if action.action in {"accept", "complete", "undo"}:
        _rebuild_compatibility_projections(
            db,
            user_id=user_id,
            course_id=recommendation.course_id,
            source_event_id=event.id,
        )
    action_request.status = "completed"
    action_request.resulting_version = recommendation.version
    action_request.primary_event_id = event.id
    action_request.derived_event_ids = []
    action_request.http_status = 200
    action_request.completed_at = _now()
    db.flush()
    return _action_result(db, recommendation=recommendation, action_request=action_request, replayed=False)


def withdraw_recommendation(
    db: Session,
    *,
    user_id: int,
    recommendation_id: int,
    withdrawal_reason_code: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """System-only withdrawal for an invalidated source resource or evidence."""

    recommendation = db.scalar(
        select(LearningRecommendation).where(
            LearningRecommendation.id == recommendation_id,
            LearningRecommendation.user_id == user_id,
        )
    )
    if recommendation is None:
        raise AppException(code=404, message="recommendation not found")
    existing = _existing_event(
        db,
        user_id=user_id,
        event_type="recommendation_withdrawn",
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        return {"primary_event_id": existing.id, "recommendation": _recommendation_view(recommendation)}
    if recommendation.status not in {"pending", "snoozed"}:
        raise AppException(code=409, message="recommendation cannot be withdrawn")
    event = _append_event(
        db,
        user_id=user_id,
        course_id=recommendation.course_id,
        event_type="recommendation_withdrawn",
        idempotency_key=idempotency_key,
        reason=withdrawal_reason_code,
        evidence_payload={},
        event_payload={
            "recommendation_id": recommendation.id,
            "action": "system_withdraw",
            "from_status": recommendation.status,
            "to_status": "withdrawn",
            "withdrawal_reason_code": withdrawal_reason_code,
        },
        source="unknown",
        execution_mode="live",
        source_event_id=recommendation.source_event_id,
    )
    recommendation.status = "withdrawn"
    recommendation.version += 1
    recommendation.snoozed_until = None
    db.flush()
    return {"primary_event_id": event.id, "recommendation": _recommendation_view(recommendation)}


def list_recommendations(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    status: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    conditions = [LearningRecommendation.user_id == user_id]
    if course_id is not None:
        conditions.append(LearningRecommendation.course_id == course_id)
    if status is not None:
        conditions.append(LearningRecommendation.status == status)
    rows = db.scalars(
        select(LearningRecommendation)
        .where(*conditions)
        .order_by(LearningRecommendation.updated_at.desc(), LearningRecommendation.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = db.scalar(
        select(func.count()).select_from(LearningRecommendation).where(*conditions)
    )
    return {
        "items": [_recommendation_view(item) for item in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
    }


def list_weak_points(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    status: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Return only the current user's course-scoped weak-point projection."""

    conditions = [LearnerWeakPoint.user_id == user_id]
    if course_id is not None:
        conditions.append(LearnerWeakPoint.course_id == course_id)
    if status is not None:
        conditions.append(LearnerWeakPoint.status == status)
    rows = db.scalars(
        select(LearnerWeakPoint)
        .where(*conditions)
        .order_by(LearnerWeakPoint.updated_at.desc(), LearnerWeakPoint.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = db.scalar(select(func.count()).select_from(LearnerWeakPoint).where(*conditions))
    return {
        "items": [
            {
                "id": item.id,
                "course_id": item.course_id,
                "knowledge_key": item.knowledge_key,
                "label": item.label,
                "status": item.status,
                "measurement_status": item.measurement_status,
                "observation_count": item.observation_count,
                "version": item.version,
                "first_event_id": item.first_event_id,
                "latest_event_id": item.latest_event_id,
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item in rows
        ],
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
    }


def list_decision_events(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    recommendation_id: int | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Expose a privacy-safe, append-only event history for the owner."""

    conditions = [LearningEvent.user_id == user_id]
    if course_id is not None:
        conditions.append(LearningEvent.course_id == course_id)
    rows = db.scalars(
        select(LearningEvent)
        .where(*conditions)
        .order_by(LearningEvent.id.desc())
    ).all()
    if recommendation_id is not None:
        recommendation = db.scalar(
            select(LearningRecommendation).where(
                LearningRecommendation.id == recommendation_id,
                LearningRecommendation.user_id == user_id,
            )
        )
        if recommendation is None:
            raise AppException(code=404, message="recommendation not found")
        rows = [
            item
            for item in rows
            if item.id == recommendation.source_event_id
            or int((item.event_payload or {}).get("recommendation_id") or 0)
            == recommendation_id
        ]
    total = len(rows)
    page_rows = rows[(page - 1) * page_size : page * page_size]
    return {
        "items": [_decision_event_view(item) for item in page_rows],
        "page": page,
        "page_size": page_size,
        "total": total,
    }


def get_recommendation(
    db: Session,
    *,
    user_id: int,
    recommendation_id: int,
) -> dict[str, Any]:
    recommendation = db.scalar(
        select(LearningRecommendation).where(
            LearningRecommendation.id == recommendation_id,
            LearningRecommendation.user_id == user_id,
        )
    )
    if recommendation is None:
        raise AppException(code=404, message="recommendation not found")
    return _recommendation_view(recommendation)


def legacy_next_recommendation(db: Session, *, user_id: int) -> dict[str, Any]:
    """Compatibility adapter for the old endpoint; never manufactures advice."""

    recommendation = db.scalar(
        select(LearningRecommendation)
        .where(
            LearningRecommendation.user_id == user_id,
            LearningRecommendation.status.in_(("pending", "snoozed", "accepted")),
        )
        .order_by(LearningRecommendation.updated_at.desc(), LearningRecommendation.id.desc())
    )
    if recommendation is None:
        return {
            "status": "not_available",
            "reason": "暂无经验证的动态推荐",
            "recommendation_id": None,
        }
    view = _recommendation_view(recommendation)
    return {
        "status": recommendation.status,
        "recommendation_id": recommendation.id,
        "recommendation_type": recommendation.recommendation_type,
        "title": view["payload"]["title"],
        "reason": recommendation.reason,
        "version": recommendation.version,
    }


def _append_event(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    event_type: str,
    idempotency_key: str,
    reason: str,
    evidence_payload: dict[str, Any],
    event_payload: dict[str, Any],
    source: str,
    execution_mode: str,
    fallback_used: bool = False,
    action_request_id: int | None = None,
    source_event_id: int | None = None,
    tutor_session_id: int | None = None,
    tutor_message_id: int | None = None,
) -> LearningEvent:
    _assert_no_session_body(evidence_payload)
    _assert_no_session_body(event_payload)
    existing = _existing_event(
        db,
        user_id=user_id,
        event_type=event_type,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        return existing
    structured_payload = validate_task7_event_payload(
        {
            "contract_version": TASK7_LEARNING_EVENT_CONTRACT_VERSION,
            "event_type": event_type,
            **event_payload,
        }
    )
    event = LearningEvent(
        user_id=user_id,
        course_id=course_id,
        event_type=event_type,
        contract_version=TASK7_LEARNING_EVENT_CONTRACT_VERSION,
        source_event_id=source_event_id,
        action_request_id=action_request_id,
        tutor_session_id=tutor_session_id,
        tutor_message_id=tutor_message_id,
        reason=reason,
        evidence_payload=evidence_payload,
        event_payload=structured_payload,
        source=source,
        execution_mode=execution_mode,
        fallback_used=fallback_used,
        idempotency_key=idempotency_key,
    )
    try:
        with db.begin_nested():
            db.add(event)
            db.flush()
    except IntegrityError:
        existing = _existing_event(
            db,
            user_id=user_id,
            event_type=event_type,
            idempotency_key=idempotency_key,
        )
        if existing is None:
            raise
        return existing
    return event


def _existing_event(
    db: Session,
    *,
    user_id: int,
    event_type: str,
    idempotency_key: str,
) -> LearningEvent | None:
    return db.scalar(
        select(LearningEvent).where(
            LearningEvent.user_id == user_id,
            LearningEvent.event_type == event_type,
            LearningEvent.idempotency_key == idempotency_key,
        )
    )


def _normalise_and_verify_evidence(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    evidence_refs: Iterable[LearningEvidenceRef | dict[str, Any]],
) -> list[dict[str, Any]]:
    refs = [
        ref.model_dump(mode="json") if hasattr(ref, "model_dump") else dict(ref)
        for ref in evidence_refs
    ]
    if not refs:
        raise AppException(code=400, message="learning event requires evidence")
    signatures = [repr(sorted(item.items())) for item in refs]
    if len(signatures) != len(set(signatures)):
        raise AppException(code=400, message="learning evidence must be unique")
    for ref in refs:
        _assert_no_session_body(ref)
        _verify_evidence_ref(db, user_id=user_id, course_id=course_id, ref=ref)
    return refs


def _verify_evidence_ref(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    ref: dict[str, Any],
) -> None:
    evidence_type = ref.get("evidence_type")
    if evidence_type == "canonical_chunk":
        receipt = _receipt_by_hash(
            db,
            receipt_id=ref.get("grounding_receipt_id"),
            receipt_sha256=ref.get("grounding_receipt_sha256"),
        )
        _assert_receipt_owns_course(db, receipt=receipt, user_id=user_id, course_id=course_id)
        used = (receipt.receipt_payload or {}).get("used_chunk_refs", [])
        if not any(
            item.get("chunk_id") == ref.get("chunk_id")
            and item.get("chunk_version") == ref.get("chunk_version")
            and item.get("content_sha256") == ref.get("content_sha256")
            for item in used
            if isinstance(item, dict)
        ):
            raise AppException(code=400, message="canonical evidence is not in receipt")
        return
    if evidence_type == "tutor_interaction":
        request = db.scalar(
            select(TutorRequest).where(
                TutorRequest.id == ref.get("tutor_request_id"),
                TutorRequest.user_id == user_id,
                TutorRequest.course_id == course_id,
            )
        )
        if request is None:
            raise AppException(code=400, message="tutor evidence is not owned")
        receipt = _receipt_by_hash(
            db,
            receipt_id=ref.get("grounding_receipt_id"),
            receipt_sha256=ref.get("grounding_receipt_sha256"),
        )
        if receipt.request_id != request.id:
            raise AppException(code=400, message="tutor receipt does not match request")
        message_id = ref.get("tutor_message_id")
        if message_id is not None:
            message = db.get(TutorMessage, message_id)
            if message is None or message.session_id != request.session_id:
                raise AppException(code=400, message="tutor message does not match request")
        return
    if evidence_type == "test_submission":
        submission = db.scalar(
            select(TestSubmission).where(
                TestSubmission.id == ref.get("test_submission_id"),
                TestSubmission.user_id == user_id,
                TestSubmission.course_id == course_id,
            )
        )
        if submission is None:
            raise AppException(code=400, message="test evidence is not owned")
        item_id = str(ref.get("item_id"))
        wrong_items = wrong_items_or_empty(submission.wrong_items)
        if not any(str(item.get("item_id")) == item_id for item in wrong_items):
            raise AppException(code=400, message="test evidence is not a measured wrong answer")
        return
    if evidence_type == "practice_submission":
        submission = db.scalar(
            select(PracticeSubmission).where(
                PracticeSubmission.id == ref.get("practice_submission_id"),
                PracticeSubmission.user_id == user_id,
                PracticeSubmission.course_id == course_id,
                PracticeSubmission.practice_guide_id == ref.get("practice_guide_id"),
                PracticeSubmission.completion_status == ref.get("completion_status"),
            )
        )
        if submission is None:
            raise AppException(code=400, message="practice evidence is not owned")
        return
    if evidence_type == "learning_record":
        record = db.scalar(
            select(LearningRecord).where(
                LearningRecord.id == ref.get("learning_record_id"),
                LearningRecord.user_id == user_id,
                LearningRecord.course_id == course_id,
            )
        )
        if record is None:
            raise AppException(code=400, message="learning record evidence is not owned")
        field = str(ref.get("measured_field"))
        if field not in {"progress", "completion_status", "test_score", "current_slide_no"}:
            raise AppException(code=400, message="learning record field is not measurable")
        actual = getattr(record, field)
        if not _same_measured_value(actual, ref.get("measured_value")):
            raise AppException(code=400, message="learning record evidence does not match")
        return
    if evidence_type == "user_feedback":
        feedback = db.scalar(
            select(UserFeedback).where(
                UserFeedback.id == ref.get("user_feedback_id"),
                UserFeedback.user_id == user_id,
                UserFeedback.course_id == course_id,
            )
        )
        if feedback is None:
            raise AppException(code=400, message="feedback evidence is not owned")
        for field in ("difficulty_feedback", "content_rating", "usefulness_rating"):
            if ref.get(field) is not None and str(getattr(feedback, field)) != str(ref.get(field)):
                raise AppException(code=400, message="feedback evidence does not match")
        return
    raise AppException(code=400, message="unsupported learning evidence")


def _receipt_by_hash(
    db: Session,
    *,
    receipt_id: int | None,
    receipt_sha256: str | None,
) -> TutorGroundingReceipt:
    if receipt_id is None or not receipt_sha256:
        raise AppException(code=400, message="grounding receipt is required")
    receipt = db.scalar(
        select(TutorGroundingReceipt).where(
            TutorGroundingReceipt.id == receipt_id,
            TutorGroundingReceipt.receipt_sha256 == receipt_sha256,
        )
    )
    if receipt is None:
        raise AppException(code=400, message="grounding receipt is not verifiable")
    return receipt


def _assert_recommendation_citations_match_canonical_evidence(
    db: Session,
    *,
    payload: RecommendationActionPayload,
    evidence_refs: list[dict[str, Any]],
) -> None:
    verified_citation_ids: set[str] = set()
    for ref in evidence_refs:
        if ref.get("evidence_type") != "canonical_chunk":
            continue
        receipt = _receipt_by_hash(
            db,
            receipt_id=ref.get("grounding_receipt_id"),
            receipt_sha256=ref.get("grounding_receipt_sha256"),
        )
        for used in (receipt.receipt_payload or {}).get("used_chunk_refs", []):
            if not isinstance(used, dict):
                continue
            if (
                used.get("chunk_id") == ref.get("chunk_id")
                and used.get("chunk_version") == ref.get("chunk_version")
                and used.get("content_sha256") == ref.get("content_sha256")
            ):
                verified_citation_ids.add(
                    "cit_"
                    + sha256(
                        "\n".join(
                            (
                                str(used.get("knowledge_base_id") or ""),
                                str(used.get("knowledge_base_version") or ""),
                                str(used.get("chunk_id") or ""),
                                str(used.get("chunk_version") or ""),
                            )
                        ).encode("utf-8")
                    ).hexdigest()
                )
    citation_ids = {citation.citation_id for citation in payload.citations}
    if not citation_ids.issubset(verified_citation_ids):
        raise AppException(code=400, message="recommendation citations are not canonical evidence")


def _assert_receipt_owns_course(
    db: Session,
    *,
    receipt: TutorGroundingReceipt,
    user_id: int,
    course_id: int,
) -> None:
    request = db.scalar(
        select(TutorRequest).where(
            TutorRequest.id == receipt.request_id,
            TutorRequest.user_id == user_id,
            TutorRequest.course_id == course_id,
        )
    )
    if request is None:
        raise AppException(code=400, message="grounding receipt is not owned")


def _completion_result(
    db: Session,
    *,
    recommendation: LearningRecommendation,
    evidence_refs: Iterable[LearningEvidenceRef | dict[str, Any]],
) -> list[str]:
    refs = _normalise_and_verify_evidence(
        db,
        user_id=recommendation.user_id,
        course_id=recommendation.course_id,
        evidence_refs=evidence_refs,
    )
    payload = recommendation.action_payload or {}
    rule = payload.get("completion_rule")
    if not isinstance(rule, dict):
        raise AppException(code=400, message="recommendation completion rule is invalid")
    rule_type = rule.get("rule_type")
    if rule_type == "manual_confirm":
        return list(payload.get("target_knowledge_keys", []))
    if rule_type == "assessment_threshold":
        required = {str(item_id) for item_id in rule.get("assessment_item_ids", [])}
        submissions = {
            int(ref["test_submission_id"])
            for ref in refs
            if ref["evidence_type"] == "test_submission"
        }
        covered = {
            str(ref["item_id"])
            for ref in refs
            if ref["evidence_type"] == "test_submission"
        }
        if not required.issubset(covered):
            raise AppException(code=400, message="completion evidence does not cover assessment items")
        if not any(
            float(submission.correct_rate or 0) >= float(rule["min_correct_rate"])
            for submission_id in submissions
            if (submission := db.get(TestSubmission, submission_id)) is not None
        ):
            raise AppException(code=400, message="assessment threshold is not met")
        return list(payload.get("target_knowledge_keys", []))
    if rule_type == "practice_completed":
        required = {int(item) for item in rule.get("practice_guide_ids", [])}
        completed = {
            int(ref["practice_guide_id"])
            for ref in refs
            if ref["evidence_type"] == "practice_submission"
            and ref.get("completion_status") == "completed"
        }
        if not required.issubset(completed):
            raise AppException(code=400, message="practice completion evidence is incomplete")
        return list(payload.get("target_knowledge_keys", []))
    if rule_type == "chapter_completed":
        matching_records = [
            ref
            for ref in refs
            if ref["evidence_type"] == "learning_record"
            and ref.get("measured_field") == "progress"
            and float(ref.get("measured_value") or 0) >= float(rule["min_progress_percent"])
        ]
        # The existing data model has no Chapter table; do not claim a chapter
        # completion merely from a course-wide percentage.
        if not matching_records:
            raise AppException(code=400, message="chapter completion evidence is not met")
        raise AppException(code=400, message="chapter completion cannot be verified by current contract")
    if rule_type == "review_checklist":
        raise AppException(code=400, message="review checklist completion is not implemented by current contract")
    raise AppException(code=400, message="unsupported completion rule")


def _transition_recommendation(
    recommendation: LearningRecommendation,
    *,
    action: str,
    target_status: str,
    snoozed_until: datetime | None,
) -> None:
    now = _now()
    recommendation.status = target_status
    recommendation.version += 1
    if action == "accept":
        recommendation.accepted_at = now
    elif action == "ignore":
        recommendation.ignored_at = now
    elif action == "later":
        recommendation.snoozed_until = snoozed_until
    elif action == "reopen":
        recommendation.snoozed_until = None
    elif action == "complete":
        recommendation.completed_at = now
    elif action == "undo" and target_status == "pending":
        recommendation.snoozed_until = None
        recommendation.completed_at = None


def _project_weak_points(
    db: Session,
    *,
    recommendation: LearningRecommendation,
    action: str,
    event: LearningEvent,
    resolved_knowledge_keys: list[str],
) -> None:
    target_keys = list((recommendation.action_payload or {}).get("target_knowledge_keys", []))
    if action == "accept":
        for key in target_keys:
            _set_weak_point_status(
                db,
                recommendation=recommendation,
                knowledge_key=key,
                status="active",
                event=event,
            )
    elif action == "complete":
        for key in resolved_knowledge_keys:
            _set_weak_point_status(
                db,
                recommendation=recommendation,
                knowledge_key=key,
                status="resolved",
                event=event,
            )
    elif action == "undo" and recommendation.status == "pending":
        for key in target_keys:
            _set_weak_point_status(
                db,
                recommendation=recommendation,
                knowledge_key=key,
                status=_active_else_observed(db, recommendation=recommendation, knowledge_key=key),
                event=event,
            )
    elif action == "undo" and recommendation.status == "accepted":
        for key in target_keys:
            _set_weak_point_status(
                db,
                recommendation=recommendation,
                knowledge_key=key,
                status="active",
                event=event,
            )


def _set_weak_point_status(
    db: Session,
    *,
    recommendation: LearningRecommendation,
    knowledge_key: str,
    status: str,
    event: LearningEvent,
) -> None:
    weak_point = db.scalar(
        select(LearnerWeakPoint).where(
            LearnerWeakPoint.user_id == recommendation.user_id,
            LearnerWeakPoint.course_id == recommendation.course_id,
            LearnerWeakPoint.knowledge_key == knowledge_key,
        )
    )
    if weak_point is None:
        weak_point = LearnerWeakPoint(
            user_id=recommendation.user_id,
            course_id=recommendation.course_id,
            knowledge_key=knowledge_key,
            label=knowledge_key,
            status="observed" if status == "observed" else status,
            measurement_status="rule_derived",
            observation_count=0,
            first_event_id=event.id,
            latest_event_id=event.id,
        )
        db.add(weak_point)
    else:
        weak_point.status = status
        weak_point.latest_event_id = event.id
        weak_point.version += 1


def _active_else_observed(
    db: Session,
    *,
    recommendation: LearningRecommendation,
    knowledge_key: str,
) -> str:
    rows = db.scalars(
        select(LearningRecommendation).where(
            LearningRecommendation.user_id == recommendation.user_id,
            LearningRecommendation.course_id == recommendation.course_id,
            LearningRecommendation.status == "accepted",
            LearningRecommendation.id != recommendation.id,
        )
    ).all()
    if any(knowledge_key in (row.action_payload or {}).get("target_knowledge_keys", []) for row in rows):
        return "active"
    return "observed"


def _rebuild_compatibility_projections(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    source_event_id: int,
) -> None:
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    if profile is not None:
        before = _profile_snapshot(profile)
        rows = db.scalars(
            select(LearnerWeakPoint)
            .outerjoin(LearningEvent, LearningEvent.id == LearnerWeakPoint.latest_event_id)
            .where(
                LearnerWeakPoint.user_id == user_id,
                LearnerWeakPoint.status == "active",
            )
            .order_by(LearningEvent.created_at.desc(), LearnerWeakPoint.knowledge_key.asc())
        ).all()
        profile.weak_points = [row.label for row in rows[:8]]
        after = _profile_snapshot(profile)
        if before != after:
            db.add(
                ProfileUpdateLog(
                    user_id=user_id,
                    profile_id=profile.id,
                    before_snapshot=before,
                    after_snapshot=after,
                    update_reason=f"task7:source_event:{source_event_id}",
                )
            )

    path = _course_path(db, user_id=user_id, course_id=course_id)
    if path is None:
        return
    accepted_exists = db.scalar(
        select(LearningEvent.id).where(
            LearningEvent.user_id == user_id,
            LearningEvent.course_id == course_id,
            LearningEvent.event_type == _ACTION_EVENT_TYPES["accept"],
        ).limit(1)
    )
    if accepted_exists is None:
        baseline = db.scalar(
            select(LearningEvent).where(
                LearningEvent.user_id == user_id,
                LearningEvent.course_id == course_id,
                LearningEvent.event_type == _EVENT_BASELINE_PATH,
            )
        )
        path.next_recommendation = (
            (baseline.event_payload or {}).get("next_recommendation") if baseline else None
        )
        return
    current = db.scalar(
        select(LearningRecommendation)
        .where(
            LearningRecommendation.user_id == user_id,
            LearningRecommendation.course_id == course_id,
            LearningRecommendation.status == "accepted",
        )
        .order_by(LearningRecommendation.accepted_at.desc(), LearningRecommendation.id.desc())
    )
    path.next_recommendation = (
        str((current.action_payload or {}).get("title")) if current is not None else None
    )


def _course_path(db: Session, *, user_id: int, course_id: int) -> LearningPath | None:
    return db.scalar(
        select(LearningPath)
        .where(LearningPath.user_id == user_id, LearningPath.course_id == course_id)
        .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
    )


def _latest_action_event(db: Session, *, recommendation_id: int) -> LearningEvent | None:
    rows = db.scalars(
        select(LearningEvent)
        .where(LearningEvent.event_type.in_(tuple(_ACTION_EVENT_TYPES.values())))
        .order_by(LearningEvent.id.desc())
    ).all()
    return next(
        (
            row
            for row in rows
            if (row.event_payload or {}).get("recommendation_id") == recommendation_id
        ),
        None,
    )


def _action_result(
    db: Session,
    *,
    recommendation: LearningRecommendation,
    action_request: RecommendationActionRequest,
    replayed: bool,
) -> dict[str, Any]:
    return {
        "replayed": replayed,
        "action_request_id": action_request.id,
        "primary_event_id": action_request.primary_event_id,
        "derived_event_ids": action_request.derived_event_ids or [],
        "resulting_version": action_request.resulting_version,
        "recommendation": _recommendation_view(recommendation),
    }


def _decision_event_view(event: LearningEvent) -> dict[str, Any]:
    """Do not leak raw evidence, Tutor prose, hashes, or internal receipts."""

    payload = event.event_payload or {}
    safe_keys = {
        "event_type",
        "recommendation_id",
        "action",
        "from_status",
        "to_status",
        "expected_version",
        "resulting_version",
        "snoozed_until",
        "resolved_knowledge_keys",
        "compensates_event_id",
        "withdrawal_reason_code",
        "decision_type",
        "recommendation_type",
        "candidate_knowledge_keys",
        "source_event_ids",
        "observation_type",
        "knowledge_key",
        "label",
        "observed_value",
        "measurement_status",
        "reason_code",
        "terminal_status",
        "knowledge_status",
        "chapter_id",
        "slide_no",
    }
    return {
        "id": event.id,
        "course_id": event.course_id,
        "event_type": event.event_type,
        "reason": event.reason,
        "source": event.source,
        "execution_mode": event.execution_mode,
        "fallback_used": event.fallback_used,
        "payload": {key: payload[key] for key in safe_keys if key in payload},
        "created_at": _iso(event.created_at),
    }


def _recommendation_view(recommendation: LearningRecommendation) -> dict[str, Any]:
    source_event = recommendation.source_event_id and _source_event_for_recommendation(recommendation)
    return {
        "id": recommendation.id,
        "course_id": recommendation.course_id,
        "recommendation_type": recommendation.recommendation_type,
        "status": recommendation.status,
        "reason": recommendation.reason,
        "version": recommendation.version,
        "snoozed_until": _iso(recommendation.snoozed_until),
        "accepted_at": _iso(recommendation.accepted_at),
        "ignored_at": _iso(recommendation.ignored_at),
        "completed_at": _iso(recommendation.completed_at),
        "created_at": _iso(recommendation.created_at),
        "updated_at": _iso(recommendation.updated_at),
        "source": source_event.source if source_event is not None else "unknown",
        "execution_mode": source_event.execution_mode if source_event is not None else "live",
        "fallback_used": source_event.fallback_used if source_event is not None else False,
        "payload": recommendation.action_payload,
    }


def _source_event_for_recommendation(recommendation: LearningRecommendation) -> LearningEvent | None:
    session = object_session(recommendation)
    return session.get(LearningEvent, recommendation.source_event_id) if session is not None else None


def _legacy_evidence_refs(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    event_type: str,
    signals: dict[str, Any],
) -> list[dict[str, Any]]:
    if event_type == "learning_progress":
        record_id = signals.get("learning_record_id")
        record = db.get(LearningRecord, record_id) if record_id else None
        if record is None:
            return []
        return [{
            "evidence_type": "learning_record",
            "learning_record_id": record.id,
            "measured_field": "progress",
            "measured_value": float(record.progress or 0),
        }]
    if event_type == "test_submission":
        submission_id = signals.get("test_submission_id")
        submission = db.get(TestSubmission, submission_id) if submission_id else None
        if submission is None:
            return []
        return [
            {
                "evidence_type": "test_submission",
                "test_submission_id": submission.id,
                "item_id": str(item.get("item_id")),
                "measured_correct": False,
            }
            for item in wrong_items_or_empty(submission.wrong_items)
            if item.get("item_id") is not None
        ]
    if event_type == "practice_submission":
        submission_id = signals.get("practice_submission_id")
        submission = db.get(PracticeSubmission, submission_id) if submission_id else None
        if submission is None:
            return []
        return [{
            "evidence_type": "practice_submission",
            "practice_submission_id": submission.id,
            "practice_guide_id": submission.practice_guide_id,
            "completion_status": submission.completion_status,
        }]
    if event_type == "user_feedback":
        feedback_id = signals.get("user_feedback_id")
        feedback = db.get(UserFeedback, feedback_id) if feedback_id else None
        if feedback is None:
            return []
        return [{
            "evidence_type": "user_feedback",
            "user_feedback_id": feedback.id,
            "difficulty_feedback": feedback.difficulty_feedback,
            "content_rating": feedback.content_rating,
            "usefulness_rating": feedback.usefulness_rating,
        }]
    return []


def _legacy_knowledge_points(
    *, event_type: str,
    signals: dict[str, Any],
) -> list[tuple[str, str, str | int | float | bool]]:
    if event_type == "test_submission":
        points = [str(point).strip() for point in signals.get("weak_points", [])]
        return [(point, point, "wrong_answer") for point in dict.fromkeys(points) if point]
    if event_type == "learning_progress":
        return [("course_progress", "课程学习进度", float(signals.get("progress") or 0))]
    if event_type == "practice_submission":
        return [("practice_completion", "实操完成情况", str(signals.get("completion_status") or "unknown"))]
    if event_type == "user_feedback":
        return [("learning_feedback", "学习反馈", str(signals.get("difficulty_feedback") or "unknown"))]
    return []


def _source_identity(signals: dict[str, Any]) -> str:
    for field in (
        "learning_record_id",
        "test_submission_id",
        "practice_submission_id",
        "user_feedback_id",
    ):
        if signals.get(field) is not None:
            return str(signals[field])
    return "unidentified"


def _profile_snapshot(profile: LearnerProfile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores or {},
        "weak_points": profile.weak_points or [],
        "recommended_difficulty": profile.recommended_difficulty,
    }


def _assert_no_session_body(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _FORBIDDEN_TEXT_KEYS:
                raise AppException(code=400, message="learning events cannot store session body")
            _assert_no_session_body(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_no_session_body(item)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _snapshot_sha256(value: dict[str, Any]) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _same_measured_value(actual: Any, claimed: Any) -> bool:
    if isinstance(actual, (Decimal, int, float)) and isinstance(
        claimed, (Decimal, int, float)
    ):
        return Decimal(str(actual)) == Decimal(str(claimed))
    return str(actual) == str(claimed)
