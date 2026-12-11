"""Server-only synthetic-feedback bridge for the competition-local RAG demo.

The live demonstration needs one controlled feedback turn after a real
competition-local generation.  It must not pretend that a fixture answer came
from a learner, and it must never open a second Provider request.  This module
therefore accepts only a completed task identifier, re-verifies the completed
generation/multi-agent/canonical evidence chain from database records, then
records a clearly labelled ``synthetic_fixture_feedback`` observation.

The resulting :class:`LearningEventTruth` is demo-only and is passed to the
separate deterministic competition projection.  Nothing here can create a
formal gate, alter a formal record, or accept caller supplied feedback text.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course, CourseTestItem
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.knowledge import CanonicalChunk
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    LearningEventTruthMapping,
    QuestionKnowledgePointMapping,
)
from app.models.multi_agent import MultiAgentArbitration, MultiAgentTask
from app.models.profile import LearnerProfile
from app.models.task7 import (
    LearningEvent,
    TutorGroundingReceipt,
    TutorRequest,
    TutorSession,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.competition_assessment_evidence_service import (
    CompetitionAssessmentEvidenceError,
    verify_competition_assessment_evidence,
)
from app.services.competition_learning_projection_service import (
    COMPETITION_FIXTURE_FAMILY,
    COMPETITION_FIXTURE_VERSION,
    COMPETITION_SERVER_EVENT_SOURCE,
    project_competition_learning_truth,
)
from app.services.generation_source_service import (
    REQUIRED_LLM_STAGES,
    generation_source_for_task,
)
from app.services.learning_decision_service import record_observation


COMPETITION_DEMO_FEEDBACK_CONTRACT_VERSION = "competition.demo-feedback.v1"
COMPETITION_DEMO_TASK_CONTRACT_VERSION = "eduagent.competition-demo.v1"
COMPETITION_MULTI_AGENT_CONTRACT_VERSION = "competition.multi-agent.v1"
COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION = "competition.multi-agent.decision.v1"
COMPETITION_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
COMPETITION_DATA_SCOPE = "demo"
COMPETITION_FEEDBACK_KIND = "synthetic_fixture_feedback"
COMPETITION_FEEDBACK_REASON = "competition_synthetic_fixture_feedback"
_VALID_PERSONAS = frozenset(
    {"beginner_student", "backend_developer", "knowledge_operator"}
)
_EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS = 10
_COMPETITION_MAX_MODEL_REPAIRS = 6
_EXPECTED_MULTI_AGENT_PHASES = {
    "proposal": 3,
    "critique": 3,
    "vote": 3,
    "arbitration": 1,
}


class CompetitionDemoFeedbackRejected(RuntimeError):
    """Raised when a task cannot safely receive synthetic fixture feedback."""


@dataclass(frozen=True, slots=True)
class _FeedbackTarget:
    task: GenerationTask
    course: Course
    goal: LearningGoal
    profile: LearnerProfile
    persona: str
    source_summary: Mapping[str, Any]
    decision_trace: Mapping[str, Any]
    decision: Mapping[str, Any]
    canonical_chunks: tuple[CanonicalChunk, ...]
    mapping: QuestionKnowledgePointMapping
    item: CourseTestItem
    point: KnowledgePoint


def record_competition_synthetic_fixture_feedback(
    db: Session,
    *,
    generation_task_id: int,
) -> dict[str, Any]:
    """Record the one server-owned synthetic feedback turn for a demo task.

    ``generation_task_id`` is intentionally the sole external input.  The
    caller cannot select a profile, course, question, citation, answer, truth
    tuple, Provider label, or recommendation.  All of those values are derived
    from the sealed competition-local task records, and any disagreement fails
    closed before a feedback record is written.

    The caller owns the surrounding transaction.  A nested transaction keeps
    the receipt, observation, truth and projection atomic without committing a
    competing runner operation.
    """

    target = _resolve_feedback_target(db, generation_task_id=generation_task_id)
    receipt_payload = _receipt_payload(target)
    request_key = _request_key(target.task.id)
    event_key = _event_key(target.task.id, target.item.id)
    truth_key = _truth_key(target.task.id, target.item.id)

    with db.begin_nested():
        session, request, receipt = _get_or_create_receipt(
            db,
            target=target,
            request_key=request_key,
            receipt_payload=receipt_payload,
        )
        evidence_refs = _canonical_evidence_refs(receipt=receipt, chunks=target.canonical_chunks)
        event = record_observation(
            db,
            user_id=target.task.user_id,
            course_id=target.course.id,
            observation_type="test_result",
            knowledge_key=target.point.knowledge_key,
            label=target.point.label,
            observed_value="synthetic_fixture_feedback_wrong_answer",
            measurement_status="measured",
            evidence_refs=evidence_refs,
            reason_code=COMPETITION_FEEDBACK_REASON,
            idempotency_key=event_key,
            source=COMPETITION_SERVER_EVENT_SOURCE,
            execution_mode="real_provider",
            fallback_used=False,
        )
        _assert_feedback_event(
            event=event,
            target=target,
            event_key=event_key,
            receipt=receipt,
        )
        truth = _get_or_create_truth(
            db,
            target=target,
            event=event,
            truth_key=truth_key,
        )
        projection = project_competition_learning_truth(
            db,
            learning_event_truth_id=truth.id,
        )
        db.flush()

    return {
        "contract_version": COMPETITION_DEMO_FEEDBACK_CONTRACT_VERSION,
        "status": "projected",
        "feedback_kind": COMPETITION_FEEDBACK_KIND,
        "data_scope": COMPETITION_DATA_SCOPE,
        "formal_gate": "NOT_VERIFIED",
        "generation_task_id": target.task.id,
        "course_id": target.course.id,
        "persona": target.persona,
        "tutor_session_id": session.id,
        "tutor_request_id": request.id,
        "grounding_receipt_id": receipt.id,
        "grounding_receipt_sha256": receipt.receipt_sha256,
        "learning_event_id": event.id,
        "learning_event_truth_id": truth.id,
        "course_test_item_id": target.item.id,
        "question_mapping_id": target.mapping.id,
        "canonical_chunk_ids": [chunk.id for chunk in target.canonical_chunks],
        "recommendation_id": projection["recommendation_id"],
        "projection": dict(projection),
    }


def _resolve_feedback_target(db: Session, *, generation_task_id: int) -> _FeedbackTarget:
    if isinstance(generation_task_id, bool) or int(generation_task_id) < 1:
        raise CompetitionDemoFeedbackRejected("competition_feedback_task_not_found")
    task = db.get(GenerationTask, int(generation_task_id))
    if task is None:
        raise CompetitionDemoFeedbackRejected("competition_feedback_task_not_found")
    course, goal, profile, persona = _assert_competition_task_identity(db, task=task)
    source_summary = _assert_completed_real_generation(db, task=task)
    decision_trace, decision, canonical_chunks = _assert_accepted_multi_agent_decision(
        db,
        task=task,
    )
    mapping, item, point = _select_approved_demo_mapping(db, course=course)
    canonical_chunks = _resolve_assessment_canonical_chunks(
        db,
        task=task,
        item=item,
        allowed_chunks=canonical_chunks,
    )
    return _FeedbackTarget(
        task=task,
        course=course,
        goal=goal,
        profile=profile,
        persona=persona,
        source_summary=source_summary,
        decision_trace=decision_trace,
        decision=decision,
        canonical_chunks=canonical_chunks,
        mapping=mapping,
        item=item,
        point=point,
    )


def _resolve_assessment_canonical_chunks(
    db: Session,
    *,
    task: GenerationTask,
    item: CourseTestItem,
    allowed_chunks: Sequence[CanonicalChunk],
) -> tuple[CanonicalChunk, ...]:
    practice_logs = list(
        db.scalars(
            select(AgentLog)
            .where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "practice_test",
                AgentLog.status == "success",
            )
            .order_by(AgentLog.id)
        )
    )
    if len(practice_logs) != 1 or not isinstance(
        practice_logs[0].output_data, Mapping
    ):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    assessment = practice_logs[0].output_data.get("assessment")
    if (
        not isinstance(assessment, Mapping)
        or assessment.get("source") != "llm"
        or assessment.get("fallback_used") is not False
        or assessment.get("knowledge_insufficient") is not False
    ):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )

    course_generation_logs = list(
        db.scalars(
            select(AgentLog)
            .where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "course_generation",
                AgentLog.status == "success",
            )
            .order_by(AgentLog.id)
        )
    )
    if len(course_generation_logs) != 1 or not isinstance(
        course_generation_logs[0].output_data, Mapping
    ):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    planning_receipt = course_generation_logs[0].output_data.get(
        "competition_evidence_coverage"
    )
    if not isinstance(planning_receipt, Mapping):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )

    allowed_by_identity = {
        (row.chunk_id, row.chunk_version, row.content_sha256): row
        for row in allowed_chunks
    }
    raw_effective_refs = planning_receipt.get("effective_refs")
    if not _mapping_sequence(raw_effective_refs):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    ordered_chunks: list[CanonicalChunk] = []
    seen_identities: set[tuple[str, str, str]] = set()
    for raw_ref in raw_effective_refs:
        identity = _chunk_identity(raw_ref)
        row = allowed_by_identity.get(identity)
        if row is None or identity in seen_identities:
            raise CompetitionDemoFeedbackRejected(
                "competition_feedback_assessment_evidence_invalid"
            )
        seen_identities.add(identity)
        ordered_chunks.append(row)
    if not ordered_chunks or seen_identities != set(allowed_by_identity):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    verified_chunks = [
        _assessment_verified_chunk(row) for row in ordered_chunks
    ]
    try:
        assessment_receipt = verify_competition_assessment_evidence(
            assessment=assessment,
            planning_receipt=planning_receipt,
            verified_chunks=verified_chunks,
        )
    except CompetitionAssessmentEvidenceError:
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        ) from None

    storage = item.knowledge_tags
    if not isinstance(storage, Mapping):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    item_id = _nonempty_text(storage.get("item_id"))
    assessment_dimension = _nonempty_text(storage.get("assessment_dimension"))
    storage_tags = _string_sequence(storage.get("knowledge_tags"))
    if item_id is None or assessment_dimension is None or not storage_tags:
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )

    matches: list[tuple[str, Mapping[str, Any]]] = []
    for item_type, key, id_key in (
        ("quiz", "quiz_questions", "question_id"),
        ("short_answer", "short_answer_questions", "question_id"),
        ("practice", "practice_tasks", "task_id"),
    ):
        raw_items = assessment.get(key)
        if not _mapping_sequence(raw_items):
            raise CompetitionDemoFeedbackRejected(
                "competition_feedback_assessment_evidence_invalid"
            )
        matches.extend(
            (item_type, value)
            for value in raw_items
            if _nonempty_text(value.get(id_key)) == item_id
        )
    if len(matches) != 1:
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    item_type, assessment_item = matches[0]
    if (
        _nonempty_text(assessment_item.get("assessment_dimension"))
        != assessment_dimension
        or _string_sequence(assessment_item.get("knowledge_tags"))
        != storage_tags
        or assessment_item.get("knowledge_insufficient") is not False
    ):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )

    raw_bindings = assessment_receipt.get("item_bindings")
    if not _mapping_sequence(raw_bindings):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    bindings = [
        value
        for value in raw_bindings
        if _nonempty_text(value.get("item_id")) == item_id
    ]
    if len(bindings) != 1:
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    binding = bindings[0]
    selected_refs = binding.get("selected_refs")
    raw_item_ids = _string_sequence(assessment_item.get("used_chunk_ids"))
    raw_item_refs = assessment_item.get("knowledge_references")
    if (
        binding.get("item_type") != item_type
        or _string_sequence(binding.get("required_tags")) != storage_tags
        or set(_string_sequence(binding.get("covered_tags"))) != set(storage_tags)
        or binding.get("missing_tags") != []
        or not _mapping_sequence(selected_refs)
        or not 1 <= len(selected_refs) <= 8
        or not raw_item_ids
        or len(raw_item_ids) != len(set(raw_item_ids))
        or not _mapping_sequence(raw_item_refs)
        or len(raw_item_ids) != len(selected_refs)
        or len(raw_item_refs) != len(selected_refs)
    ):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )

    resolved: list[CanonicalChunk] = []
    supported_tags: set[str] = set()
    for position, selected_ref in enumerate(selected_refs):
        public_ref = raw_item_refs[position]
        identity = _chunk_identity(selected_ref)
        if (
            identity != _chunk_identity(public_ref)
            or identity[0] != raw_item_ids[position]
        ):
            raise CompetitionDemoFeedbackRejected(
                "competition_feedback_assessment_evidence_invalid"
            )
        row = allowed_by_identity.get(identity)
        ref_supported_tags = _string_sequence(selected_ref.get("supported_tags"))
        if (
            row is None
            or row in resolved
            or not ref_supported_tags
            or not set(ref_supported_tags) <= set(storage_tags)
        ):
            raise CompetitionDemoFeedbackRejected(
                "competition_feedback_assessment_evidence_invalid"
            )
        supported_tags.update(ref_supported_tags)
        resolved.append(row)
    if supported_tags != set(storage_tags):
        raise CompetitionDemoFeedbackRejected(
            "competition_feedback_assessment_evidence_invalid"
        )
    return tuple(resolved)


def _assessment_verified_chunk(row: CanonicalChunk) -> dict[str, Any]:
    metadata = (
        dict(row.metadata_payload)
        if isinstance(row.metadata_payload, Mapping)
        else {}
    )
    heading_path = [str(value) for value in row.heading_path or []]
    return {
        "chunk_id": row.chunk_id,
        "chunk_version": row.chunk_version,
        "identity_version": row.identity_version,
        "document_title": str(
            metadata.get("document_title")
            or (heading_path[0] if heading_path else row.source_path)
        ),
        "heading": str(
            metadata.get("heading")
            or (heading_path[-1] if heading_path else "")
        ),
        "heading_path": heading_path,
        "occurrence_index": row.occurrence_index,
        "source_path": row.source_path,
        "domain": str(metadata.get("domain") or ""),
        "difficulty": str(metadata.get("difficulty") or ""),
        "knowledge_tags": _string_sequence(metadata.get("knowledge_tags")),
        "prerequisites": _string_sequence(metadata.get("prerequisites")),
        "excerpt": row.excerpt,
        "content": row.content,
        "parser_version": row.parser_version,
        "source_version": row.source_version,
        "content_sha256": row.content_sha256,
        "knowledge_base_id": row.knowledge_base_id,
        "knowledge_base_version": row.knowledge_base_version,
        "data_scope": row.data_scope,
        "verification_status": row.verification_status,
        "verification_reasons": list(row.verification_reasons or []),
    }


def _chunk_identity(value: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        str(value.get("chunk_id") or "").strip(),
        str(value.get("chunk_version") or "").strip().lower(),
        str(value.get("content_sha256") or "").strip().lower(),
    )


def _mapping_sequence(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and all(isinstance(item, Mapping) for item in value)
    )


def _string_sequence(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return []
    output = [str(item or "").strip() for item in value]
    return output if output and all(output) else []


def _assert_competition_task_identity(
    db: Session,
    *,
    task: GenerationTask,
) -> tuple[Course, LearningGoal, LearnerProfile, str]:
    if (
        task.status != "completed"
        or task.current_stage != "completed"
        or task.result_course_id is None
        or task.learning_goal_id is None
        or int(task.provider_request_count or 0) < _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        or int(task.model_repair_count or 0) < 0
        or int(task.model_repair_count or 0) > _COMPETITION_MAX_MODEL_REPAIRS
        or int(task.model_repair_count or 0) > int(task.model_repair_limit or 0)
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_generation_incomplete")
    options = task.generation_options if isinstance(task.generation_options, Mapping) else None
    marker = options.get("_competition_demo") if isinstance(options, Mapping) else None
    if (
        not isinstance(options, Mapping)
        or options.get("course_variant") != "preview"
        or options.get("generation_mode") != "project_fast"
        or not isinstance(marker, Mapping)
        or marker.get("contract_version") != COMPETITION_DEMO_TASK_CONTRACT_VERSION
        or marker.get("data_scope") != COMPETITION_DATA_SCOPE
        or marker.get("fixture_family") != COMPETITION_FIXTURE_FAMILY
        or marker.get("fixture_version") != COMPETITION_FIXTURE_VERSION
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_task_provenance_invalid")
    session_id = _nonempty_text(marker.get("session_id"))
    persona = _nonempty_text(marker.get("persona"))
    if session_id is None or len(session_id) > 96 or persona not in _VALID_PERSONAS:
        raise CompetitionDemoFeedbackRejected("competition_feedback_task_provenance_invalid")

    course = db.get(Course, task.result_course_id)
    goal = db.get(LearningGoal, task.learning_goal_id)
    profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == task.user_id))
    if (
        course is None
        or goal is None
        or profile is None
        or course.user_id != task.user_id
        or goal.user_id != task.user_id
        or course.generation_task_id != task.id
        or str(course.review_status or "").strip().lower() != "approved"
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_task_ownership_invalid")
    _assert_synthetic_profile(profile=profile, goal=goal, persona=persona)
    return course, goal, profile, persona


def _assert_synthetic_profile(
    *,
    profile: LearnerProfile,
    goal: LearningGoal,
    persona: str,
) -> None:
    preference = profile.learning_preference
    metadata = preference.get("_profile_meta") if isinstance(preference, Mapping) else None
    if (
        profile.profile_source != "seed"
        or not isinstance(metadata, Mapping)
        or metadata.get("fixture_family") != COMPETITION_FIXTURE_FAMILY
        or metadata.get("fixture_version") != COMPETITION_FIXTURE_VERSION
        or metadata.get("competition_synthetic_fixture") is not True
        or metadata.get("data_classification") != "synthetic_only"
        or _nonempty_text(metadata.get("fixture_profile_id")) is None
        or goal.intent_type != "competition_synthetic_fixture"
        or goal.confirmed is not True
        or not _same_text(profile.learning_goal, goal.raw_input)
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_synthetic_profile_required")
    if profile.major != persona:
        raise CompetitionDemoFeedbackRejected("competition_feedback_persona_mismatch")


def _assert_completed_real_generation(
    db: Session,
    *,
    task: GenerationTask,
) -> Mapping[str, Any]:
    summary = generation_source_for_task(db, task, output_complete=True)
    summary_repair_count = _nonnegative_int(summary.get("repair_count"))
    task_repair_count = _nonnegative_int(task.model_repair_count)
    if (
        summary.get("content_source") != "real_llm"
        or summary.get("execution_mode") != "live"
        or summary.get("output_complete") is not True
        or summary.get("fallback_used") is True
        or summary.get("seed_involved") is True
        or summary.get("synthetic_trace") is True
        or task_repair_count < 0
        or task_repair_count > _COMPETITION_MAX_MODEL_REPAIRS
        or summary_repair_count != task_repair_count
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_generation_not_real_llm")
    breakdown = summary.get("source_breakdown")
    if not isinstance(breakdown, Mapping):
        raise CompetitionDemoFeedbackRejected("competition_feedback_generation_not_real_llm")
    for stage_code in REQUIRED_LLM_STAGES:
        receipt = breakdown.get(stage_code)
        if not isinstance(receipt, Mapping) or not _is_live_llm_receipt(receipt):
            raise CompetitionDemoFeedbackRejected("competition_feedback_generation_not_real_llm")
    return summary


def _is_live_llm_receipt(receipt: Mapping[str, Any]) -> bool:
    return (
        receipt.get("source") == "llm"
        and receipt.get("execution_mode") == "live"
        and bool(receipt.get("provider"))
        and bool(receipt.get("model"))
        and _nonnegative_int(receipt.get("attempt_count")) > 0
        and _nonnegative_int(receipt.get("final_attempt_count")) > 0
        and _nonnegative_int(receipt.get("retry_count")) == 0
        and 0
        <= _nonnegative_int(receipt.get("repair_count"))
        <= _COMPETITION_MAX_MODEL_REPAIRS
        and receipt.get("fallback_used") is False
        and receipt.get("output_complete") is True
        and receipt.get("contributes_to_result") is True
        and receipt.get("synthetic_trace") is False
    )


def _assert_accepted_multi_agent_decision(
    db: Session,
    *,
    task: GenerationTask,
) -> tuple[Mapping[str, Any], Mapping[str, Any], tuple[CanonicalChunk, ...]]:
    log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "decision",
            AgentLog.status == "success",
        )
    )
    output = log.output_data if log is not None and isinstance(log.output_data, Mapping) else None
    trace = output.get("competition_multi_agent") if isinstance(output, Mapping) else None
    decision = output.get("competition_multi_agent_decision") if isinstance(output, Mapping) else None
    if not isinstance(trace, Mapping) or not isinstance(decision, Mapping):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_unaccepted")
    if (
        trace.get("contract_version") != COMPETITION_MULTI_AGENT_CONTRACT_VERSION
        or trace.get("generation_task_id") != task.id
        or trace.get("data_scope") != COMPETITION_DATA_SCOPE
        or trace.get("execution_mode") != "real_provider"
        or trace.get("provider_role") != "generation"
        or trace.get("state") != "FINALIZED"
        or trace.get("accepted") is not True
        or decision.get("contract_version")
        != COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION
        or decision.get("state") != "FINALIZED"
        or decision.get("verdict") != "accept"
        or decision.get("can_start_learning") is not True
        or decision.get("accepted") is not True
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_unaccepted")
    if (
        decision.get("trace_sha256") != canonical_sha256(dict(trace))
        or decision.get("evidence_sha256") != trace.get("evidence_sha256")
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
    _assert_multi_agent_call_trace(trace)
    multi_task_id = trace.get("multi_agent_task_id")
    if isinstance(multi_task_id, bool) or not isinstance(multi_task_id, int):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
    if decision.get("multi_agent_task_id") != multi_task_id:
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
    multi_task = db.get(MultiAgentTask, multi_task_id)
    if (
        multi_task is None
        or multi_task.generation_task_id != task.id
        or multi_task.state != "FINALIZED"
        or multi_task.data_scope != COMPETITION_DATA_SCOPE
        or multi_task.execution_mode != "real_provider"
        or multi_task.provider_role != "generation"
        or int(multi_task.budget_used or 0) != _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        or int(multi_task.budget_limit or 0) != _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_unaccepted")
    arbitration = db.scalar(
        select(MultiAgentArbitration)
        .where(
            MultiAgentArbitration.task_id == multi_task.id,
            MultiAgentArbitration.arbitration_id == trace.get("arbitration_id"),
        )
        .order_by(MultiAgentArbitration.id.desc())
    )
    if (
        arbitration is None
        or arbitration.input_complete is not True
        or arbitration.verdict != "accept"
        or arbitration.can_start_learning is not True
        or arbitration.data_scope != COMPETITION_DATA_SCOPE
        or arbitration.execution_mode != "real_provider"
        or arbitration.provider_role != "generation"
        or len(arbitration.consumed_proposal_ids or []) != 3
        or len(arbitration.consumed_critique_ids or []) != 3
        or len(arbitration.consumed_vote_ids or []) != 3
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_unaccepted")
    chunks = _resolve_canonical_chunks(db, trace=trace)
    return trace, decision, chunks


def _assert_multi_agent_call_trace(trace: Mapping[str, Any]) -> None:
    calls = trace.get("calls")
    if (
        not isinstance(calls, Sequence)
        or isinstance(calls, (str, bytes, bytearray))
        or any(not isinstance(item, Mapping) for item in calls)
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
    physical_dispatches = _nonnegative_int(trace.get("physical_dispatches"))
    logical_actions = _nonnegative_int(trace.get("logical_actions"))
    repair_dispatches = _nonnegative_int(trace.get("repair_dispatches"))
    legacy_clean_trace = (
        "logical_actions" not in trace
        and "repair_dispatches" not in trace
        and physical_dispatches == _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        and len(calls) == _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
    )
    if legacy_clean_trace:
        logical_actions = _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        repair_dispatches = 0
    if (
        logical_actions != _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        or repair_dispatches < 0
        or repair_dispatches > _COMPETITION_MAX_MODEL_REPAIRS
        or physical_dispatches != len(calls)
        or physical_dispatches != logical_actions + repair_dispatches
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
    phase_counts: dict[str, int] = {phase: 0 for phase in _EXPECTED_MULTI_AGENT_PHASES}
    provider_values: set[str] = set()
    model_values: set[str] = set()
    call_ids: set[str] = set()
    initial_actions: dict[str, tuple[str, str]] = {}
    repaired_actions: dict[str, tuple[str, str]] = {}
    for raw_call in calls:
        phase = str(raw_call.get("phase") or "")
        role = _nonempty_text(raw_call.get("participant_role"))
        call_id = _nonempty_text(raw_call.get("participant_call_id"))
        provider = _nonempty_text(raw_call.get("provider"))
        model = _nonempty_text(raw_call.get("model"))
        usage = raw_call.get("usage")
        invocation_kind = _nonempty_text(raw_call.get("invocation_kind"))
        if invocation_kind is None and repair_dispatches == 0:
            invocation_kind = "initial"
        protocol_action_id = _nonempty_text(raw_call.get("protocol_action_id"))
        if protocol_action_id is None and invocation_kind == "initial" and repair_dispatches == 0:
            protocol_action_id = call_id
        if (
            phase not in phase_counts
            or role is None
            or call_id is None
            or call_id in call_ids
            or invocation_kind not in {"initial", "repair"}
            or protocol_action_id is None
            or provider is None
            or model is None
            or raw_call.get("outcome") != "response_received"
            or raw_call.get("failure_code") is not None
            or raw_call.get("fallback_used") is not False
            or _nonnegative_int(raw_call.get("attempt_count")) != 1
            or _nonnegative_int(raw_call.get("retry_count")) != 0
            or not _valid_usage(usage)
        ):
            raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")
        call_ids.add(call_id)
        if invocation_kind == "initial":
            if protocol_action_id in initial_actions:
                raise CompetitionDemoFeedbackRejected(
                    "competition_feedback_multi_agent_trace_invalid"
                )
            initial_actions[protocol_action_id] = (phase, role)
            phase_counts[phase] += 1
        else:
            if protocol_action_id in repaired_actions:
                raise CompetitionDemoFeedbackRejected(
                    "competition_feedback_multi_agent_trace_invalid"
                )
            repaired_actions[protocol_action_id] = (phase, role)
        provider_values.add(provider)
        model_values.add(model)
    repairs_are_paired = all(
        initial_actions.get(action_id) == phase_and_role
        for action_id, phase_and_role in repaired_actions.items()
    )
    if (
        phase_counts != _EXPECTED_MULTI_AGENT_PHASES
        or len(initial_actions) != _EXPECTED_MULTI_AGENT_LOGICAL_ACTIONS
        or len(repaired_actions) != repair_dispatches
        or not repairs_are_paired
        or len(provider_values) != 1
        or len(model_values) != 1
        or trace.get("provider") not in provider_values
        or trace.get("model") not in model_values
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_multi_agent_trace_invalid")


def _valid_usage(value: Any) -> bool:
    if not isinstance(value, Mapping) or value.get("usage_complete") is not True:
        return False
    input_tokens = _nonnegative_int(value.get("input_tokens"))
    output_tokens = _nonnegative_int(value.get("output_tokens"))
    total_tokens = _nonnegative_int(value.get("total_tokens"))
    return input_tokens >= 0 and output_tokens >= 0 and total_tokens == input_tokens + output_tokens


def _resolve_canonical_chunks(
    db: Session,
    *,
    trace: Mapping[str, Any],
) -> tuple[CanonicalChunk, ...]:
    evidence = trace.get("evidence")
    if not isinstance(evidence, Sequence) or isinstance(evidence, (str, bytes, bytearray)):
        raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
    expected_evidence_hash = canonical_sha256(
        {
            "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
            "evidence": [dict(item) for item in evidence if isinstance(item, Mapping)],
        }
    )
    if (
        not evidence
        or len([item for item in evidence if isinstance(item, Mapping)]) != len(evidence)
        or trace.get("evidence_sha256") != expected_evidence_hash
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
    resolved: list[CanonicalChunk] = []
    identities: set[tuple[int, str, str]] = set()
    for raw_evidence in evidence:
        assert isinstance(raw_evidence, Mapping)
        canonical_chunk_id = raw_evidence.get("canonical_chunk_id")
        if isinstance(canonical_chunk_id, bool) or not isinstance(canonical_chunk_id, int):
            raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
        row = db.get(CanonicalChunk, canonical_chunk_id)
        if (
            row is None
            or raw_evidence.get("evidence_ref") != f"canonical_chunk:{row.id}"
            or raw_evidence.get("knowledge_base_id") != COMPETITION_KNOWLEDGE_BASE_ID
            or raw_evidence.get("knowledge_base_version") != COMPETITION_FIXTURE_VERSION
            or raw_evidence.get("chunk_id") != row.chunk_id
            or raw_evidence.get("chunk_version") != row.chunk_version
            or raw_evidence.get("content_sha256") != row.content_sha256
            or row.knowledge_base_id != COMPETITION_KNOWLEDGE_BASE_ID
            or row.knowledge_base_version != COMPETITION_FIXTURE_VERSION
            or row.data_scope != COMPETITION_DATA_SCOPE
            or row.verification_status != "verified"
        ):
            raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
        identity = (row.id, row.chunk_version, row.content_sha256)
        if identity in identities:
            raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
        identities.add(identity)
        resolved.append(row)
    return tuple(resolved)


def _select_approved_demo_mapping(
    db: Session,
    *,
    course: Course,
) -> tuple[QuestionKnowledgePointMapping, CourseTestItem, KnowledgePoint]:
    rows = db.execute(
        select(QuestionKnowledgePointMapping, CourseTestItem, KnowledgePoint)
        .join(
            CourseTestItem,
            CourseTestItem.id == QuestionKnowledgePointMapping.course_test_item_id,
        )
        .join(KnowledgePoint, KnowledgePoint.id == QuestionKnowledgePointMapping.knowledge_point_id)
        .where(
            QuestionKnowledgePointMapping.course_id == course.id,
            QuestionKnowledgePointMapping.data_scope == COMPETITION_DATA_SCOPE,
            QuestionKnowledgePointMapping.review_status == "approved",
            KnowledgePoint.data_scope == COMPETITION_DATA_SCOPE,
            KnowledgePoint.status == "active",
        )
        .order_by(CourseTestItem.id, QuestionKnowledgePointMapping.mapping_version.desc(), QuestionKnowledgePointMapping.id)
    ).all()
    for mapping, item, point in rows:
        if (
            item.course_id != course.id
            or mapping.course_test_item_id != item.id
            or mapping.knowledge_point_id != point.id
            or mapping.formal_gate_refs is not None
            or float(mapping.weight or 0) <= 0
        ):
            continue
        question_hash, reference_hash, scoring_hash, grading_mode = _item_contract(item)
        if (
            mapping.question_sha256 == question_hash
            and mapping.reference_answer_sha256 == reference_hash
            and mapping.scoring_rule_sha256 == scoring_hash
            and mapping.grading_mode == grading_mode
        ):
            return mapping, item, point
    raise CompetitionDemoFeedbackRejected("competition_feedback_demo_mapping_required")


def _item_contract(item: CourseTestItem) -> tuple[str, str | None, str, str]:
    answer = str(item.answer or "").strip()
    return (
        sha256(str(item.question or "").encode("utf-8")).hexdigest(),
        sha256(answer.encode("utf-8")).hexdigest() if answer else None,
        sha256(
            json.dumps(
                {
                    "question_type": str(item.question_type or ""),
                    "options": item.options if isinstance(item.options, list) else [],
                    "score": item.score,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
        "option_match"
        if str(item.question_type or "").strip() in {"single_choice", "multiple_choice"}
        else "automatic_exact",
    )


def _receipt_payload(target: _FeedbackTarget) -> dict[str, Any]:
    return {
        "contract_version": COMPETITION_DEMO_FEEDBACK_CONTRACT_VERSION,
        "receipt_kind": COMPETITION_FEEDBACK_KIND,
        "server_owned": True,
        "generation_task_id": target.task.id,
        "course_id": target.course.id,
        "persona": target.persona,
        "data_scope": COMPETITION_DATA_SCOPE,
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "feedback_input": {
            "kind": COMPETITION_FEEDBACK_KIND,
            "is_correct": False,
            "data_classification": "synthetic_only",
        },
        "generation_source_sha256": canonical_sha256(dict(target.source_summary)),
        "multi_agent_evidence_sha256": target.decision_trace["evidence_sha256"],
        "multi_agent_trace_sha256": target.decision["trace_sha256"],
        "used_chunk_refs": [_used_chunk_ref(chunk) for chunk in target.canonical_chunks],
    }


def _used_chunk_ref(chunk: CanonicalChunk) -> dict[str, str]:
    metadata = chunk.metadata_payload if isinstance(chunk.metadata_payload, Mapping) else {}
    document_title = _nonempty_text(metadata.get("document_title")) or chunk.source_path
    headings = [
        str(item).strip()
        for item in (chunk.heading_path or [])
        if isinstance(item, str) and item.strip()
    ]
    heading = " / ".join(headings) or chunk.source_path
    excerpt = _nonempty_text(chunk.excerpt) or _nonempty_text(chunk.content)
    if excerpt is None:
        raise CompetitionDemoFeedbackRejected("competition_feedback_canonical_evidence_invalid")
    return {
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "content_sha256": chunk.content_sha256,
        "document_title": document_title,
        "heading": heading,
        "excerpt": excerpt[:800],
        "source_label": f"verified canonical source: {chunk.knowledge_base_id}",
    }


def _get_or_create_receipt(
    db: Session,
    *,
    target: _FeedbackTarget,
    request_key: str,
    receipt_payload: Mapping[str, Any],
) -> tuple[TutorSession, TutorRequest, TutorGroundingReceipt]:
    request = db.scalar(
        select(TutorRequest).where(
            TutorRequest.user_id == target.task.user_id,
            TutorRequest.course_id == target.course.id,
            TutorRequest.client_request_id == request_key,
        )
    )
    expected_hash = canonical_sha256(dict(receipt_payload))
    if request is not None:
        session = db.get(TutorSession, request.session_id)
        receipt = db.scalar(select(TutorGroundingReceipt).where(TutorGroundingReceipt.request_id == request.id))
        if (
            session is None
            or session.user_id != target.task.user_id
            or session.course_id != target.course.id
            or request.status != "success"
            or receipt is None
            or receipt.contract_version != COMPETITION_DEMO_FEEDBACK_CONTRACT_VERSION
            or receipt.receipt_sha256 != expected_hash
            or canonical_sha256(dict(receipt.receipt_payload or {})) != expected_hash
            or dict(receipt.receipt_payload or {}) != dict(receipt_payload)
        ):
            raise CompetitionDemoFeedbackRejected("competition_feedback_existing_receipt_invalid")
        return session, request, receipt

    now = datetime.now(UTC)
    session = TutorSession(
        user_id=target.task.user_id,
        course_id=target.course.id,
        title="Competition synthetic fixture feedback",
        status="active",
        provider_request_count=0,
        effective_input_tokens=0,
        effective_output_tokens=0,
        effective_cost_micros=0,
        currency="CNY",
        pricing_version="synthetic_fixture_no_dispatch",
        usage_complete=True,
    )
    db.add(session)
    db.flush()
    request = TutorRequest(
        user_id=target.task.user_id,
        course_id=target.course.id,
        client_request_id=request_key,
        session_id=session.id,
        status="success",
        http_status=200,
        completed_at=now,
    )
    db.add(request)
    db.flush()
    receipt = TutorGroundingReceipt(
        request_id=request.id,
        assistant_message_id=None,
        contract_version=COMPETITION_DEMO_FEEDBACK_CONTRACT_VERSION,
        receipt_payload=dict(receipt_payload),
        receipt_sha256=expected_hash,
    )
    db.add(receipt)
    db.flush()
    return session, request, receipt


def _canonical_evidence_refs(
    *,
    receipt: TutorGroundingReceipt,
    chunks: Sequence[CanonicalChunk],
) -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "evidence_type": "canonical_chunk",
            "grounding_receipt_id": receipt.id,
            "grounding_receipt_sha256": receipt.receipt_sha256,
            "chunk_id": chunk.chunk_id,
            "chunk_version": chunk.chunk_version,
            "content_sha256": chunk.content_sha256,
        }
        for chunk in chunks
    )


def _assert_feedback_event(
    *,
    event: LearningEvent,
    target: _FeedbackTarget,
    event_key: str,
    receipt: TutorGroundingReceipt,
) -> None:
    payload = event.event_payload if isinstance(event.event_payload, Mapping) else {}
    evidence = event.evidence_payload if isinstance(event.evidence_payload, Mapping) else {}
    refs = evidence.get("evidence_refs") if isinstance(evidence, Mapping) else None
    if (
        event.user_id != target.task.user_id
        or event.course_id != target.course.id
        or event.event_type != "learning_observation"
        or event.idempotency_key != event_key
        or event.reason != COMPETITION_FEEDBACK_REASON
        or event.source != COMPETITION_SERVER_EVENT_SOURCE
        or event.execution_mode != "real_provider"
        or event.fallback_used
        or payload.get("observed_value") != "synthetic_fixture_feedback_wrong_answer"
        or payload.get("reason_code") != COMPETITION_FEEDBACK_REASON
        or not isinstance(refs, Sequence)
        or isinstance(refs, (str, bytes, bytearray))
        or not refs
        or any(
            not isinstance(ref, Mapping)
            or ref.get("grounding_receipt_id") != receipt.id
            or ref.get("grounding_receipt_sha256") != receipt.receipt_sha256
            for ref in refs
        )
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_existing_event_invalid")


def _get_or_create_truth(
    db: Session,
    *,
    target: _FeedbackTarget,
    event: LearningEvent,
    truth_key: str,
) -> LearningEventTruth:
    existing = db.scalar(
        select(LearningEventTruth).where(LearningEventTruth.learning_event_id == event.id)
    )
    if existing is not None:
        _assert_truth(existing, target=target, event=event, truth_key=truth_key)
        linked_mapping_ids = set(
            db.scalars(
                select(LearningEventTruthMapping.question_mapping_id).where(
                    LearningEventTruthMapping.learning_event_truth_id == existing.id
                )
            ).all()
        )
        if linked_mapping_ids != {target.mapping.id}:
            raise CompetitionDemoFeedbackRejected("competition_feedback_existing_truth_invalid")
        return existing
    truth = LearningEventTruth(
        learning_event_id=event.id,
        user_id=target.task.user_id,
        course_id=target.course.id,
        data_scope=COMPETITION_DATA_SCOPE,
        execution_mode="real_provider",
        provider_role="generation",
        event_kind="assessment",
        occurred_at=datetime.now(UTC),
        stable_event_key=truth_key,
        source_submission_id=None,
        course_test_item_id=target.item.id,
        question_sha256=target.mapping.question_sha256,
        reference_answer_sha256=target.mapping.reference_answer_sha256,
        scoring_rule_sha256=target.mapping.scoring_rule_sha256,
        grading_mode=target.mapping.grading_mode,
        is_correct=False,
        qualification_status="eligible",
        eligibility_reason_code="competition_synthetic_fixture_feedback_verified",
        formal_gate_refs=None,
    )
    db.add(truth)
    db.flush()
    db.add(
        LearningEventTruthMapping(
            learning_event_truth_id=truth.id,
            question_mapping_id=target.mapping.id,
        )
    )
    db.flush()
    return truth


def _assert_truth(
    truth: LearningEventTruth,
    *,
    target: _FeedbackTarget,
    event: LearningEvent,
    truth_key: str,
) -> None:
    if (
        truth.user_id != target.task.user_id
        or truth.course_id != target.course.id
        or truth.learning_event_id != event.id
        or truth.data_scope != COMPETITION_DATA_SCOPE
        or truth.execution_mode != "real_provider"
        or truth.provider_role != "generation"
        or truth.event_kind != "assessment"
        or truth.stable_event_key != truth_key
        or truth.course_test_item_id != target.item.id
        or truth.question_sha256 != target.mapping.question_sha256
        or truth.reference_answer_sha256 != target.mapping.reference_answer_sha256
        or truth.scoring_rule_sha256 != target.mapping.scoring_rule_sha256
        or truth.grading_mode != target.mapping.grading_mode
        or truth.is_correct is not False
        or truth.qualification_status != "eligible"
        or truth.eligibility_reason_code != "competition_synthetic_fixture_feedback_verified"
        or truth.formal_gate_refs is not None
    ):
        raise CompetitionDemoFeedbackRejected("competition_feedback_existing_truth_invalid")


def _request_key(task_id: int) -> str:
    return f"competition-synthetic-feedback:t{task_id}:v1"


def _event_key(task_id: int, item_id: int) -> str:
    return f"competition-synthetic-feedback:task:{task_id}:item:{item_id}"


def _truth_key(task_id: int, item_id: int) -> str:
    return f"competition:synthetic-feedback:v1:task:{task_id}:item:{item_id}"


def _same_text(left: object, right: object) -> bool:
    return _nonempty_text(left) is not None and _nonempty_text(left) == _nonempty_text(right)


def _nonempty_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool):
        return -1
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return -1
    return parsed if parsed >= 0 else -1
