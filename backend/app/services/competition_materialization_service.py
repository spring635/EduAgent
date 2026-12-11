"""Server-owned artifact materialization for the competition-local RAG demo.

This is intentionally a narrow non-formal bridge.  It turns already-completed
real-Provider generation-stage outputs into the existing Phase 4 resource
package and its legacy Typed Block / Scene / Action projection.  It never
opens a transport, invokes the formal gate, writes a sidecar, or creates a
formal mastery mapping.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.knowledge import CanonicalChunk, IndexDocumentVersion
from app.models.scene import Scene as SceneRow
from app.models.scene import SceneAction, SceneRevision
from app.services.course_variant import PREVIEW_GENERATION_MODE, PREVIEW_VARIANT, metadata_from_task
from app.services.competition_planning_evidence_service import (
    CompetitionPlanningEvidenceError,
    valid_competition_planning_evidence_receipt,
    verify_competition_planning_evidence,
)
from app.services.competition_assessment_evidence_service import (
    CompetitionAssessmentEvidenceError,
    verify_competition_assessment_evidence,
)
from app.services.generation_source_service import (
    REQUIRED_LLM_STAGES,
    canonical_stage_code,
    generation_source_for_task,
)
from app.services.mastery_projection_service import materialize_course_mastery_mappings
from app.services.knowledge_runtime_service import database_knowledge_authority
from app.services.personalized_rag_quality_service import (
    evaluate_personalized_rag_quality,
)
from app.services.personalized_rag_resource_service import (
    build_rag_package_from_agent_outputs,
)
from app.services.personalized_rag_storage_service import (
    PersistedRagResourceIds,
    persist_personalized_rag_package,
)


COMPETITION_MATERIALIZATION_CONTRACT_VERSION = "competition.materialization.v1"
COMPETITION_TASK_PROVENANCE_KEY = "_competition_demo"
COMPETITION_TASK_PROVENANCE_CONTRACT_VERSION = "eduagent.competition-demo.v1"
COMPETITION_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_FIXTURE_VERSION = "competition-rag-v1"
COMPETITION_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
COMPETITION_DATA_SCOPE = "demo"
COMPETITION_INDEX_KEY = "competition-keyword-v1"
_COMPETITION_DECISION_CONTRACT_VERSION = "competition.multi-agent.decision.v1"
_COMPETITION_MAX_MODEL_REPAIRS = 6
_COMPETITION_QUALITY_PROFILE = "competition.real-provider.quality.v1"
_COMPETITION_PERSONA_SEGMENTS = {
    "beginner_student": "beginner",
    "backend_developer": "backend_developer",
    "knowledge_operator": "knowledge_operator",
}
_VALID_SEGMENTS = frozenset({"beginner", "backend_developer", "knowledge_operator"})


class CompetitionMaterializationRejected(ValueError):
    """Raised when a record cannot become a competition-local learning artifact."""


def build_competition_task_provenance() -> dict[str, str]:
    """Return the server-owned provenance marker required by this bridge.

    Callers must add this return value to ``GenerationTask.generation_options``
    before the worker starts.  It deliberately contains no Provider credential,
    prompt, or result text.
    """

    return {
        "contract_version": COMPETITION_TASK_PROVENANCE_CONTRACT_VERSION,
        "data_scope": COMPETITION_DATA_SCOPE,
        "fixture_family": COMPETITION_FIXTURE_FAMILY,
        "fixture_version": COMPETITION_FIXTURE_VERSION,
    }


def materialize_competition_demo_artifacts(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    course: Course,
    context: Mapping[str, Any],
) -> dict[str, Any]:
    """Persist one vetted competition-local package without a Provider call.

    The caller owns the outer transaction.  All validation happens before the
    nested write transaction; any later invariant failure rolls back the
    package, legacy projections, mappings, and report together.
    """

    _assert_owned_demo_task(task=task, goal=goal, course=course)
    normalized_context = _required_mapping(context, "context")
    planning = _required_mapping(normalized_context.get("planning"), "planning")
    retrieval = _required_mapping(normalized_context.get("retrieval"), "retrieval")
    authority = database_knowledge_authority(
        db,
        knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
        data_scope=COMPETITION_DATA_SCOPE,
        index_key=COMPETITION_INDEX_KEY,
        bootstrap_if_missing=False,
        detect_source_drift=False,
    )
    try:
        planning_evidence = verify_competition_planning_evidence(
            db,
            task=task,
            planning=planning,
            retrieval=retrieval,
            authority=authority,
        )
    except CompetitionPlanningEvidenceError as exc:
        raise CompetitionMaterializationRejected(str(exc)) from None
    canonical_evidence = _resolve_verified_canonical_retrieval(
        db,
        task=task,
        planning=planning,
        proof=planning_evidence,
    )
    assessment_stage = _required_mapping(
        normalized_context.get("practice_test"),
        "practice_test",
    )
    assessment = _required_mapping(
        assessment_stage.get("assessment"),
        "assessment",
    )
    try:
        assessment_evidence_receipt = verify_competition_assessment_evidence(
            assessment=assessment,
            planning_receipt=planning_evidence["receipt"],
            verified_chunks=planning_evidence["retrieved_chunks"],
        )
    except CompetitionAssessmentEvidenceError as exc:
        raise CompetitionMaterializationRejected(str(exc)) from None
    generation_source = _assert_real_llm_generation(db, task=task)
    _assert_accepted_review_and_decision(normalized_context)

    package = _build_real_llm_package(
        normalized_context,
        generation_source=generation_source,
        canonical_evidence=canonical_evidence,
    )
    expected_segment = _competition_expected_segment(task)
    if package.handout.learner_segment != expected_segment:
        raise CompetitionMaterializationRejected(
            "competition_materialization_persona_mismatch"
        )
    quality = evaluate_personalized_rag_quality(
        package,
        persona_validation_profile="competition_live",
    )
    if quality.status == "rejected" or quality.can_start is not True:
        raise CompetitionMaterializationRejected(
            "competition_materialization_quality_rejected"
        )

    with db.begin_nested():
        resource_ids = persist_personalized_rag_package(
            db,
            course=course,
            user_id=task.user_id,
            package=package,
            materialization_mode="legacy",
        )
        db.flush()

        mastery_mappings = materialize_course_mastery_mappings(
            db,
            course_id=course.id,
            data_scope=COMPETITION_DATA_SCOPE,
            review_status="approved",
        )
        mapping_count = sum(len(items) for items in mastery_mappings.values())
        if mapping_count < 1:
            raise CompetitionMaterializationRejected(
                "competition_materialization_demo_mapping_required"
            )

        # The live review and the finalized multi-agent decision are the
        # approval authorities for this demo course.  Optional package-quality
        # advisories remain explicit in the receipt but do not impersonate a
        # rejected review or prevent a startable course from materializing.
        course.review_status = "approved"
        report = _persist_demo_review_report(
            db,
            course=course,
            task=task,
            context=normalized_context,
            canonical_evidence=canonical_evidence,
        )
        db.flush()
        scene_action_proof = _collect_scene_action_proof(db, course_id=course.id)
        if not scene_action_proof:
            raise CompetitionMaterializationRejected(
                "competition_materialization_scene_action_proof_missing"
            )

    return {
        "contract_version": COMPETITION_MATERIALIZATION_CONTRACT_VERSION,
        "data_scope": COMPETITION_DATA_SCOPE,
        "formal_gate": "NOT_VERIFIED",
        "resource_ids": _resource_ids_payload(resource_ids),
        "review_report_id": report.id,
        "demo_mastery_mapping_count": mapping_count,
        "canonical_evidence": canonical_evidence,
        "competition_evidence_coverage": dict(planning_evidence["receipt"]),
        "competition_assessment_evidence": dict(assessment_evidence_receipt),
        "scene_action_proof": scene_action_proof,
        "model_repair_count": _nonnegative_int(task.model_repair_count),
        "quality_profile": _COMPETITION_QUALITY_PROFILE,
        "materialization_quality": quality.model_dump(mode="json"),
        "learner_segment": expected_segment,
        "materialization_adaptations": _competition_materialization_adaptations(
            normalized_context
        ),
    }


def _assert_owned_demo_task(
    *,
    task: GenerationTask,
    goal: LearningGoal,
    course: Course,
) -> None:
    if (
        task.id is None
        or goal.id is None
        or course.id is None
        or task.user_id != goal.user_id
        or course.user_id != task.user_id
        or task.learning_goal_id != goal.id
        or course.generation_task_id != task.id
        or (
            task.result_course_id is not None
            and int(task.result_course_id) != int(course.id)
        )
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_task_ownership_invalid"
        )
    # This bridge is intentionally usable only inside the ordinary finalization
    # transaction, after all required AgentLogs have completed but before the
    # task transitions to its terminal ``completed`` state.  That prevents an
    # internal caller from appending a second demo package to a historical task.
    if str(task.status or "").strip().lower() != "running":
        raise CompetitionMaterializationRejected(
            "competition_materialization_task_not_finalizing"
        )
    metadata = metadata_from_task(task)
    if metadata["course_variant"] != PREVIEW_VARIANT:
        raise CompetitionMaterializationRejected(
            "competition_materialization_preview_variant_required"
        )
    if metadata["generation_mode"] != PREVIEW_GENERATION_MODE:
        raise CompetitionMaterializationRejected(
            "competition_materialization_preview_mode_required"
        )
    options = task.generation_options if isinstance(task.generation_options, Mapping) else {}
    provenance = options.get(COMPETITION_TASK_PROVENANCE_KEY)
    if not isinstance(provenance, Mapping):
        raise CompetitionMaterializationRejected(
            "competition_materialization_task_provenance_required"
        )
    if provenance.get("data_scope") != COMPETITION_DATA_SCOPE:
        raise CompetitionMaterializationRejected(
            "competition_materialization_demo_scope_required"
        )
    expected = build_competition_task_provenance()
    if any(provenance.get(key) != value for key, value in expected.items()):
        raise CompetitionMaterializationRejected(
            "competition_materialization_task_provenance_required"
        )


def _assert_real_llm_generation(
    db: Session,
    *,
    task: GenerationTask,
) -> Mapping[str, Any]:
    summary = generation_source_for_task(db, task, output_complete=True)
    task_repair_count = _nonnegative_int(task.model_repair_count)
    task_repair_limit = _nonnegative_int(task.model_repair_limit)
    summary_repair_count = _nonnegative_int(summary.get("repair_count"))
    if (
        summary.get("content_source") != "real_llm"
        or summary.get("execution_mode") != "live"
        or summary.get("output_complete") is not True
        or summary.get("fallback_used") is True
        or summary.get("seed_involved") is True
        or summary.get("synthetic_trace") is True
        or task_repair_limit < 0
        or task_repair_limit > _COMPETITION_MAX_MODEL_REPAIRS
        or task_repair_count < 0
        or task_repair_count > task_repair_limit
        or summary_repair_count != task_repair_count
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_real_llm_required"
        )
    breakdown = summary.get("source_breakdown")
    if not isinstance(breakdown, Mapping):
        raise CompetitionMaterializationRejected(
            "competition_materialization_real_llm_required"
        )
    stage_logs = list(
        db.scalars(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.status == "success",
            )
        )
    )
    observed_repair_total = 0
    for stage_code in REQUIRED_LLM_STAGES:
        receipt = breakdown.get(stage_code)
        matching_logs = [
            log
            for log in stage_logs
            if canonical_stage_code(log.agent_key) == stage_code
        ]
        if len(matching_logs) != 1:
            raise CompetitionMaterializationRejected(
                "competition_materialization_real_llm_required"
            )
        output_data = matching_logs[0].output_data
        agent_meta = (
            output_data.get("_agent_meta") if isinstance(output_data, Mapping) else None
        )
        raw_repair_count = (
            agent_meta.get("repair_count") if isinstance(agent_meta, Mapping) else None
        )
        if (
            isinstance(raw_repair_count, bool)
            or not isinstance(raw_repair_count, int)
            or raw_repair_count < 0
            or not isinstance(receipt, Mapping)
            or not _is_live_llm_receipt(
                receipt,
                expected_repair_count=raw_repair_count,
            )
        ):
            raise CompetitionMaterializationRejected(
                "competition_materialization_real_llm_required"
            )
        observed_repair_total += raw_repair_count
    if observed_repair_total != task_repair_count:
        raise CompetitionMaterializationRejected(
            "competition_materialization_real_llm_required"
        )
    return summary


def _is_live_llm_receipt(
    value: Mapping[str, Any],
    *,
    expected_repair_count: int,
) -> bool:
    return (
        value.get("source") == "llm"
        and value.get("execution_mode") == "live"
        and bool(value.get("provider"))
        and bool(value.get("model"))
        and _nonnegative_int(value.get("final_attempt_count")) > 0
        and _nonnegative_int(value.get("retry_count")) == 0
        and _nonnegative_int(value.get("repair_count")) == expected_repair_count
        and value.get("fallback_used") is False
        and value.get("output_complete") is True
        and value.get("contributes_to_result") is True
        and value.get("synthetic_trace") is False
    )


def _resolve_verified_canonical_retrieval(
    db: Session,
    *,
    task: GenerationTask,
    planning: Mapping[str, Any],
    proof: Mapping[str, Any],
) -> list[dict[str, Any]]:
    binding = _required_mapping(proof.get("binding"), "planning_evidence.binding")
    receipt = _required_mapping(proof.get("receipt"), "planning_evidence.receipt")
    retrieval = _required_mapping(proof, "planning_evidence")
    options = (
        task.generation_options
        if isinstance(task.generation_options, Mapping)
        else {}
    )
    marker = options.get(COMPETITION_TASK_PROVENANCE_KEY)
    task_binding = (
        marker.get("knowledge_binding") if isinstance(marker, Mapping) else None
    )
    if (
        not isinstance(task_binding, Mapping)
        or dict(task_binding) != dict(binding)
        or planning.get("competition_evidence_coverage") != receipt
        or not valid_competition_planning_evidence_receipt(receipt)
        or binding.get("knowledge_base_id") != COMPETITION_KNOWLEDGE_BASE_ID
        or binding.get("knowledge_base_version") != COMPETITION_FIXTURE_VERSION
        or binding.get("data_scope") != COMPETITION_DATA_SCOPE
        or binding.get("index_key") != COMPETITION_INDEX_KEY
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )
    index_version_id = binding.get("index_version_id")
    if (
        isinstance(index_version_id, bool)
        or not isinstance(index_version_id, int)
        or index_version_id < 1
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )
    raw_chunks = retrieval.get("retrieved_chunks")
    if not isinstance(raw_chunks, Sequence) or isinstance(raw_chunks, (str, bytes, bytearray)):
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )

    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw_chunk in raw_chunks:
        if not isinstance(raw_chunk, Mapping):
            raise CompetitionMaterializationRejected(
                "competition_materialization_canonical_retrieval_required"
            )
        chunk_id = _required_text(raw_chunk.get("chunk_id"))
        chunk_version = _required_text(raw_chunk.get("chunk_version"))
        content_sha256 = _required_text(raw_chunk.get("content_sha256"))
        if (
            raw_chunk.get("knowledge_base_id") != COMPETITION_KNOWLEDGE_BASE_ID
            or raw_chunk.get("knowledge_base_version") != COMPETITION_FIXTURE_VERSION
            or raw_chunk.get("verification_status") != "verified"
            or not _empty_verification_reasons(
                raw_chunk.get("verification_reasons")
            )
        ):
            raise CompetitionMaterializationRejected(
                "competition_materialization_canonical_retrieval_required"
            )
        identity = (chunk_id, chunk_version)
        if identity in seen:
            continue
        row = db.scalar(
            select(CanonicalChunk)
            .join(
                IndexDocumentVersion,
                IndexDocumentVersion.document_version_id
                == CanonicalChunk.document_version_id,
            )
            .where(
                IndexDocumentVersion.index_version_id == index_version_id,
                CanonicalChunk.knowledge_base_id == COMPETITION_KNOWLEDGE_BASE_ID,
                CanonicalChunk.knowledge_base_version == COMPETITION_FIXTURE_VERSION,
                CanonicalChunk.data_scope == COMPETITION_DATA_SCOPE,
                CanonicalChunk.chunk_id == chunk_id,
                CanonicalChunk.chunk_version == chunk_version,
                CanonicalChunk.content_sha256 == content_sha256,
                CanonicalChunk.verification_status == "verified",
            )
        )
        if row is None or not _empty_verification_reasons(row.verification_reasons):
            raise CompetitionMaterializationRejected(
                "competition_materialization_canonical_retrieval_required"
            )
        seen.add(identity)
        evidence.append(
            {
                "canonical_chunk_id": row.id,
                "chunk_id": row.chunk_id,
                "chunk_version": row.chunk_version,
                "content_sha256": row.content_sha256,
                "knowledge_base_id": row.knowledge_base_id,
                "knowledge_base_version": row.knowledge_base_version,
            }
        )
    if not evidence:
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )
    return evidence


def _assert_accepted_review_and_decision(context: Mapping[str, Any]) -> None:
    review = _required_mapping(context.get("review"), "review")
    if (
        str(review.get("review_status") or "").strip().lower()
        not in {"approved", "passed", "pass"}
        or str(review.get("quality_status") or "").strip().lower()
        not in {"approved", "passed", "pass"}
        or str(review.get("risk_level") or "").strip().lower() != "low"
        or review.get("can_start_learning") is not True
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_review_not_approved"
        )
    decision = _required_mapping(context.get("decision"), "decision")
    if (
        decision.get("contract_version") != _COMPETITION_DECISION_CONTRACT_VERSION
        or decision.get("state") != "FINALIZED"
        or decision.get("accepted") is not True
        or decision.get("verdict") != "accept"
        or decision.get("can_start_learning") is not True
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_decision_not_accepted"
        )


def _competition_expected_segment(task: GenerationTask) -> str:
    options = task.generation_options if isinstance(task.generation_options, Mapping) else {}
    provenance = options.get(COMPETITION_TASK_PROVENANCE_KEY)
    persona = (
        str(provenance.get("persona") or "").strip()
        if isinstance(provenance, Mapping)
        else ""
    )
    segment = _COMPETITION_PERSONA_SEGMENTS.get(persona)
    if segment is None:
        raise CompetitionMaterializationRejected(
            "competition_materialization_persona_mismatch"
        )
    return segment


def _competition_materialization_adaptations(
    context: Mapping[str, Any],
) -> dict[str, Any]:
    planning = context.get("planning")
    compaction = (
        planning.get("competition_compaction")
        if isinstance(planning, Mapping)
        else None
    )
    adaptation_count = (
        _nonnegative_int(compaction.get("disambiguated_chapter_goal_count"))
        if isinstance(compaction, Mapping)
        else 0
    )
    return {
        "policy_version": "competition.materialization-adaptation.v1",
        "chapter_goal_disambiguation_count": max(0, adaptation_count),
    }


def _build_real_llm_package(
    context: Mapping[str, Any],
    *,
    generation_source: Mapping[str, Any],
    canonical_evidence: Sequence[Mapping[str, Any]],
):
    planning = _required_mapping(context.get("planning"), "planning")
    generation = _required_mapping(context.get("course_generation"), "course_generation")
    assessment_stage = _required_mapping(context.get("practice_test"), "practice_test")
    contents_value = generation.get("chapter_contents")
    if not isinstance(contents_value, Sequence) or isinstance(
        contents_value, (str, bytes, bytearray)
    ):
        raise CompetitionMaterializationRejected(
            "competition_materialization_package_invalid"
        )
    contents = [item for item in contents_value if isinstance(item, Mapping)]
    if len(contents) != len(contents_value):
        raise CompetitionMaterializationRejected(
            "competition_materialization_package_invalid"
        )
    segment = planning.get("learner_segment")
    if segment not in _VALID_SEGMENTS:
        raise CompetitionMaterializationRejected(
            "competition_materialization_package_invalid"
        )
    assessment = _required_mapping(assessment_stage.get("assessment"), "assessment")
    _assert_artifact_canonical_references(
        chapter_contents=contents,
        assessment=assessment,
        canonical_evidence=canonical_evidence,
    )
    try:
        return build_rag_package_from_agent_outputs(
            learner_segment=segment,  # type: ignore[arg-type]
            planning_output=planning,
            chapter_content_outputs=contents,
            assessment_output=assessment,
            resource_sources={
                "handout": "real_llm",
                "practice": "real_llm",
                "assessment": "real_llm",
                "learning_path": "real_llm",
            },
            generation_source=generation_source,
        )
    except (TypeError, ValueError, ValidationError) as exc:
        raise CompetitionMaterializationRejected(
            "competition_materialization_package_invalid"
        ) from exc


def _assert_artifact_canonical_references(
    *,
    chapter_contents: Sequence[Mapping[str, Any]],
    assessment: Mapping[str, Any],
    canonical_evidence: Sequence[Mapping[str, Any]],
) -> None:
    known = {
        (
            str(item.get("chunk_id") or ""),
            str(item.get("chunk_version") or ""),
            str(item.get("content_sha256") or ""),
        )
        for item in canonical_evidence
    }
    if not known:
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )
    for artifact in (*chapter_contents, assessment):
        if artifact.get("knowledge_insufficient") is not False:
            raise CompetitionMaterializationRejected(
                "competition_materialization_artifact_citation_required"
            )
        references = artifact.get("knowledge_references")
        used_chunk_ids = artifact.get("used_chunk_ids")
        if (
            not isinstance(references, Sequence)
            or isinstance(references, (str, bytes, bytearray))
            or not isinstance(used_chunk_ids, Sequence)
            or isinstance(used_chunk_ids, (str, bytes, bytearray))
        ):
            raise CompetitionMaterializationRejected(
                "competition_materialization_artifact_citation_required"
            )
        valid_ids: set[str] = set()
        for reference in references:
            if not isinstance(reference, Mapping):
                raise CompetitionMaterializationRejected(
                    "competition_materialization_artifact_citation_required"
                )
            identity = (
                str(reference.get("chunk_id") or ""),
                str(reference.get("chunk_version") or ""),
                str(reference.get("content_sha256") or ""),
            )
            if not (
                identity in known
                and reference.get("knowledge_base_id") == COMPETITION_KNOWLEDGE_BASE_ID
                and reference.get("knowledge_base_version") == COMPETITION_FIXTURE_VERSION
                and reference.get("verification_status") == "verified"
            ):
                raise CompetitionMaterializationRejected(
                    "competition_materialization_artifact_citation_required"
                )
            valid_ids.add(identity[0])
        normalized_used = {
            str(value).strip()
            for value in used_chunk_ids
            if isinstance(value, str) and value.strip()
        }
        if not valid_ids or normalized_used != valid_ids:
            raise CompetitionMaterializationRejected(
                "competition_materialization_artifact_citation_required"
            )


def _persist_demo_review_report(
    db: Session,
    *,
    course: Course,
    task: GenerationTask,
    context: Mapping[str, Any],
    canonical_evidence: Sequence[Mapping[str, Any]],
) -> ReviewReport:
    review = _required_mapping(context.get("review"), "review")
    risk_level = str(review.get("risk_level") or "low").strip().lower()
    if risk_level not in {"low", "medium", "high"}:
        risk_level = "medium"
    report = ReviewReport(
        course_id=course.id,
        task_id=task.id,
        review_status="approved",
        risk_level=risk_level,
        hallucination_risk=_ratio_or_none(review.get("hallucination_risk")),
        knowledge_coverage=_ratio_or_none(review.get("knowledge_coverage")),
        difficulty_match=_ratio_or_none(review.get("difficulty_match")),
        summary=(
            "competition-local materialization approved; "
            f"canonical_evidence_count={len(canonical_evidence)}; "
            "formal_gate=NOT_VERIFIED"
        ),
    )
    db.add(report)
    db.flush()
    return report


def _collect_scene_action_proof(db: Session, *, course_id: int) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SceneRow)
        .where(
            SceneRow.course_id == course_id,
            SceneRow.data_scope == COMPETITION_DATA_SCOPE,
        )
        .order_by(SceneRow.id)
    ).all()
    proof: list[dict[str, Any]] = []
    for scene in rows:
        if scene.active_revision_id is None:
            raise CompetitionMaterializationRejected(
                "competition_materialization_scene_action_proof_missing"
            )
        revision = db.get(SceneRevision, scene.active_revision_id)
        if (
            revision is None
            or revision.scene_row_id != scene.id
            or revision.data_scope != COMPETITION_DATA_SCOPE
            or revision.execution_mode != "real_provider"
            or revision.provider_role != "generation"
        ):
            raise CompetitionMaterializationRejected(
                "competition_materialization_scene_action_proof_missing"
            )
        actions = db.scalars(
            select(SceneAction)
            .where(
                SceneAction.scene_row_id == scene.id,
                SceneAction.scene_revision_hash == revision.revision_hash,
                SceneAction.data_scope == COMPETITION_DATA_SCOPE,
            )
            .order_by(SceneAction.position, SceneAction.id)
        ).all()
        if not actions or any(
            action.execution_mode != "real_provider"
            or action.provider_role != "generation"
            for action in actions
        ):
            raise CompetitionMaterializationRejected(
                "competition_materialization_scene_action_proof_missing"
            )
        proof.append(
            {
                "scene_id": scene.scene_id,
                "scene_revision_hash": revision.revision_hash,
                "action_ids": [action.action_id for action in actions],
                "action_content_hashes": [action.content_hash for action in actions],
                "execution_mode": "real_provider",
                "provider_role": "generation",
                "data_scope": COMPETITION_DATA_SCOPE,
            }
        )
    return proof


def _resource_ids_payload(value: PersistedRagResourceIds) -> dict[str, Any]:
    return {
        "slide_ids": list(value.slide_ids),
        "practice_guide_ids": list(value.practice_guide_ids),
        "test_item_ids": list(value.test_item_ids),
        "learning_path_id": value.learning_path_id,
    }


def _required_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CompetitionMaterializationRejected(
            f"competition_materialization_{label}_required"
        )
    return value


def _required_text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CompetitionMaterializationRejected(
            "competition_materialization_canonical_retrieval_required"
        )
    return value.strip()


def _empty_verification_reasons(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and not list(value)
    )


def _ratio_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        ratio = Decimal(str(value))
    except Exception:  # noqa: BLE001 - malformed review telemetry is omitted
        return None
    return ratio if Decimal("0") <= ratio <= Decimal("1") else None


def _nonnegative_int(value: Any) -> int:
    """Parse untrusted persisted receipt counters without accepting booleans."""

    if isinstance(value, bool):
        return -1
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return -1
    return parsed if parsed >= 0 else -1
