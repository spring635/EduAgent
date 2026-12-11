"""Deterministic, evidence-backed Stage 7 mastery projection.

This module deliberately contains no Provider dispatch.  It materialises a
small RAG knowledge-point catalogue, freezes qualification facts alongside the
existing append-only ``LearningEvent`` stream, and rebuilds learner-visible
mastery snapshots solely from those facts.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import Course, CourseTestItem, TestSubmission, UserCourse
from app.models.knowledge import ArtifactSourceLineage
from app.models.mastery import (
    CourseKnowledgePointMapping,
    KnowledgePoint,
    KnowledgePointPrerequisite,
    LearningEventTruth,
    LearningEventTruthMapping,
    MasteryProjectionRun,
    MasterySnapshot,
    MasterySnapshotEvidence,
    QuestionKnowledgePointMapping,
)
from app.models.task7 import LearnerWeakPoint, LearningEvent
from app.schemas.mastery import (
    MASTERY_ALGORITHM_VERSION,
    MASTERY_READ_CONTRACT_VERSION,
    MasteryEligibilityPayload,
    MasteryLearningEventPayload,
    MasteryReadItem,
    MasteryReadResponse,
    MasteryReadSummary,
    validate_mastery_event_payload,
)


DEFAULT_FORMAL_GATE_REFS = {
    "REAL_LLM": "NOT_VERIFIED",
    "PHASE4_6_EXIT_GATE": "FAIL",
    "TASK7_FORMAL_GATE": "BLOCKED",
}
_REQUIRED_FORMAL_GATE_REFS = {
    "REAL_LLM": "VERIFIED",
    "PHASE4_6_EXIT_GATE": "PASS",
    "TASK7_FORMAL_GATE": "PASS",
}
_PUBLIC_SCOPES = {"formal", "demo"}
_ALL_SCOPES = _PUBLIC_SCOPES | {"test"}
_LEGACY_MASTERY_MEASUREMENT = "mastery_projection_formal_v1"
_LEGACY_MASTERY_VERSION = 7001

# This is intentionally the existing stable phase4 tag vocabulary.  Stage 7
# does not introduce a competing ontology.
RAG_KNOWLEDGE_POINT_CATALOG: dict[str, tuple[str, str]] = {
    "rag_overview": ("RAG 基础概念", "理解检索增强生成的目标、边界与基本链路。"),
    "document_loading": ("文档加载", "能够识别并加载知识库资料。"),
    "text_chunking": ("文本切分", "理解切分粒度、上下文和元数据的关系。"),
    "vector_embedding": ("向量嵌入", "理解文本向量化及其检索作用。"),
    "retrieval": ("知识检索", "能够选择并解释检索结果。"),
    "prompt_assembly": ("提示词组装", "能够将检索上下文组织为可验证输入。"),
    "answer_generation": ("回答生成", "理解受证据约束的回答生成。"),
    "source_attribution_display": ("来源引用展示", "能够呈现并核对回答来源。"),
    "effect_evaluation": ("效果评估", "能够评估检索和回答质量。"),
    "service_deployment": ("服务部署", "理解 RAG 服务部署与运行边界。"),
    "knowledge_operations": ("知识库运营", "理解资料维护、版本与索引生命周期。"),
    "permission_boundaries": ("权限边界", "理解数据访问、权限与安全边界。"),
}
_RAG_PREREQUISITES: tuple[tuple[str, str], ...] = (
    ("document_loading", "rag_overview"),
    ("text_chunking", "document_loading"),
    ("vector_embedding", "text_chunking"),
    ("retrieval", "vector_embedding"),
    ("prompt_assembly", "retrieval"),
    ("answer_generation", "prompt_assembly"),
    ("source_attribution_display", "answer_generation"),
    ("effect_evaluation", "source_attribution_display"),
    ("service_deployment", "answer_generation"),
    ("knowledge_operations", "document_loading"),
    ("permission_boundaries", "knowledge_operations"),
)


def materialize_rag_knowledge_points(
    db: Session,
    *,
    data_scope: str,
) -> dict[str, KnowledgePoint]:
    """Materialise the fixed RAG catalogue for one explicit data domain."""

    _require_scope(data_scope)
    existing = {
        point.knowledge_key: point
        for point in db.scalars(
            select(KnowledgePoint).where(
                KnowledgePoint.namespace == "rag",
                KnowledgePoint.data_scope == data_scope,
                KnowledgePoint.version == 1,
            )
        ).all()
    }
    for key, (label, description) in RAG_KNOWLEDGE_POINT_CATALOG.items():
        if key not in existing:
            point = KnowledgePoint(
                namespace="rag",
                knowledge_key=key,
                label=label,
                description=description,
                data_scope=data_scope,
                version=1,
                status="active",
            )
            db.add(point)
            existing[key] = point
    db.flush()

    for knowledge_key, prerequisite_key in _RAG_PREREQUISITES:
        add_knowledge_point_prerequisite(
            db,
            knowledge_point=existing[knowledge_key],
            prerequisite_point=existing[prerequisite_key],
        )
    return existing


def add_knowledge_point_prerequisite(
    db: Session,
    *,
    knowledge_point: KnowledgePoint,
    prerequisite_point: KnowledgePoint,
) -> None:
    """Add a same-scope prerequisite edge while rejecting graph cycles."""

    if knowledge_point.id == prerequisite_point.id:
        raise AppException(code=400, message="knowledge point cannot require itself")
    if knowledge_point.data_scope != prerequisite_point.data_scope:
        raise AppException(code=400, message="knowledge point prerequisite scope mismatch")
    existing = db.scalar(
        select(KnowledgePointPrerequisite).where(
            KnowledgePointPrerequisite.knowledge_point_id == knowledge_point.id,
            KnowledgePointPrerequisite.prerequisite_point_id == prerequisite_point.id,
        )
    )
    if existing is not None:
        return
    if _has_prerequisite_path(
        db,
        start_point_id=prerequisite_point.id,
        target_point_id=knowledge_point.id,
    ):
        raise AppException(code=400, message="knowledge point prerequisite cycle")
    db.add(
        KnowledgePointPrerequisite(
            knowledge_point_id=knowledge_point.id,
            prerequisite_point_id=prerequisite_point.id,
        )
    )
    db.flush()


def materialize_course_mastery_mappings(
    db: Session,
    *,
    course_id: int,
    data_scope: str,
    review_status: str | None = None,
    formal_gate_refs: dict[str, str] | None = None,
    source_lineage_by_item_id: dict[int, int] | None = None,
    course_source_lineage_by_knowledge_key: dict[str, int] | None = None,
    allow_mapping_refresh: bool = False,
) -> dict[int, list[QuestionKnowledgePointMapping]]:
    """Freeze mappings from current course test items to the RAG catalogue.

    The function is intentionally explicit about scope.  It never infers a
    formal domain from course naming or legacy source fields.  Formal mappings
    default to ``needs_review`` and are therefore safe observations until an
    approved, fresh lineage is bound after the evidence sidecar is persisted.
    Once a mapping exists, ordinary event recording reuses that frozen version:
    it must never silently create a downgraded replacement.  A deliberate
    mapping review uses ``allow_mapping_refresh=True`` instead.
    """

    _require_scope(data_scope)
    course = db.get(Course, course_id)
    if course is None:
        raise AppException(code=404, message="course not found")
    points = materialize_rag_knowledge_points(db, data_scope=data_scope)
    items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course_id)
        .order_by(CourseTestItem.id)
    ).all()
    effective_review_status = review_status or (
        "needs_review" if data_scope == "formal" else "approved"
    )
    if effective_review_status not in {"approved", "needs_review", "rejected"}:
        raise AppException(code=400, message="invalid mastery mapping review status")
    lineage_by_item = source_lineage_by_item_id or {}
    course_lineage_by_key = course_source_lineage_by_knowledge_key or {}
    tags_by_item: dict[int, list[str]] = {}
    for item in items:
        tags_by_item[item.id] = [
            tag for tag in _item_knowledge_tags(item) if tag in points
        ]

    used_tags = sorted({tag for tags in tags_by_item.values() for tag in tags})
    for tag in used_tags:
        point = points[tag]
        existing_course_mapping = db.scalar(
            select(CourseKnowledgePointMapping).where(
                CourseKnowledgePointMapping.course_id == course_id,
                CourseKnowledgePointMapping.knowledge_point_id == point.id,
                CourseKnowledgePointMapping.data_scope == data_scope,
            ).order_by(CourseKnowledgePointMapping.mapping_version.desc())
        )
        course_lineage_id = course_lineage_by_key.get(tag)
        if existing_course_mapping is None:
            db.add(
                CourseKnowledgePointMapping(
                    course_id=course_id,
                    knowledge_point_id=point.id,
                    data_scope=data_scope,
                    mapping_version=1,
                    mapping_role="core",
                    review_status=effective_review_status,
                    source_lineage_id=course_lineage_id,
                    formal_gate_refs=(
                        dict(formal_gate_refs or DEFAULT_FORMAL_GATE_REFS)
                        if data_scope == "formal"
                        else None
                    ),
                )
            )
        elif allow_mapping_refresh and not _course_mapping_matches(
            existing_course_mapping,
            review_status=effective_review_status,
            source_lineage_id=course_lineage_id,
            formal_gate_refs=formal_gate_refs,
        ):
            db.add(
                CourseKnowledgePointMapping(
                    course_id=course_id,
                    knowledge_point_id=point.id,
                    data_scope=data_scope,
                    mapping_version=existing_course_mapping.mapping_version + 1,
                    mapping_role="core",
                    review_status=effective_review_status,
                    source_lineage_id=course_lineage_id,
                    formal_gate_refs=(
                        dict(formal_gate_refs or DEFAULT_FORMAL_GATE_REFS)
                        if data_scope == "formal"
                        else None
                    ),
                )
            )
    db.flush()

    mappings: dict[int, list[QuestionKnowledgePointMapping]] = defaultdict(list)
    for item in items:
        for tag in tags_by_item[item.id]:
            point = points[tag]
            question_hash, reference_hash, scoring_hash, grading_mode = _item_contract(item)
            lineage_id = lineage_by_item.get(item.id)
            item_review_status = effective_review_status
            item_gate_refs = formal_gate_refs
            if (
                data_scope == "formal"
                and source_lineage_by_item_id is not None
                and item.id not in lineage_by_item
            ):
                # A partial sidecar bind must not accidentally approve another
                # item just because the batch requested approval.
                item_review_status = "needs_review"
                item_gate_refs = DEFAULT_FORMAL_GATE_REFS
            previous = db.scalar(
                select(QuestionKnowledgePointMapping)
                .where(
                    QuestionKnowledgePointMapping.course_test_item_id == item.id,
                    QuestionKnowledgePointMapping.knowledge_point_id == point.id,
                    QuestionKnowledgePointMapping.data_scope == data_scope,
                )
                .order_by(QuestionKnowledgePointMapping.mapping_version.desc())
            )
            if previous is not None and not allow_mapping_refresh:
                mappings[item.id].append(previous)
                continue
            if previous is not None and _mapping_matches_item(
                previous,
                question_hash=question_hash,
                reference_hash=reference_hash,
                scoring_hash=scoring_hash,
                grading_mode=grading_mode,
                review_status=item_review_status,
                source_lineage_id=lineage_id,
                formal_gate_refs=item_gate_refs,
            ):
                mappings[item.id].append(previous)
                continue
            mapping = QuestionKnowledgePointMapping(
                course_id=course_id,
                course_test_item_id=item.id,
                knowledge_point_id=point.id,
                data_scope=data_scope,
                mapping_version=(previous.mapping_version + 1 if previous else 1),
                weight=1.0,
                question_sha256=question_hash,
                reference_answer_sha256=reference_hash,
                scoring_rule_sha256=scoring_hash,
                grading_mode=grading_mode,
                review_status=item_review_status,
                source_lineage_id=lineage_id,
                formal_gate_refs=(
                    dict(item_gate_refs or DEFAULT_FORMAL_GATE_REFS)
                    if data_scope == "formal"
                    else None
                ),
            )
            db.add(mapping)
            db.flush()
            mappings[item.id].append(mapping)
    return mappings


def bind_formal_question_lineage(
    db: Session,
    *,
    course_id: int,
    source_lineage_by_item_id: dict[int, int],
    course_source_lineage_by_knowledge_key: dict[str, int] | None = None,
    review_status: str = "needs_review",
    formal_gate_refs: dict[str, str] | None = None,
) -> dict[int, list[QuestionKnowledgePointMapping]]:
    """Create new formal mapping versions after sidecar lineage exists.

    Callers must invoke this only after the Phase 5 sidecar persistence has
    succeeded.  A lineage row is validated before being bound; an unresolved or
    stale row can never be upgraded into a formal mapping here.
    """

    if review_status not in {"approved", "needs_review", "rejected"}:
        raise AppException(code=400, message="invalid mastery mapping review status")
    items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course_id)
        .order_by(CourseTestItem.id)
    ).all()
    tagged_item_ids = {
        item.id for item in items if _item_knowledge_tags(item)
    }
    if review_status == "approved" and tagged_item_ids != set(source_lineage_by_item_id):
        raise AppException(
            code=400,
            message="approved formal mapping requires lineage for every tagged item",
        )
    expected_course_keys = {
        tag for item in items for tag in _item_knowledge_tags(item)
    }
    for item_id, lineage_id in source_lineage_by_item_id.items():
        item = db.get(CourseTestItem, item_id)
        lineage = db.get(ArtifactSourceLineage, lineage_id)
        if item is None or item.course_id != course_id:
            raise AppException(code=400, message="question lineage item mismatch")
        if not _lineage_is_formal_candidate(lineage):
            raise AppException(code=400, message="question lineage is not a fresh formal source")
    course_lineages = course_source_lineage_by_knowledge_key or {}
    if review_status == "approved" and not expected_course_keys.issubset(course_lineages):
        raise AppException(
            code=400,
            message="approved formal course mapping requires lineage for every knowledge point",
        )
    for knowledge_key, lineage_id in course_lineages.items():
        if knowledge_key not in RAG_KNOWLEDGE_POINT_CATALOG:
            raise AppException(code=400, message="unknown course knowledge point")
        lineage = db.get(ArtifactSourceLineage, lineage_id)
        if not _lineage_is_formal_candidate(lineage):
            raise AppException(code=400, message="course lineage is not a fresh formal source")
    return materialize_course_mastery_mappings(
        db,
        course_id=course_id,
        data_scope="formal",
        review_status=review_status,
        formal_gate_refs=formal_gate_refs,
        source_lineage_by_item_id=source_lineage_by_item_id,
        course_source_lineage_by_knowledge_key=course_lineages,
        allow_mapping_refresh=True,
    )


def materialize_formal_sidecar_mappings(
    db: Session,
    *,
    course_id: int,
    sidecar_log_id: int,
) -> dict[int, list[QuestionKnowledgePointMapping]]:
    """Bind sidecar provenance as an explicit, still-unreviewed formal map.

    Sidecar persistence establishes traceability, not a formal acceptance.  A
    later reviewer must call :func:`bind_formal_question_lineage` with approved
    lineages and passing gate references before these mappings can qualify
    evidence.  This makes the production hook useful without treating a
    fallback or test-double sidecar as formal proof.
    """

    items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course_id)
        .order_by(CourseTestItem.id)
    ).all()
    lineage_by_item: dict[int, int] = {}
    course_lineage_by_key: dict[str, int] = {}
    for item in items:
        item_key = _phase4_assessment_item_key(item)
        if item_key is None:
            continue
        lineages = db.scalars(
            select(ArtifactSourceLineage)
            .where(
                ArtifactSourceLineage.artifact_type == "evidence_sidecar_assessment_item",
                ArtifactSourceLineage.artifact_id
                == f"{sidecar_log_id}:assessment.item:{item_key}",
                ArtifactSourceLineage.data_scope == "formal",
            )
            .order_by(ArtifactSourceLineage.id)
        ).all()
        if not lineages:
            continue
        # The lowest identifier is deterministic and only records the binding.
        # Qualification separately checks its provenance, freshness and gates.
        lineage_by_item[item.id] = lineages[0].id
        for tag in _item_knowledge_tags(item):
            course_lineage_by_key.setdefault(tag, lineages[0].id)
    return materialize_course_mastery_mappings(
        db,
        course_id=course_id,
        data_scope="formal",
        review_status="needs_review",
        formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
        source_lineage_by_item_id=lineage_by_item,
        course_source_lineage_by_knowledge_key=course_lineage_by_key,
        allow_mapping_refresh=True,
    )


def record_assessment_submission(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    submission: TestSubmission,
    item_results: Iterable[tuple[CourseTestItem, bool, bool]],
    data_scope: str = "formal",
    execution_mode: str = "human_authored",
    provider_role: str = "none",
) -> list[LearningEventTruth]:
    """Append one safe mastery event per submitted test item.

    ``item_results`` contains ``(item, is_correct, was_answered)``.  Raw text
    remains in the existing submission storage only and is never copied into
    the Stage 7 event body.
    """

    _require_scope(data_scope)
    _ensure_course_is_owned(db, user_id=user_id, course_id=course_id)
    if submission.user_id != user_id or submission.course_id != course_id:
        raise AppException(code=400, message="mastery submission ownership mismatch")
    result_rows = tuple(item_results)
    for item, _is_correct, _was_answered in result_rows:
        if item.course_id != course_id:
            raise AppException(code=400, message="mastery question course mismatch")
    mappings_by_item = materialize_course_mastery_mappings(
        db, course_id=course_id, data_scope=data_scope
    )
    recorded: list[LearningEventTruth] = []
    occurred_at = _aware_datetime(submission.submitted_at)
    for item, is_correct, was_answered in result_rows:
        mappings = mappings_by_item.get(item.id, [])
        qualification_status, reason_code, gate_refs = _assessment_qualification(
            db,
            item=item,
            mappings=mappings,
            data_scope=data_scope,
            execution_mode=execution_mode,
            is_correct=is_correct,
            was_answered=was_answered,
        )
        stable_event_key = (
            f"mastery:v1:{data_scope}:submission:{submission.id}:item:{item.id}"
        )
        truth = _append_truth_event(
            db,
            user_id=user_id,
            course_id=course_id,
            event_type="mastery_assessment",
            source_entity_type="test_submission",
            source_entity_id=str(submission.id),
            reason=reason_code,
            data_scope=data_scope,
            execution_mode=execution_mode,
            provider_role=provider_role,
            event_kind="assessment",
            occurred_at=occurred_at,
            stable_event_key=stable_event_key,
            source_submission_id=submission.id,
            course_test_item_id=item.id,
            question_sha256=_sha256(item.question),
            reference_answer_sha256=_sha256_optional(item.answer),
            scoring_rule_sha256=_scoring_rule_hash(item),
            grading_mode=_item_grading_mode(item),
            is_correct=is_correct if was_answered else None,
            qualification_status=qualification_status,
            eligibility_reason_code=reason_code,
            formal_gate_refs=gate_refs,
            mappings=mappings,
        )
        recorded.append(truth)
    return recorded


def record_course_exposure(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    source_entity_type: str,
    source_entity_id: str,
    occurred_at: datetime | None = None,
    data_scope: str = "formal",
    execution_mode: str = "human_authored",
    provider_role: str = "none",
) -> LearningEventTruth | None:
    """Record a course exposure without treating it as assessment evidence."""

    _require_scope(data_scope)
    _ensure_course_is_owned(db, user_id=user_id, course_id=course_id)
    materialize_course_mastery_mappings(db, course_id=course_id, data_scope=data_scope)
    course_mappings = _course_mappings(db, course_id=course_id, data_scope=data_scope)
    if not course_mappings:
        return None
    qualification_status, reason_code, gate_refs = _exposure_qualification(
        db,
        mappings=course_mappings,
        data_scope=data_scope,
        execution_mode=execution_mode,
    )
    stable_event_key = (
        f"mastery:v1:{data_scope}:exposure:{source_entity_type}:{source_entity_id}"
    )
    return _append_truth_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="mastery_exposure",
        source_entity_type=source_entity_type,
        source_entity_id=source_entity_id,
        reason=reason_code,
        data_scope=data_scope,
        execution_mode=execution_mode,
        provider_role=provider_role,
        event_kind="exposure",
        occurred_at=_aware_datetime(occurred_at),
        stable_event_key=stable_event_key,
        source_submission_id=None,
        course_test_item_id=None,
        question_sha256=None,
        reference_answer_sha256=None,
        scoring_rule_sha256=None,
        grading_mode=None,
        is_correct=None,
        qualification_status=qualification_status,
        eligibility_reason_code=reason_code,
        formal_gate_refs=gate_refs,
        mappings=(),
    )


def record_non_assessment_observation(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    event_kind: str,
    source_entity_type: str,
    source_entity_id: str,
    occurred_at: datetime | None = None,
    data_scope: str = "formal",
    execution_mode: str = "human_authored",
    provider_role: str = "none",
) -> LearningEventTruth:
    """Capture practice, hint/retry or feedback without scoring mastery."""

    if event_kind not in {"practice", "hint", "retry", "feedback"}:
        raise AppException(code=400, message="invalid non-assessment mastery event kind")
    _require_scope(data_scope)
    _ensure_course_is_owned(db, user_id=user_id, course_id=course_id)
    stable_event_key = (
        f"mastery:v1:{data_scope}:{event_kind}:{source_entity_type}:{source_entity_id}"
    )
    return _append_truth_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=f"mastery_{event_kind}",
        source_entity_type=source_entity_type,
        source_entity_id=source_entity_id,
        reason=f"{event_kind}_observation_only",
        data_scope=data_scope,
        execution_mode=execution_mode,
        provider_role=provider_role,
        event_kind=event_kind,
        occurred_at=_aware_datetime(occurred_at),
        stable_event_key=stable_event_key,
        source_submission_id=None,
        course_test_item_id=None,
        question_sha256=None,
        reference_answer_sha256=None,
        scoring_rule_sha256=None,
        grading_mode=None,
        is_correct=None,
        qualification_status="observation_only",
        eligibility_reason_code=f"{event_kind}_not_mastery_evidence",
        formal_gate_refs=(dict(DEFAULT_FORMAL_GATE_REFS) if data_scope == "formal" else None),
        mappings=(),
    )


def append_mastery_correction(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    target_truth_id: int,
    is_correct: bool,
    stable_event_key: str | None = None,
) -> LearningEventTruth:
    """Append an internal human-reviewed correction without rewriting history."""

    target = _require_truth(
        db, user_id=user_id, course_id=course_id, truth_id=target_truth_id
    )
    mappings = _truth_mappings(db, target.id)
    qualification_status = (
        "eligible" if target.qualification_status == "eligible" else "observation_only"
    )
    reason_code = (
        "human_correction_eligible"
        if qualification_status == "eligible"
        else "human_correction_target_ineligible"
    )
    return _append_truth_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="mastery_correction",
        source_entity_type="learning_event_truth",
        source_entity_id=str(target.id),
        reason=reason_code,
        data_scope=target.data_scope,
        execution_mode="human_authored",
        provider_role="none",
        event_kind="correction",
        occurred_at=_aware_datetime(None),
        stable_event_key=(
            stable_event_key
            or f"mastery:v1:{target.data_scope}:correction:{target.id}:{int(is_correct)}"
        ),
        source_submission_id=target.source_submission_id,
        course_test_item_id=target.course_test_item_id,
        question_sha256=target.question_sha256,
        reference_answer_sha256=target.reference_answer_sha256,
        scoring_rule_sha256=target.scoring_rule_sha256,
        grading_mode="human_review",
        is_correct=is_correct,
        qualification_status=qualification_status,
        eligibility_reason_code=reason_code,
        formal_gate_refs=_dict_or_none(target.formal_gate_refs),
        supersedes_truth_id=target.id,
        mappings=mappings,
    )


def append_mastery_void(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    target_truth_id: int,
    stable_event_key: str | None = None,
) -> LearningEventTruth:
    """Append a void marker; the target is excluded on the next replay."""

    target = _require_truth(
        db, user_id=user_id, course_id=course_id, truth_id=target_truth_id
    )
    void_truth = _append_truth_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="mastery_void",
        source_entity_type="learning_event_truth",
        source_entity_id=str(target.id),
        reason="human_voided_evidence",
        data_scope=target.data_scope,
        execution_mode="human_authored",
        provider_role="none",
        event_kind="void",
        occurred_at=_aware_datetime(None),
        stable_event_key=(
            stable_event_key or f"mastery:v1:{target.data_scope}:void:{target.id}"
        ),
        source_submission_id=None,
        course_test_item_id=None,
        question_sha256=None,
        reference_answer_sha256=None,
        scoring_rule_sha256=None,
        grading_mode=None,
        is_correct=None,
        qualification_status="voided",
        eligibility_reason_code="human_voided_evidence",
        formal_gate_refs=_dict_or_none(target.formal_gate_refs),
        supersedes_truth_id=target.id,
        mappings=(),
    )
    _invalidate_memory_for_void_if_available(
        db,
        user_id=user_id,
        target_truth=target,
        void_truth=void_truth,
    )
    return void_truth


_MEMORY_LIFECYCLE_TABLES = (
    "memory_consent_event",
    "memory_fact",
    "memory_fact_evidence",
    "memory_fact_tombstone",
    "memory_fact_conflict",
    "memory_projection_run",
)


def _invalidate_memory_for_void_if_available(
    db: Session,
    *,
    user_id: int,
    target_truth: LearningEventTruth,
    void_truth: LearningEventTruth,
) -> None:
    """Propagate an immutable Stage 7 void into Stage 8 derived memory.

    Stage 7 must remain runnable at Alembic 1400, so this bridge checks the
    *current session connection* before importing or querying Stage 8 tables.
    Once 1600 is present, the tombstones and projection rebuild participate in
    the same transaction as the void marker and are idempotent on replay.
    """

    inspector = inspect(db.connection())
    if not all(inspector.has_table(table_name) for table_name in _MEMORY_LIFECYCLE_TABLES):
        return

    # Hash the user-provided (or default) void key rather than storing it in a
    # memory stable key.  This gives one deterministic invalidation request per
    # target/void pair without copying arbitrary source text into Stage 8.
    identity = f"{target_truth.id}\x1f{target_truth.data_scope}\x1f{void_truth.stable_event_key}"
    memory_stable_key = f"memory:v1:source-invalidated:{sha256(identity.encode('utf-8')).hexdigest()}"
    from app.services.learning_memory_service import invalidate_memory_for_source_truth

    invalidate_memory_for_source_truth(
        db,
        user_id=user_id,
        learning_event_truth_id=target_truth.id,
        reason_code="source_invalidated",
        stable_event_key=memory_stable_key,
        occurred_at=void_truth.occurred_at,
    )


def replay_mastery_projection(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
) -> MasteryProjectionRun | None:
    """Build a complete immutable projection from the current event set.

    The caller owns the surrounding transaction.  A previous completed run
    remains the read source until this new run and all its snapshots flush.
    """

    _require_scope(data_scope)
    mappings = _course_mappings(db, course_id=course_id, data_scope=data_scope)
    if not mappings:
        return None
    points_by_id = {point.id: point for _, point in mappings}
    truths = db.scalars(
        select(LearningEventTruth)
        .where(
            LearningEventTruth.user_id == user_id,
            LearningEventTruth.course_id == course_id,
            LearningEventTruth.data_scope == data_scope,
        )
        .order_by(LearningEventTruth.occurred_at, LearningEventTruth.stable_event_key)
    ).all()
    mappings_by_truth = {truth.id: _truth_mappings(db, truth.id) for truth in truths}
    course_mappings = _course_mappings(
        db, course_id=course_id, data_scope=data_scope
    )
    current_eligibility = {
        truth.id: _current_truth_eligibility(
            db,
            truth=truth,
            mappings=mappings_by_truth.get(truth.id, ()),
            course_mappings=course_mappings,
            points_by_id=points_by_id,
        )
        for truth in truths
    }
    input_sha256 = _projection_input_sha256(
        truths,
        mappings_by_truth,
        points_by_id=points_by_id,
        current_eligibility=current_eligibility,
    )
    run_key = f"mastery:v1:{user_id}:{course_id}:{data_scope}:{input_sha256}"
    existing = db.scalar(
        select(MasteryProjectionRun).where(MasteryProjectionRun.run_key == run_key)
    )
    if existing is not None:
        return existing

    voided_truth_ids = {
        truth.supersedes_truth_id
        for truth in truths
        if truth.event_kind == "void" and truth.supersedes_truth_id is not None
    }
    usable_truths = [
        truth
        for truth in truths
        if truth.id not in voided_truth_ids
        and truth.event_kind != "void"
        and current_eligibility[truth.id][0]
    ]
    invalidated_point_ids: set[int] = set()
    for truth in truths:
        is_currently_eligible, _reason_code, affected_point_ids = current_eligibility[
            truth.id
        ]
        if (
            truth.qualification_status == "eligible"
            and truth.event_kind in {"assessment", "correction", "exposure"}
            and not is_currently_eligible
        ):
            invalidated_point_ids.update(affected_point_ids)
    now = datetime.now(timezone.utc)
    run = MasteryProjectionRun(
        run_key=run_key,
        user_id=user_id,
        course_id=course_id,
        data_scope=data_scope,
        algorithm_version=MASTERY_ALGORITHM_VERSION,
        input_sha256=input_sha256,
        event_cutoff_at=(truths[-1].occurred_at if truths else None),
        status="completed",
        completed_at=now,
    )
    db.add(run)
    db.flush()

    exposure_truths = [truth for truth in usable_truths if truth.event_kind == "exposure"]
    assessments_by_point: dict[int, list[tuple[LearningEventTruth, QuestionKnowledgePointMapping]]] = defaultdict(list)
    for truth in usable_truths:
        if truth.event_kind not in {"assessment", "correction"}:
            continue
        for mapping in mappings_by_truth.get(truth.id, []):
            if mapping.knowledge_point_id in points_by_id:
                assessments_by_point[mapping.knowledge_point_id].append((truth, mapping))

    snapshots: list[MasterySnapshot] = []
    snapshot_evidence: list[tuple[MasterySnapshot, list[tuple[LearningEventTruth, QuestionKnowledgePointMapping | None, str]]]] = []
    for _, point in mappings:
        assessments = _effective_assessments(
            assessments_by_point.get(point.id, [])
        )
        status, evidence_level, accuracy, explanation = _project_point_status(
            point=point,
            assessments=assessments,
            exposure_truths=exposure_truths,
            was_ever_mastered=_was_ever_mastered_in_event_history(
                point_id=point.id,
                truths=truths,
                mappings_by_truth=mappings_by_truth,
                current_eligibility=current_eligibility,
            ),
            has_invalidated_evidence=point.id in invalidated_point_ids,
        )
        snapshot = MasterySnapshot(
            projection_run_id=run.id,
            user_id=user_id,
            course_id=course_id,
            knowledge_point_id=point.id,
            data_scope=data_scope,
            status=status,
            evidence_level=evidence_level,
            eligible_observation_count=len(assessments),
            distinct_question_count=len(
                {truth.course_test_item_id for truth, _ in assessments if truth.course_test_item_id is not None}
            ),
            distinct_submission_count=len(
                {truth.source_submission_id for truth, _ in assessments if truth.source_submission_id is not None}
            ),
            weighted_accuracy=accuracy,
            latest_evidence_at=(
                assessments[-1][0].occurred_at
                if assessments
                else (exposure_truths[-1].occurred_at if exposure_truths else None)
            ),
            explanation=explanation,
        )
        db.add(snapshot)
        snapshots.append(snapshot)
        evidence_rows: list[tuple[LearningEventTruth, QuestionKnowledgePointMapping | None, str]] = [
            (truth, mapping, "assessment") for truth, mapping in assessments
        ]
        evidence_rows.extend((truth, None, "exposure") for truth in exposure_truths)
        snapshot_evidence.append((snapshot, evidence_rows))
    db.flush()
    for snapshot, evidence_rows in snapshot_evidence:
        for truth, mapping, role in evidence_rows:
            db.add(
                MasterySnapshotEvidence(
                    mastery_snapshot_id=snapshot.id,
                    learning_event_truth_id=truth.id,
                    question_mapping_id=(mapping.id if mapping is not None else None),
                    evidence_role=role,
                )
            )
    db.flush()
    if data_scope == "formal":
        _sync_legacy_weak_point_projection(db, snapshots=snapshots, truths=truths)
    return run


def get_mastery_read(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    data_scope: str,
) -> dict[str, Any]:
    """Read a scope-explicit summary without writing, backfilling or fallback."""

    if data_scope not in _PUBLIC_SCOPES:
        raise AppException(code=400, message="mastery data scope must be formal or demo")
    selected_course_id = course_id or _latest_mapped_course_id(
        db, user_id=user_id, data_scope=data_scope
    )
    if selected_course_id is None:
        return MasteryReadResponse(
            contract_version=MASTERY_READ_CONTRACT_VERSION,
            data_scope=data_scope,
            algorithm_version=MASTERY_ALGORITHM_VERSION,
            catalog_status="not_materialized",
            summary=MasteryReadSummary(
                unmeasured=0,
                exposed=0,
                learning=0,
                needs_reassessment=0,
                mastered=0,
            ),
            items=[],
            weak_points=[],
        ).model_dump(mode="json")
    _ensure_course_is_owned(db, user_id=user_id, course_id=selected_course_id)
    mappings = _course_mappings(
        db, course_id=selected_course_id, data_scope=data_scope
    )
    if not mappings:
        return MasteryReadResponse(
            contract_version=MASTERY_READ_CONTRACT_VERSION,
            data_scope=data_scope,
            algorithm_version=MASTERY_ALGORITHM_VERSION,
            catalog_status="not_materialized",
            summary=MasteryReadSummary(
                unmeasured=0,
                exposed=0,
                learning=0,
                needs_reassessment=0,
                mastered=0,
            ),
            items=[],
            weak_points=[],
        ).model_dump(mode="json")
    run = db.scalar(
        select(MasteryProjectionRun)
        .where(
            MasteryProjectionRun.user_id == user_id,
            MasteryProjectionRun.course_id == selected_course_id,
            MasteryProjectionRun.data_scope == data_scope,
            MasteryProjectionRun.status == "completed",
        )
        .order_by(MasteryProjectionRun.created_at.desc(), MasteryProjectionRun.id.desc())
    )
    snapshots_by_point: dict[int, MasterySnapshot] = {}
    if run is not None:
        snapshots_by_point = {
            row.knowledge_point_id: row
            for row in db.scalars(
                select(MasterySnapshot).where(MasterySnapshot.projection_run_id == run.id)
            ).all()
        }
    items: list[MasteryReadItem] = []
    for _, point in mappings:
        snapshot = snapshots_by_point.get(point.id)
        if snapshot is None:
            items.append(
                MasteryReadItem(
                    knowledge_key=point.knowledge_key,
                    label=point.label,
                    status="unmeasured",
                    evidence_level="none",
                    eligible_observation_count=0,
                    required_observation_count=2,
                    distinct_question_count=0,
                    distinct_submission_count=0,
                    weighted_accuracy=None,
                    latest_evidence_at=None,
                    explanation="尚未形成可用测量结论；这不代表低掌握度。",
                    remedial_hint=None,
                )
            )
            continue
        items.append(
            MasteryReadItem(
                knowledge_key=point.knowledge_key,
                label=point.label,
                status=snapshot.status,
                evidence_level=snapshot.evidence_level,
                eligible_observation_count=snapshot.eligible_observation_count,
                required_observation_count=2,
                distinct_question_count=snapshot.distinct_question_count,
                distinct_submission_count=snapshot.distinct_submission_count,
                weighted_accuracy=snapshot.weighted_accuracy,
                latest_evidence_at=snapshot.latest_evidence_at,
                explanation=snapshot.explanation,
                remedial_hint=_remedial_hint(snapshot.status, point.label),
            )
        )
    items.sort(key=lambda item: (item.status == "mastered", item.label))
    summary_counts = {status: 0 for status in ("unmeasured", "exposed", "learning", "needs_reassessment", "mastered")}
    for item in items:
        summary_counts[item.status] += 1
    weak_points = [
        item.label
        for item in items
        if item.status in {"learning", "needs_reassessment"}
    ]
    return MasteryReadResponse(
        contract_version=MASTERY_READ_CONTRACT_VERSION,
        data_scope=data_scope,
        algorithm_version=MASTERY_ALGORITHM_VERSION,
        catalog_status="materialized",
        summary=MasteryReadSummary(**summary_counts),
        items=items,
        weak_points=weak_points,
    ).model_dump(mode="json")


def _append_truth_event(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    event_type: str,
    source_entity_type: str,
    source_entity_id: str,
    reason: str,
    data_scope: str,
    execution_mode: str,
    provider_role: str,
    event_kind: str,
    occurred_at: datetime,
    stable_event_key: str,
    source_submission_id: int | None,
    course_test_item_id: int | None,
    question_sha256: str | None,
    reference_answer_sha256: str | None,
    scoring_rule_sha256: str | None,
    grading_mode: str | None,
    is_correct: bool | None,
    qualification_status: str,
    eligibility_reason_code: str,
    formal_gate_refs: dict[str, str] | None,
    mappings: Iterable[QuestionKnowledgePointMapping],
    supersedes_truth_id: int | None = None,
) -> LearningEventTruth:
    event_contract = MasteryLearningEventPayload(
        stable_event_key=stable_event_key,
        event_kind=event_kind,
        data_scope=data_scope,
        execution_mode=execution_mode,
        provider_role=provider_role,
        occurred_at=occurred_at,
        source_submission_id=source_submission_id,
        course_test_item_id=course_test_item_id,
        is_correct=is_correct,
        supersedes_truth_id=supersedes_truth_id,
    )
    eligibility_contract = MasteryEligibilityPayload(
        qualification_status=qualification_status,
        eligibility_reason_code=eligibility_reason_code,
        formal_gate_refs=formal_gate_refs,
    )
    safe_event_payload, safe_eligibility_payload = validate_mastery_event_payload(
        event_contract, eligibility_contract
    )
    event = db.scalar(
        select(LearningEvent).where(
            LearningEvent.user_id == user_id,
            LearningEvent.event_type == event_type,
            LearningEvent.idempotency_key == stable_event_key,
        )
    )
    if event is None:
        event = LearningEvent(
            user_id=user_id,
            course_id=course_id,
            event_type=event_type,
            contract_version="mastery.learning-event.v1",
            source_entity_type=source_entity_type,
            source_entity_id=source_entity_id,
            reason=reason,
            evidence_payload={"mastery_eligibility": safe_eligibility_payload},
            event_payload={
                "mastery_event": safe_event_payload,
                "question_mapping_ids": sorted(mapping.id for mapping in mappings),
            },
            source="mastery_projection",
            execution_mode=execution_mode,
            fallback_used=execution_mode == "fallback",
            idempotency_key=stable_event_key,
        )
        db.add(event)
        db.flush()
    truth = db.scalar(
        select(LearningEventTruth).where(LearningEventTruth.learning_event_id == event.id)
    )
    if truth is not None:
        return truth
    truth = LearningEventTruth(
        learning_event_id=event.id,
        user_id=user_id,
        course_id=course_id,
        data_scope=data_scope,
        execution_mode=execution_mode,
        provider_role=provider_role,
        event_kind=event_kind,
        occurred_at=occurred_at,
        stable_event_key=stable_event_key,
        source_submission_id=source_submission_id,
        course_test_item_id=course_test_item_id,
        question_sha256=question_sha256,
        reference_answer_sha256=reference_answer_sha256,
        scoring_rule_sha256=scoring_rule_sha256,
        grading_mode=grading_mode,
        is_correct=is_correct,
        qualification_status=qualification_status,
        eligibility_reason_code=eligibility_reason_code,
        formal_gate_refs=formal_gate_refs,
        supersedes_truth_id=supersedes_truth_id,
    )
    db.add(truth)
    db.flush()
    for mapping in mappings:
        db.add(
            LearningEventTruthMapping(
                learning_event_truth_id=truth.id,
                question_mapping_id=mapping.id,
            )
        )
    db.flush()
    return truth


def _current_truth_eligibility(
    db: Session,
    *,
    truth: LearningEventTruth,
    mappings: Sequence[QuestionKnowledgePointMapping],
    course_mappings: Sequence[tuple[CourseKnowledgePointMapping, KnowledgePoint]],
    points_by_id: dict[int, KnowledgePoint],
) -> tuple[bool, str, set[int]]:
    """Re-check every replay input against its current immutable contracts.

    Qualification at event-write time is deliberately preserved in the truth
    sidecar, but it is not blindly trusted.  A later source drift, review
    withdrawal, contract change or malformed cross-scope association must
    invalidate the derived state on the next replay.
    """

    affected_point_ids = {mapping.knowledge_point_id for mapping in mappings}
    if truth.event_kind == "exposure":
        affected_point_ids = {point.id for _mapping, point in course_mappings}
    if truth.qualification_status != "eligible":
        return False, truth.eligibility_reason_code, affected_point_ids
    event = db.get(LearningEvent, truth.learning_event_id)
    if (
        event is None
        or event.user_id != truth.user_id
        or event.course_id != truth.course_id
        or event.event_type != f"mastery_{truth.event_kind}"
        or event.idempotency_key != truth.stable_event_key
    ):
        return False, "learning_event_truth_link_mismatch", affected_point_ids
    if truth.event_kind in {"assessment", "correction"}:
        return _current_assessment_truth_eligibility(
            db,
            truth=truth,
            mappings=mappings,
            points_by_id=points_by_id,
        )
    if truth.event_kind == "exposure":
        return _current_exposure_truth_eligibility(
            db,
            truth=truth,
            course_mappings=course_mappings,
        )
    return False, "non_assessment_not_mastery_evidence", affected_point_ids


def _current_assessment_truth_eligibility(
    db: Session,
    *,
    truth: LearningEventTruth,
    mappings: Sequence[QuestionKnowledgePointMapping],
    points_by_id: dict[int, KnowledgePoint],
) -> tuple[bool, str, set[int]]:
    affected_point_ids = {mapping.knowledge_point_id for mapping in mappings}
    if not mappings:
        return False, "mapping_missing", affected_point_ids
    if truth.source_submission_id is None or truth.course_test_item_id is None:
        return False, "assessment_identity_missing", affected_point_ids
    if truth.event_kind == "correction":
        target = db.get(LearningEventTruth, truth.supersedes_truth_id)
        if (
            target is None
            or target.user_id != truth.user_id
            or target.course_id != truth.course_id
            or target.data_scope != truth.data_scope
            or target.event_kind not in {"assessment", "correction"}
            or target.source_submission_id != truth.source_submission_id
            or target.course_test_item_id != truth.course_test_item_id
        ):
            return False, "correction_target_mismatch", affected_point_ids
    submission = db.get(TestSubmission, truth.source_submission_id)
    item = db.get(CourseTestItem, truth.course_test_item_id)
    if (
        submission is None
        or submission.user_id != truth.user_id
        or submission.course_id != truth.course_id
        or item is None
        or item.course_id != truth.course_id
    ):
        return False, "assessment_scope_mismatch", affected_point_ids
    question_hash, reference_hash, scoring_hash, grading_mode = _item_contract(item)
    if (
        truth.question_sha256 != question_hash
        or truth.reference_answer_sha256 != reference_hash
        or truth.scoring_rule_sha256 != scoring_hash
    ):
        return False, "assessment_contract_drift", affected_point_ids
    if truth.event_kind == "assessment" and truth.grading_mode != grading_mode:
        return False, "grading_mode_contract_drift", affected_point_ids
    if truth.event_kind == "correction" and truth.grading_mode != "human_review":
        return False, "correction_review_contract_drift", affected_point_ids
    for mapping in mappings:
        point = points_by_id.get(mapping.knowledge_point_id)
        if (
            mapping.course_id != truth.course_id
            or mapping.course_test_item_id != truth.course_test_item_id
            or mapping.data_scope != truth.data_scope
            or point is None
            or point.data_scope != truth.data_scope
        ):
            return False, "mapping_scope_mismatch", affected_point_ids
        if (
            mapping.question_sha256 != question_hash
            or mapping.reference_answer_sha256 != reference_hash
            or mapping.scoring_rule_sha256 != scoring_hash
            or mapping.grading_mode != grading_mode
        ):
            return False, "mapping_contract_drift", affected_point_ids
        eligible, reason = _mapping_is_currently_eligible(db, mapping)
        if not eligible:
            return False, reason, affected_point_ids
    if truth.data_scope == "formal":
        if truth.execution_mode not in {"human_authored", "real_provider"}:
            return False, "formal_execution_mode_ineligible", affected_point_ids
        if not _formal_gate_refs_pass(_dict_or_none(truth.formal_gate_refs)):
            return False, "formal_gate_blocked", affected_point_ids
    return True, "eligible_current", affected_point_ids


def _current_exposure_truth_eligibility(
    db: Session,
    *,
    truth: LearningEventTruth,
    course_mappings: Sequence[tuple[CourseKnowledgePointMapping, KnowledgePoint]],
) -> tuple[bool, str, set[int]]:
    affected_point_ids = {point.id for _mapping, point in course_mappings}
    if not course_mappings:
        return False, "course_mapping_missing", affected_point_ids
    for mapping, point in course_mappings:
        if (
            mapping.course_id != truth.course_id
            or mapping.data_scope != truth.data_scope
            or point.data_scope != truth.data_scope
        ):
            return False, "course_mapping_scope_mismatch", affected_point_ids
        eligible, reason = _course_mapping_is_currently_eligible(db, mapping)
        if not eligible:
            return False, reason, affected_point_ids
    if truth.data_scope == "formal":
        if truth.execution_mode not in {"human_authored", "real_provider"}:
            return False, "formal_execution_mode_ineligible", affected_point_ids
        if not _formal_gate_refs_pass(_dict_or_none(truth.formal_gate_refs)):
            return False, "formal_gate_blocked", affected_point_ids
    return True, "eligible_current", affected_point_ids


def _mapping_is_currently_eligible(
    db: Session,
    mapping: QuestionKnowledgePointMapping,
) -> tuple[bool, str]:
    if mapping.data_scope != "formal":
        return (
            (True, "eligible_current")
            if mapping.review_status == "approved"
            else (False, "mapping_review_required")
        )
    if mapping.review_status != "approved":
        return False, "mapping_review_required"
    lineage = (
        db.get(ArtifactSourceLineage, mapping.source_lineage_id)
        if mapping.source_lineage_id is not None
        else None
    )
    if not _lineage_is_formal_candidate(lineage):
        return False, "source_lineage_ineligible"
    if not _formal_gate_refs_pass(_mapping_gate_refs(mapping)):
        return False, "formal_gate_blocked"
    if not _formal_gate_refs_pass(_dict_or_none(lineage.formal_gate_refs)):
        return False, "formal_gate_blocked"
    return True, "eligible_current"


def _course_mapping_is_currently_eligible(
    db: Session,
    mapping: CourseKnowledgePointMapping,
) -> tuple[bool, str]:
    if mapping.data_scope != "formal":
        return (
            (True, "eligible_current")
            if mapping.review_status == "approved"
            else (False, "mapping_review_required")
        )
    if mapping.review_status != "approved":
        return False, "mapping_review_required"
    lineage = (
        db.get(ArtifactSourceLineage, mapping.source_lineage_id)
        if mapping.source_lineage_id is not None
        else None
    )
    if not _lineage_is_formal_candidate(lineage):
        return False, "source_lineage_ineligible"
    if not _formal_gate_refs_pass(_mapping_gate_refs(mapping)):
        return False, "formal_gate_blocked"
    if not _formal_gate_refs_pass(_dict_or_none(lineage.formal_gate_refs)):
        return False, "formal_gate_blocked"
    return True, "eligible_current"


def _was_ever_mastered_in_event_history(
    *,
    point_id: int,
    truths: Sequence[LearningEventTruth],
    mappings_by_truth: dict[int, Sequence[QuestionKnowledgePointMapping]],
    current_eligibility: dict[int, tuple[bool, str, set[int]]],
) -> bool:
    """Reconstruct transient state from append-only facts, including voids.

    This intentionally does not inspect an older snapshot.  Rebuilding from an
    empty database and incrementally replaying the same facts therefore yields
    the same five-state result.
    """

    truths_by_id = {truth.id: truth for truth in truths}
    active: dict[
        tuple[int, int, int], tuple[LearningEventTruth, QuestionKnowledgePointMapping]
    ] = {}
    for truth in sorted(
        truths,
        key=lambda candidate: (
            _aware_datetime(candidate.occurred_at),
            candidate.stable_event_key,
        ),
    ):
        if truth.event_kind == "void" and truth.supersedes_truth_id is not None:
            target = truths_by_id.get(truth.supersedes_truth_id)
            if target is not None:
                for mapping in mappings_by_truth.get(target.id, ()):
                    if mapping.knowledge_point_id != point_id:
                        continue
                    if (
                        target.source_submission_id is None
                        or target.course_test_item_id is None
                    ):
                        continue
                    identity = (
                        target.source_submission_id,
                        target.course_test_item_id,
                        point_id,
                    )
                    if active.get(identity, (None, None))[0] is target:
                        active.pop(identity, None)
        elif (
            truth.event_kind in {"assessment", "correction"}
            and current_eligibility[truth.id][0]
        ):
            for mapping in mappings_by_truth.get(truth.id, ()):
                if (
                    mapping.knowledge_point_id != point_id
                    or truth.source_submission_id is None
                    or truth.course_test_item_id is None
                ):
                    continue
                active[
                    (truth.source_submission_id, truth.course_test_item_id, point_id)
                ] = (truth, mapping)
        if _assessment_metrics(list(active.values())).is_mastered:
            return True
    return False


def _assessment_qualification(
    db: Session,
    *,
    item: CourseTestItem,
    mappings: Sequence[QuestionKnowledgePointMapping],
    data_scope: str,
    execution_mode: str,
    is_correct: bool,
    was_answered: bool,
) -> tuple[str, str, dict[str, str] | None]:
    if not mappings:
        return "observation_only", "mapping_missing", None
    question_hash, reference_hash, scoring_hash, grading_mode = _item_contract(item)
    for mapping in mappings:
        if mapping.question_sha256 != question_hash:
            return "observation_only", "question_contract_drift", _mapping_gate_refs(mapping)
        if mapping.reference_answer_sha256 != reference_hash:
            return "observation_only", "reference_answer_contract_drift", _mapping_gate_refs(mapping)
        if mapping.scoring_rule_sha256 != scoring_hash:
            return "observation_only", "scoring_contract_drift", _mapping_gate_refs(mapping)
        if mapping.grading_mode != grading_mode:
            return "observation_only", "grading_mode_contract_drift", _mapping_gate_refs(mapping)
    if not was_answered:
        return "observation_only", "answer_missing", _mapping_gate_refs(mappings[0])
    if reference_hash is None:
        return "observation_only", "reference_answer_missing", _mapping_gate_refs(mappings[0])
    if grading_mode == "unverified":
        return "observation_only", "grading_unverified", _mapping_gate_refs(mappings[0])
    if grading_mode == "automatic_exact" and not is_correct:
        return "observation_only", "free_text_incorrect_unreviewed", _mapping_gate_refs(mappings[0])
    if data_scope != "formal":
        if any(mapping.review_status != "approved" for mapping in mappings):
            return "observation_only", "mapping_review_required", _mapping_gate_refs(mappings[0])
        return "eligible", "eligible_demo_or_test_evidence", _mapping_gate_refs(mappings[0])
    if execution_mode in {"seed", "mock", "fallback", "offline_rule"}:
        return "observation_only", "formal_execution_mode_ineligible", _mapping_gate_refs(mappings[0])
    for mapping in mappings:
        if mapping.review_status != "approved":
            return "observation_only", "mapping_review_required", _mapping_gate_refs(mapping)
        lineage = (
            db.get(ArtifactSourceLineage, mapping.source_lineage_id)
            if mapping.source_lineage_id is not None
            else None
        )
        if not _lineage_is_formal_candidate(lineage):
            return "observation_only", "source_lineage_ineligible", _mapping_gate_refs(mapping)
        if not _formal_gate_refs_pass(_mapping_gate_refs(mapping)):
            return "observation_only", "formal_gate_blocked", _mapping_gate_refs(mapping)
        if not _formal_gate_refs_pass(_dict_or_none(lineage.formal_gate_refs)):
            return "observation_only", "formal_gate_blocked", _dict_or_none(lineage.formal_gate_refs)
    return "eligible", "eligible_formal_evidence", _mapping_gate_refs(mappings[0])


def _exposure_qualification(
    db: Session,
    *,
    mappings: Sequence[tuple[CourseKnowledgePointMapping, KnowledgePoint]],
    data_scope: str,
    execution_mode: str,
) -> tuple[str, str, dict[str, str] | None]:
    if not mappings:
        return "observation_only", "course_mapping_missing", None
    if data_scope != "formal":
        if all(mapping.review_status == "approved" for mapping, _ in mappings):
            return "eligible", "eligible_demo_or_test_exposure", None
        return "observation_only", "mapping_review_required", None
    if execution_mode in {"seed", "mock", "fallback", "offline_rule"}:
        return "observation_only", "formal_execution_mode_ineligible", None
    for mapping, _ in mappings:
        lineage = (
            db.get(ArtifactSourceLineage, mapping.source_lineage_id)
            if mapping.source_lineage_id is not None
            else None
        )
        if mapping.review_status != "approved" or not _lineage_is_formal_candidate(lineage):
            return "observation_only", "source_lineage_ineligible", _mapping_gate_refs(mapping)
        if not _formal_gate_refs_pass(_mapping_gate_refs(mapping)):
            return "observation_only", "formal_gate_blocked", _mapping_gate_refs(mapping)
        if not _formal_gate_refs_pass(_dict_or_none(lineage.formal_gate_refs)):
            return "observation_only", "formal_gate_blocked", _dict_or_none(lineage.formal_gate_refs)
    return "eligible", "eligible_formal_exposure", _mapping_gate_refs(mappings[0][0])


def _project_point_status(
    *,
    point: KnowledgePoint,
    assessments: Sequence[tuple[LearningEventTruth, QuestionKnowledgePointMapping]],
    exposure_truths: Sequence[LearningEventTruth],
    was_ever_mastered: bool,
    has_invalidated_evidence: bool,
) -> tuple[str, str, float | None, str]:
    if has_invalidated_evidence:
        accuracy = _assessment_metrics(assessments).weighted_accuracy if assessments else None
        return (
            "needs_reassessment",
            "reassessment_required",
            accuracy,
            f"‘{point.label}’ 的映射、题目合约或来源血缘已失效；请在重新审核后补做测评。",
        )
    if not assessments:
        if exposure_truths:
            return (
                "exposed",
                "exposure_only",
                None,
                f"已记录对“{point.label}”的合格学习曝光，尚无合格测评证据。",
            )
        return (
            "unmeasured",
            "none",
            None,
            f"“{point.label}”尚未形成可用测量结论；这不代表低掌握度。",
        )
    metrics = _assessment_metrics(assessments)
    if metrics.is_mastered:
        return (
            "mastered",
            "threshold_met",
            metrics.weighted_accuracy,
            (
                f"已满足保守掌握阈值：{metrics.distinct_question_count} 道不同题目、"
                f"{metrics.distinct_submission_count} 次提交、加权正确率"
                f" {metrics.weighted_accuracy * 100:.0f}% 且最新证据正确。"
            ),
        )
    if was_ever_mastered and (not metrics.latest_is_correct or not metrics.is_mastered):
        return (
            "needs_reassessment",
            "reassessment_required",
            metrics.weighted_accuracy,
            "曾达到掌握门槛，但最新有效证据或更正后的证据要求重新测评确认。",
        )
    return (
        "learning",
        "insufficient",
        metrics.weighted_accuracy,
        (
            f"已有 {metrics.eligible_count} 条合格测评证据，但尚未同时达到"
            "两道不同题目、两次提交、80% 加权正确率及最新证据正确的掌握门槛。"
        ),
    )


class _AssessmentMetrics:
    def __init__(
        self,
        assessments: Sequence[tuple[LearningEventTruth, QuestionKnowledgePointMapping]],
    ) -> None:
        self.eligible_count = len(assessments)
        self.distinct_question_count = len(
            {truth.course_test_item_id for truth, _ in assessments if truth.course_test_item_id is not None}
        )
        self.distinct_submission_count = len(
            {truth.source_submission_id for truth, _ in assessments if truth.source_submission_id is not None}
        )
        denominator = sum(mapping.weight for _, mapping in assessments)
        numerator = sum(
            mapping.weight
            for truth, mapping in assessments
            if truth.is_correct is True
        )
        self.weighted_accuracy = numerator / denominator if denominator else 0.0
        self.latest_is_correct = assessments[-1][0].is_correct is True if assessments else False
        self.is_mastered = (
            self.distinct_question_count >= 2
            and self.distinct_submission_count >= 2
            and self.weighted_accuracy >= 0.8
            and self.latest_is_correct
        )


def _assessment_metrics(
    assessments: Sequence[tuple[LearningEventTruth, QuestionKnowledgePointMapping]],
) -> _AssessmentMetrics:
    return _AssessmentMetrics(assessments)


def _effective_assessments(
    assessments: Sequence[tuple[LearningEventTruth, QuestionKnowledgePointMapping]],
) -> list[tuple[LearningEventTruth, QuestionKnowledgePointMapping]]:
    """Keep the last event for a submission/item/point retry identity."""

    effective: dict[tuple[int, int, int], tuple[LearningEventTruth, QuestionKnowledgePointMapping]] = {}
    for truth, mapping in sorted(
        assessments,
        key=lambda row: (
            _aware_datetime(row[0].occurred_at),
            row[0].stable_event_key,
        ),
    ):
        if truth.source_submission_id is None or truth.course_test_item_id is None:
            continue
        effective[
            (truth.source_submission_id, truth.course_test_item_id, mapping.knowledge_point_id)
        ] = (truth, mapping)
    return sorted(
        effective.values(),
        key=lambda row: (_aware_datetime(row[0].occurred_at), row[0].stable_event_key),
    )


def _sync_legacy_weak_point_projection(
    db: Session,
    *,
    snapshots: Sequence[MasterySnapshot],
    truths: Sequence[LearningEventTruth],
) -> None:
    """Provide a formal-only compatibility view without overwriting Task7 rows."""

    truth_by_id = {truth.id: truth for truth in truths}
    for snapshot in snapshots:
        if snapshot.status not in {"learning", "needs_reassessment", "mastered"}:
            continue
        point = db.get(KnowledgePoint, snapshot.knowledge_point_id)
        if point is None:
            continue
        evidence_truths = db.scalars(
            select(LearningEventTruth)
            .join(
                MasterySnapshotEvidence,
                MasterySnapshotEvidence.learning_event_truth_id == LearningEventTruth.id,
            )
            .where(MasterySnapshotEvidence.mastery_snapshot_id == snapshot.id)
            .order_by(LearningEventTruth.occurred_at, LearningEventTruth.stable_event_key)
        ).all()
        event_ids = [truth.learning_event_id for truth in evidence_truths if truth.id in truth_by_id]
        existing = db.scalar(
            select(LearnerWeakPoint).where(
                LearnerWeakPoint.user_id == snapshot.user_id,
                LearnerWeakPoint.course_id == snapshot.course_id,
                LearnerWeakPoint.knowledge_key == point.knowledge_key,
            )
        )
        if existing is not None and existing.measurement_status != _LEGACY_MASTERY_MEASUREMENT:
            # Older Task7 projection remains its own compatibility source.
            continue
        status = "resolved" if snapshot.status == "mastered" else "active"
        if existing is None:
            db.add(
                LearnerWeakPoint(
                    user_id=snapshot.user_id,
                    course_id=snapshot.course_id,
                    knowledge_key=point.knowledge_key,
                    label=point.label,
                    status=status,
                    measurement_status=_LEGACY_MASTERY_MEASUREMENT,
                    observation_count=snapshot.eligible_observation_count,
                    first_event_id=event_ids[0] if event_ids else None,
                    latest_event_id=event_ids[-1] if event_ids else None,
                    version=_LEGACY_MASTERY_VERSION,
                )
            )
        else:
            existing.status = status
            existing.observation_count = snapshot.eligible_observation_count
            existing.first_event_id = event_ids[0] if event_ids else None
            existing.latest_event_id = event_ids[-1] if event_ids else None
            existing.version = _LEGACY_MASTERY_VERSION


def _course_mappings(
    db: Session,
    *,
    course_id: int,
    data_scope: str,
) -> list[tuple[CourseKnowledgePointMapping, KnowledgePoint]]:
    rows = db.execute(
        select(CourseKnowledgePointMapping, KnowledgePoint)
        .join(KnowledgePoint, KnowledgePoint.id == CourseKnowledgePointMapping.knowledge_point_id)
        .where(
            CourseKnowledgePointMapping.course_id == course_id,
            CourseKnowledgePointMapping.data_scope == data_scope,
            KnowledgePoint.data_scope == data_scope,
        )
        .order_by(
            CourseKnowledgePointMapping.mapping_version.desc(),
            KnowledgePoint.knowledge_key,
        )
    ).all()
    latest: dict[int, tuple[CourseKnowledgePointMapping, KnowledgePoint]] = {}
    for mapping, point in rows:
        latest.setdefault(point.id, (mapping, point))
    return sorted(latest.values(), key=lambda row: row[1].knowledge_key)


def _truth_mappings(
    db: Session,
    truth_id: int,
) -> list[QuestionKnowledgePointMapping]:
    return db.scalars(
        select(QuestionKnowledgePointMapping)
        .join(
            LearningEventTruthMapping,
            LearningEventTruthMapping.question_mapping_id == QuestionKnowledgePointMapping.id,
        )
        .where(LearningEventTruthMapping.learning_event_truth_id == truth_id)
        .order_by(QuestionKnowledgePointMapping.id)
    ).all()


def _projection_input_sha256(
    truths: Sequence[LearningEventTruth],
    mappings_by_truth: dict[int, Sequence[QuestionKnowledgePointMapping]],
    *,
    points_by_id: dict[int, KnowledgePoint],
    current_eligibility: dict[int, tuple[bool, str, set[int]]],
) -> str:
    payload: list[dict[str, Any]] = []
    truths_by_id = {truth.id: truth for truth in truths}
    for truth in sorted(
        truths,
        key=lambda candidate: (
            _aware_datetime(candidate.occurred_at),
            candidate.stable_event_key,
        ),
    ):
        mapping_payload = [
            {
                "knowledge_key": (
                    points_by_id[db_mapping.knowledge_point_id].knowledge_key
                    if db_mapping.knowledge_point_id in points_by_id
                    else f"unmapped:{db_mapping.knowledge_point_id}"
                ),
                "mapping_version": db_mapping.mapping_version,
                "question_sha256": db_mapping.question_sha256,
                "reference_answer_sha256": db_mapping.reference_answer_sha256,
                "scoring_rule_sha256": db_mapping.scoring_rule_sha256,
                "weight": db_mapping.weight,
            }
            for db_mapping in mappings_by_truth.get(truth.id, [])
        ]
        mapping_payload.sort(
            key=lambda mapping: (
                mapping["knowledge_key"],
                mapping["mapping_version"],
                mapping["question_sha256"],
                mapping["reference_answer_sha256"] or "",
                mapping["scoring_rule_sha256"] or "",
            )
        )
        is_currently_eligible, current_reason, affected_point_ids = current_eligibility[
            truth.id
        ]
        payload.append(
            {
                "stable_event_key": truth.stable_event_key,
                "event_kind": truth.event_kind,
                "occurred_at": _aware_datetime(truth.occurred_at).isoformat(),
                "is_correct": truth.is_correct,
                "qualification_status": truth.qualification_status,
                "eligibility_reason_code": truth.eligibility_reason_code,
                "formal_gate_refs": _dict_or_none(truth.formal_gate_refs),
                "supersedes_stable_event_key": next(
                    (
                        candidate.stable_event_key
                        for candidate in (truths_by_id.get(truth.supersedes_truth_id),)
                        if candidate is not None
                    ),
                    None,
                ),
                "mappings": mapping_payload,
                "current_eligibility": {
                    "eligible": is_currently_eligible,
                    "reason_code": current_reason,
                    "affected_knowledge_keys": sorted(
                        points_by_id[point_id].knowledge_key
                        for point_id in affected_point_ids
                        if point_id in points_by_id
                    ),
                },
            }
        )
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def _latest_mapped_course_id(db: Session, *, user_id: int, data_scope: str) -> int | None:
    return db.scalar(
        select(UserCourse.course_id)
        .join(
            CourseKnowledgePointMapping,
            CourseKnowledgePointMapping.course_id == UserCourse.course_id,
        )
        .where(
            UserCourse.user_id == user_id,
            CourseKnowledgePointMapping.data_scope == data_scope,
        )
        .order_by(UserCourse.updated_at.desc(), UserCourse.id.desc())
    )


def _ensure_course_is_owned(db: Session, *, user_id: int, course_id: int) -> None:
    exists = db.scalar(
        select(UserCourse.id).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )
    if exists is None:
        raise AppException(code=404, message="course not found")


def _require_truth(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    truth_id: int,
) -> LearningEventTruth:
    truth = db.scalar(
        select(LearningEventTruth).where(
            LearningEventTruth.id == truth_id,
            LearningEventTruth.user_id == user_id,
            LearningEventTruth.course_id == course_id,
        )
    )
    if truth is None:
        raise AppException(code=404, message="mastery evidence not found")
    return truth


def _has_prerequisite_path(
    db: Session,
    *,
    start_point_id: int,
    target_point_id: int,
) -> bool:
    frontier = [start_point_id]
    seen: set[int] = set()
    while frontier:
        current = frontier.pop()
        if current == target_point_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        frontier.extend(
            db.scalars(
                select(KnowledgePointPrerequisite.prerequisite_point_id).where(
                    KnowledgePointPrerequisite.knowledge_point_id == current
                )
            ).all()
        )
    return False


def _item_contract(item: CourseTestItem) -> tuple[str, str | None, str, str]:
    return (
        _sha256(item.question),
        _sha256_optional(item.answer),
        _scoring_rule_hash(item),
        _item_grading_mode(item),
    )


def _item_grading_mode(item: CourseTestItem) -> str:
    if not str(item.answer or "").strip():
        return "unverified"
    if str(item.question_type or "").strip() in {"single_choice", "multiple_choice"}:
        return "option_match"
    return "automatic_exact"


def _scoring_rule_hash(item: CourseTestItem) -> str:
    return _sha256(
        json.dumps(
            {
                "question_type": str(item.question_type or ""),
                "options": item.options if isinstance(item.options, list) else [],
                "score": item.score,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _mapping_matches_item(
    mapping: QuestionKnowledgePointMapping,
    *,
    question_hash: str,
    reference_hash: str | None,
    scoring_hash: str,
    grading_mode: str,
    review_status: str,
    source_lineage_id: int | None,
    formal_gate_refs: dict[str, str] | None,
) -> bool:
    expected_gate_refs = (
        _dict_or_none(formal_gate_refs or DEFAULT_FORMAL_GATE_REFS)
        if mapping.data_scope == "formal"
        else None
    )
    return (
        mapping.question_sha256 == question_hash
        and mapping.reference_answer_sha256 == reference_hash
        and mapping.scoring_rule_sha256 == scoring_hash
        and mapping.grading_mode == grading_mode
        and mapping.review_status == review_status
        and mapping.source_lineage_id == source_lineage_id
        and _dict_or_none(mapping.formal_gate_refs) == expected_gate_refs
    )


def _course_mapping_matches(
    mapping: CourseKnowledgePointMapping,
    *,
    review_status: str,
    source_lineage_id: int | None,
    formal_gate_refs: dict[str, str] | None,
) -> bool:
    expected_gate_refs = (
        _dict_or_none(formal_gate_refs or DEFAULT_FORMAL_GATE_REFS)
        if mapping.data_scope == "formal"
        else None
    )
    return (
        mapping.review_status == review_status
        and mapping.source_lineage_id == source_lineage_id
        and _dict_or_none(mapping.formal_gate_refs) == expected_gate_refs
    )


def _lineage_is_formal_candidate(lineage: ArtifactSourceLineage | None) -> bool:
    return bool(
        lineage is not None
        and lineage.data_scope == "formal"
        and lineage.execution_mode in {"real_provider", "human_authored"}
        and lineage.resolution_status == "resolved"
        and lineage.freshness_status == "fresh"
        and lineage.review_status == "reviewed"
    )


def _formal_gate_refs_pass(refs: dict[str, str] | None) -> bool:
    return bool(
        refs is not None
        and all(refs.get(key) == value for key, value in _REQUIRED_FORMAL_GATE_REFS.items())
    )


def _mapping_gate_refs(
    mapping: CourseKnowledgePointMapping | QuestionKnowledgePointMapping,
) -> dict[str, str] | None:
    return _dict_or_none(mapping.formal_gate_refs)


def _sha256(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _sha256_optional(value: str | None) -> str | None:
    normalized = str(value or "").strip()
    return _sha256(normalized) if normalized else None


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if value is None:
        return []
    return [str(value)]


def _item_knowledge_tags(item: CourseTestItem) -> list[str]:
    """Read legacy simple tags and Phase 4 structured tag storage safely."""

    raw = item.knowledge_tags
    if isinstance(raw, dict):
        raw = raw.get("knowledge_tags")
    return _string_list(raw)


def _phase4_assessment_item_key(item: CourseTestItem) -> str | None:
    raw = item.knowledge_tags
    if not isinstance(raw, dict):
        return None
    candidate = raw.get("item_id")
    normalized = str(candidate or "").strip()
    return normalized or None


def _aware_datetime(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _dict_or_none(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): str(item) for key, item in value.items()}


def _require_scope(data_scope: str) -> None:
    if data_scope not in _ALL_SCOPES:
        raise AppException(code=400, message="invalid mastery data scope")


def _remedial_hint(status: str, label: str) -> str | None:
    if status == "learning":
        return f"复习“{label}”后，使用两次独立提交完成至少两道不同题目。"
    if status == "needs_reassessment":
        return f"请先复核“{label}”的最新证据，再完成一次补救测评。"
    return None
