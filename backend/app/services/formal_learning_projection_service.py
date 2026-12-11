"""Deterministic learning feedback derived from sealed formal truth.

This module intentionally does not accept client supplied score, provider
truth, recommendation text or gate status.  It turns an already persisted
``LearningEventTruth`` into a learner-facing recommendation only when all
formal authority and canonical grounding checks pass.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from hashlib import sha256
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import LearningPath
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
)
from app.schemas.task7 import ReviewTaskPayload, TutorCitationPublic
from app.services.learning_decision_service import create_recommendation, record_observation


def assert_formal_learning_truth_authority(
    db: Session,
    *,
    truth: LearningEventTruth,
) -> bool:
    """Return whether the evidence ledger seals this exact truth row.

    Formal evidence is optional at import time while the offline code is being
    assembled.  A missing/incompatible ledger is therefore a negative answer,
    never a permissive compatibility fallback.
    """

    raw_refs = truth.formal_gate_refs
    if not isinstance(raw_refs, Mapping):
        return False
    artifacts = raw_refs.get("artifacts")
    refs: Sequence[Mapping[str, object]]
    if isinstance(artifacts, Sequence) and not isinstance(artifacts, (str, bytes)):
        refs = tuple(item for item in artifacts if isinstance(item, Mapping))
    else:
        refs = (dict(raw_refs),)
    if not refs:
        return False
    try:
        from app.services.formal_evidence_service import verify_formal_learning_truth_gate

        verified = bool(
            verify_formal_learning_truth_gate(
                db,
                formal_gate_refs=refs,
                course_id=truth.course_id,
                learning_event_truth_id=truth.id,
            )
        )
        return verified and _truth_has_current_strict_provider_run_context(
            db,
            truth=truth,
            artifact_refs=refs,
        )
    except Exception:
        return False


def has_active_formal_course_knowledge_binding(
    db: Session,
    *,
    course_id: int,
) -> bool:
    """Resolve the current formal course authority before changing a profile.

    A historical truth may remain auditable after the source release/index has
    been revoked.  It must then remain an observation only: neither a stale
    release nor a manually supplied gate reference may influence a current
    learner path.
    """

    try:
        from app.services.course_knowledge_binding_service import (
            resolve_active_course_knowledge_binding,
        )

        return (
            resolve_active_course_knowledge_binding(
                db,
                course_id=course_id,
                data_scope="formal",
            )
            is not None
        )
    except Exception:
        return False


def project_formal_learning_truth(
    db: Session,
    *,
    learning_event_truth_id: int,
    evidence_refs: Iterable[Mapping[str, object]],
    idempotency_key: str,
) -> dict[str, Any]:
    """Materialize one safe next-step recommendation from formal truth.

    The caller's idempotency key is retained only as an audit correlation
    value.  Persisted event/recommendation keys are derived from the immutable
    truth identity, so retries cannot duplicate a projection under new client
    keys.
    """

    truth = db.get(LearningEventTruth, learning_event_truth_id)
    if truth is None:
        raise AppException(code=404, message="learning event truth not found")
    _validate_idempotency_key(idempotency_key)
    common = {
        "learning_event_truth_id": truth.id,
        "course_id": truth.course_id,
        "idempotency_key": idempotency_key,
    }
    if not _is_eligible_formal_negative_truth(truth):
        return {"status": "observation_only", "reason_code": "formal_truth_ineligible", **common}

    refs = tuple(dict(ref) for ref in evidence_refs if isinstance(ref, Mapping))
    canonical_refs = tuple(ref for ref in refs if ref.get("evidence_type") == "canonical_chunk")
    if not canonical_refs:
        return {"status": "observation_only", "reason_code": "canonical_evidence_missing", **common}
    if not assert_formal_learning_truth_authority(db, truth=truth):
        return {"status": "observation_only", "reason_code": "formal_gate_unverified", **common}
    if not has_active_formal_course_knowledge_binding(db, course_id=truth.course_id):
        return {
            "status": "observation_only",
            "reason_code": "course_knowledge_binding_unverified",
            **common,
        }

    points = _verified_truth_points(db, truth=truth)
    if not points:
        return {"status": "observation_only", "reason_code": "formal_mapping_unverified", **common}
    citations = _public_citations_from_receipts(db, canonical_refs)
    if not citations:
        return {"status": "observation_only", "reason_code": "canonical_citation_unavailable", **common}

    observation_events = []
    for point in points:
        observation_events.append(
            record_observation(
                db,
                user_id=truth.user_id,
                course_id=truth.course_id,
                observation_type="test_result",
                knowledge_key=point.knowledge_key,
                label=point.label,
                observed_value="formal_verified_wrong_answer",
                measurement_status="measured",
                evidence_refs=canonical_refs,
                reason_code="formal_truth_eligible_negative",
                idempotency_key=f"formal-truth:{truth.id}:point:{point.knowledge_key}",
                source="real_llm",
                execution_mode="live",
                fallback_used=False,
            )
        )

    payload = ReviewTaskPayload(
        recommendation_type="review_task",
        title=_recommendation_title(points),
        target_knowledge_keys=tuple(point.knowledge_key for point in points),
        learning_objectives=tuple(
            f"Review the verified source for {point.label}." for point in points[:5]
        ),
        estimated_minutes=min(15 * len(points), 60),
        source_event_ids=tuple(event.id for event in observation_events),
        citations=tuple(citations),
        completion_rule={"rule_type": "manual_confirm"},
        review_scope="formal_verified_learning_truth",
        resource_refs=tuple(
            f"canonical:{citation.citation_id}" for citation in citations
        ),
        review_steps=(
            "Read the verified canonical source.",
            "Explain the concept in your own words before continuing.",
        ),
    )
    recommendation = create_recommendation(
        db,
        user_id=truth.user_id,
        course_id=truth.course_id,
        payload=payload,
        evidence_refs=canonical_refs,
        reason_code="formal_truth_next_step",
        idempotency_key=f"formal-truth:{truth.id}:recommendation",
        source="real_llm",
        execution_mode="live",
        fallback_used=False,
    )
    _project_verified_formal_feedback(
        db,
        user_id=truth.user_id,
        course_id=truth.course_id,
        points=points,
        recommendation=recommendation,
        source_event_id=observation_events[0].id,
    )
    return {
        "status": "projected",
        "reason_code": "formal_truth_verified",
        "recommendation_id": recommendation.id,
        "observation_event_ids": [event.id for event in observation_events],
        **common,
    }


def project_sealed_formal_learning_truth(
    db: Session,
    *,
    learning_event_truth_id: int,
) -> dict[str, Any]:
    """Controlled projection command using evidence already stored by server.

    Unlike ``project_formal_learning_truth``, this formal-runner entry has no
    caller-provided citations, evidence references, recommendation text, or
    idempotency key.  It obtains the canonical evidence only from the source
    ``LearningEvent`` that is bound to the immutable truth row.
    """

    truth = db.get(LearningEventTruth, learning_event_truth_id)
    if truth is None:
        raise AppException(code=404, message="learning event truth not found")
    evidence_refs = _server_evidence_refs_for_truth(db, truth=truth)
    return project_formal_learning_truth(
        db,
        learning_event_truth_id=truth.id,
        evidence_refs=evidence_refs,
        idempotency_key=f"sealed-formal-truth:{truth.id}",
    )


def record_formal_gate_artifact(db: Session, **kwargs: object) -> object:
    """Late-bind the ledger writer so unavailable evidence stays fail-closed."""

    try:
        from app.services.formal_evidence_service import (
            record_formal_gate_artifact as record,
        )
    except ImportError as exc:  # pragma: no cover - compatibility safety net
        raise AppException(
            code=409,
            message="formal evidence authority is unavailable",
            error={"error_code": "formal_learning_truth_authority_unavailable"},
        ) from exc
    return record(db, **kwargs)


def seal_and_project_formal_learning_truth(
    db: Session,
    *,
    learning_event_truth_id: int,
    formal_acceptance_run_id: int,
    artifact_hash: str,
    session_id: str,
) -> dict[str, Any]:
    """Formal-runner command: seal one persisted truth, then project it.

    This is intentionally not an HTTP endpoint.  The formal acceptance runner
    calls it after its Provider run is sealed PASS.  The only mutable bridge is
    replacing a legacy/non-authoritative truth reference with the exact
    server-recorded artifact reference; arbitrary client JSON cannot create
    that artifact or pass the later verifier.
    """

    truth = db.get(LearningEventTruth, learning_event_truth_id)
    if truth is None:
        raise AppException(code=404, message="learning event truth not found")
    if not _is_formal_truth_sealable(truth):
        raise AppException(
            code=409,
            message="learning event truth is not eligible for formal sealing",
            error={"error_code": "formal_learning_truth_not_sealable"},
        )
    if not _truth_matches_sealed_provider_run(
        db,
        truth=truth,
        formal_acceptance_run_id=formal_acceptance_run_id,
    ):
        raise AppException(
            code=409,
            message="formal learning truth is not bound to a completed strict provider task",
            error={"error_code": "formal_learning_truth_run_context_unverified"},
        )

    existing_artifacts = _artifact_refs(truth.formal_gate_refs)
    if not existing_artifacts:
        artifact = record_formal_gate_artifact(
            db,
            formal_acceptance_run_id=formal_acceptance_run_id,
            gate="learning_event_truth",
            course_id=truth.course_id,
            block_id=None,
            block_revision_hash=None,
            artifact_hash=artifact_hash,
            session_id=session_id,
            subject_type="learning_event_truth",
            subject_identity={
                "course_id": truth.course_id,
                "learning_event_truth_id": truth.id,
            },
            execution_mode="real_provider",
            provider_role="generation",
        )
        artifact_id = getattr(artifact, "id", None)
        stored_hash = getattr(artifact, "artifact_hash", None)
        stored_gate = getattr(artifact, "gate", None)
        stored_session = getattr(artifact, "session_id", None)
        stored_status = getattr(artifact, "status", None)
        if (
            isinstance(artifact_id, bool)
            or not isinstance(artifact_id, int)
            or artifact_id < 1
            or not all(
                isinstance(value, str) and value
                for value in (stored_hash, stored_gate, stored_session, stored_status)
            )
        ):
            raise AppException(
                code=409,
                message="formal truth gate artifact could not be recorded",
                error={"error_code": "formal_learning_truth_gate_invalid"},
            )
        truth.formal_gate_refs = {
            "artifacts": [
                {
                    "artifact_id": artifact_id,
                    "artifact_hash": stored_hash,
                    "gate": stored_gate,
                    "session_id": stored_session,
                    "status": stored_status,
                }
            ]
        }
        db.flush()
    return project_sealed_formal_learning_truth(
        db,
        learning_event_truth_id=truth.id,
    )


def _truth_has_current_strict_provider_run_context(
    db: Session,
    *,
    truth: LearningEventTruth,
    artifact_refs: Sequence[Mapping[str, object]],
) -> bool:
    """Recheck the generating three-persona bundle behind a stored truth gate.

    The evidence ledger proves an artifact's identity and sealed Provider run.
    It intentionally does not own the generation usage/cost contract, so a
    formal learning projection additionally proves that the truth belongs to a
    completed bound course whose strict task receipts make up that run's exact
    terminal totals.  This also prevents a historical zero-dispatch run from
    changing a current learner profile.
    """

    try:
        from app.models.formal_evidence import FormalGateArtifact

        for ref in artifact_refs:
            artifact_id = ref.get("artifact_id")
            if isinstance(artifact_id, bool) or not isinstance(artifact_id, int):
                continue
            artifact = db.get(FormalGateArtifact, artifact_id)
            if artifact is None:
                continue
            if _truth_matches_sealed_provider_run(
                db,
                truth=truth,
                formal_acceptance_run_id=artifact.formal_acceptance_run_id,
            ):
                return True
    except Exception:
        return False
    return False


def _truth_matches_sealed_provider_run(
    db: Session,
    *,
    truth: LearningEventTruth,
    formal_acceptance_run_id: int,
) -> bool:
    """Prove one truth is generated by a complete, priceable formal bundle.

    The check is intentionally server-only.  In particular, it rejects a
    created task, a zero-dispatch task, a task that changed course, and a truth
    from any course not included in the sealed three-persona reservation.
    """

    if isinstance(formal_acceptance_run_id, bool) or not isinstance(
        formal_acceptance_run_id, int
    ) or formal_acceptance_run_id < 1:
        return False
    try:
        from app.models.formal_evidence import (
            FormalAcceptanceRun,
            FormalSessionTaskBinding,
        )
        from app.models.generation import GenerationTask
        from app.services.formal_evidence_service import (
            resolve_sealed_formal_session_task_binding,
        )
        from app.services.formal_generation_service import (
            FormalGenerationRejected,
            verify_persisted_formal_provider_receipt,
        )

        run = db.get(FormalAcceptanceRun, formal_acceptance_run_id)
        if (
            run is None
            or run.status != "SEALED_PASS"
            or run.run_kind != "provider_acceptance"
            or run.data_scope != "formal"
            or run.execution_mode != "real_provider"
            or run.provider_role != "generation"
            or run.provider_session_reservation_id is None
        ):
            return False
        bindings = list(
            db.scalars(
                select(FormalSessionTaskBinding)
                .where(
                    FormalSessionTaskBinding.reservation_id
                    == run.provider_session_reservation_id
                )
                .order_by(FormalSessionTaskBinding.persona)
            )
        )
        expected_personas = {"beginner", "backend_developer", "knowledge_operator"}
        if (
            len(bindings) != len(expected_personas)
            or {binding.persona for binding in bindings} != expected_personas
            or len({binding.bundle_id for binding in bindings}) != 1
        ):
            return False

        totals = {
            "logical_dispatches": 0,
            "physical_dispatches": 0,
            "actual_cost_cny_micros": 0,
        }
        truth_binding_count = 0
        for binding in bindings:
            # This ledger resolver rechecks current candidate, the exact
            # completed reservation, bundle shape, task/profile/course
            # ownership, and active formal CourseKnowledgeBinding.
            verified_binding = resolve_sealed_formal_session_task_binding(
                db,
                formal_acceptance_run_id=run.id,
                persona=binding.persona,
                generation_task_id=binding.generation_task_id,
            )
            if (
                verified_binding.id != binding.id
                or verified_binding.reservation_id != run.provider_session_reservation_id
                or verified_binding.bundle_id != binding.bundle_id
            ):
                return False
            task = db.get(GenerationTask, binding.generation_task_id)
            if (
                task is None
                or task.status != "completed"
                or task.result_course_id != binding.course_id
                or int(task.model_repair_count or 0)
                != int(binding.initial_model_repair_count)
            ):
                return False
            try:
                receipt = verify_persisted_formal_provider_receipt(
                    task,
                    initial_provider_request_count=int(
                        binding.initial_provider_request_count
                    ),
                    initial_model_repair_count=int(binding.initial_model_repair_count),
                )
            except FormalGenerationRejected:
                return False
            for field in totals:
                totals[field] += int(receipt[field])
            if binding.course_id == truth.course_id:
                truth_binding_count += 1

        if truth_binding_count != 1:
            return False
        if any(value <= 0 for value in totals.values()):
            return False
        return (
            totals["logical_dispatches"] == int(run.logical_dispatches)
            and totals["physical_dispatches"] == int(run.physical_dispatches)
            and totals["actual_cost_cny_micros"] == int(run.actual_cost_cny_micros)
        )
    except Exception:
        return False


def _is_eligible_formal_negative_truth(truth: LearningEventTruth) -> bool:
    return (
        truth.data_scope == "formal"
        and truth.execution_mode == "real_provider"
        and truth.provider_role == "generation"
        and truth.qualification_status == "eligible"
        and truth.is_correct is False
    )


def _is_formal_truth_sealable(truth: LearningEventTruth) -> bool:
    return (
        truth.data_scope == "formal"
        and truth.execution_mode == "real_provider"
        and truth.provider_role == "generation"
        and truth.qualification_status == "eligible"
    )


def _artifact_refs(value: object) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, Mapping):
        return ()
    artifacts = value.get("artifacts")
    if not isinstance(artifacts, Sequence) or isinstance(artifacts, (str, bytes)):
        return ()
    return tuple(item for item in artifacts if isinstance(item, Mapping))


def _server_evidence_refs_for_truth(
    db: Session,
    *,
    truth: LearningEventTruth,
) -> tuple[dict[str, object], ...]:
    event = db.get(LearningEvent, truth.learning_event_id)
    if event is None or event.user_id != truth.user_id or event.course_id != truth.course_id:
        return ()
    payload = event.evidence_payload
    if not isinstance(payload, Mapping):
        return ()
    refs = payload.get("evidence_refs")
    if not isinstance(refs, Sequence) or isinstance(refs, (str, bytes)):
        return ()
    return tuple(dict(ref) for ref in refs if isinstance(ref, Mapping))


def _verified_truth_points(db: Session, *, truth: LearningEventTruth) -> list[KnowledgePoint]:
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
            KnowledgePoint.data_scope == "formal",
            KnowledgePoint.status == "active",
            QuestionKnowledgePointMapping.course_id == truth.course_id,
            QuestionKnowledgePointMapping.data_scope == "formal",
            QuestionKnowledgePointMapping.review_status == "approved",
        )
        .order_by(KnowledgePoint.knowledge_key, KnowledgePoint.id)
    ).all()
    points: list[KnowledgePoint] = []
    for point, mapping in rows:
        if truth.course_test_item_id is not None and mapping.course_test_item_id != truth.course_test_item_id:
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
        points.append(point)
    unique: dict[str, KnowledgePoint] = {point.knowledge_key: point for point in points}
    return [unique[key] for key in sorted(unique)]


def _public_citations_from_receipts(
    db: Session,
    canonical_refs: Iterable[Mapping[str, object]],
) -> list[TutorCitationPublic]:
    citations: list[TutorCitationPublic] = []
    seen: set[str] = set()
    for ref in canonical_refs:
        receipt_id = ref.get("grounding_receipt_id")
        receipt_hash = ref.get("grounding_receipt_sha256")
        receipt = db.scalar(
            select(TutorGroundingReceipt).where(
                TutorGroundingReceipt.id == receipt_id,
                TutorGroundingReceipt.receipt_sha256 == receipt_hash,
            )
        )
        if receipt is None:
            return []
        used_rows = (receipt.receipt_payload or {}).get("used_chunk_refs", [])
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
            return []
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
            return []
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
    return citations


def _project_verified_formal_feedback(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    points: Sequence[KnowledgePoint],
    recommendation: LearningRecommendation,
    source_event_id: int,
) -> None:
    keys = {point.knowledge_key for point in points}
    weak_rows = db.scalars(
        select(LearnerWeakPoint).where(
            LearnerWeakPoint.user_id == user_id,
            LearnerWeakPoint.course_id == course_id,
            LearnerWeakPoint.knowledge_key.in_(keys),
        )
    ).all()
    for row in weak_rows:
        if row.status != "active":
            row.status = "active"
            row.version += 1

    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))
    if profile is not None:
        before = _profile_snapshot(profile)
        active_rows = db.scalars(
            select(LearnerWeakPoint)
            .where(
                LearnerWeakPoint.user_id == user_id,
                LearnerWeakPoint.status == "active",
            )
            .order_by(LearnerWeakPoint.knowledge_key, LearnerWeakPoint.id)
        ).all()
        profile.weak_points = [row.label for row in active_rows[:8]]
        after = _profile_snapshot(profile)
        if before != after:
            db.add(
                ProfileUpdateLog(
                    user_id=user_id,
                    profile_id=profile.id,
                    before_snapshot=before,
                    after_snapshot=after,
                    update_reason=f"formal_truth:source_event:{source_event_id}",
                )
            )
    path = db.scalar(
        select(LearningPath)
        .where(LearningPath.user_id == user_id, LearningPath.course_id == course_id)
        .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
    )
    if path is not None:
        path.next_recommendation = str((recommendation.action_payload or {}).get("title") or "") or None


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


def _recommendation_title(points: Sequence[KnowledgePoint]) -> str:
    labels = ", ".join(point.label for point in points[:3])
    return f"Review verified material: {labels}"


def _validate_idempotency_key(value: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
        raise AppException(code=422, message="formal feedback idempotency key is invalid")
