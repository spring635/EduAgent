"""Stage 12A read-only governance projections.

Every function in this module performs READ-ONLY queries against the
canonical knowledge / task / decision / learning facts.  No write path
exists here: content lifecycle, indexing, publishing and revocation are
Stage 12B controlled operations and are deliberately not implemented.

Projection rules:
- ``data_scope`` is always surfaced so Seed/Mock/demo rows are visibly
  distinguishable from formal facts (no silent mixing).
- truth dimensions (``execution_mode`` / ``provider_role`` /
  ``formal_gate_refs``) are passed through untouched; never invented.
- knowledge row content is limited to excerpt/heading metadata; full chunk
  text is not dumped into list responses.
- every aggregate exposes ``provenance`` with its data source tables so a
  dashboard number can be reproduced by a query.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from math import ceil
from typing import Any, Mapping

from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexEvent,
    RetrievalRun,
)
from app.models.mastery import MasterySnapshot
from app.models.multi_agent import MultiAgentTask
from app.models.profile import LearnerProfile
from app.models.review import ReviewLog
from app.models.user import UserAccount

_PAGE_SIZE_MAX = 100


def _page_payload(
    items: list[dict[str, Any]], *, page: int, page_size: int, total: int
) -> dict[str, Any]:
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": ceil(total / page_size) if total else 0,
    }


def _validate_page(page: int, page_size: int) -> None:
    if page < 1 or not 1 <= page_size <= _PAGE_SIZE_MAX:
        raise AppException(
            code=422,
            message="invalid pagination",
            error={"error_code": "invalid_pagination"},
        )


def _unsupported_sort(sort_by: str) -> None:
    raise AppException(
        code=422,
        message="unsupported sort",
        error={"error_code": "unsupported_sort", "field": sort_by},
    )


def _safe_label(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _count_query(db: Session, stmt: Select[Any]) -> int:
    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    return int(db.scalar(count_stmt) or 0)


# ---------------------------------------------------------------------------
# Knowledge governance (documents / chunks / index / retrieval)
# ---------------------------------------------------------------------------


def _document_projection(doc: KnowledgeDocument) -> dict[str, Any]:
    return {
        "id": doc.id,
        "knowledge_base_id": doc.knowledge_base_id,
        "document_key": doc.document_key,
        "source_path": doc.source_path,
        "source_format": doc.source_format,
        "data_scope": doc.data_scope,
        "status": doc.status,
        "title": doc.title,
        "created_at": _iso(doc.created_at),
        "updated_at": _iso(doc.updated_at),
    }


def list_knowledge_documents(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    data_scope: str | None = None,
    status: str | None = None,
    knowledge_base_id: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "created_at": KnowledgeDocument.created_at,
        "updated_at": KnowledgeDocument.updated_at,
        "source_path": KnowledgeDocument.source_path,
        "document_key": KnowledgeDocument.document_key,
        "status": KnowledgeDocument.status,
    }
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if data_scope:
        filters.append(KnowledgeDocument.data_scope == data_scope)
    if status:
        filters.append(KnowledgeDocument.status == status)
    if knowledge_base_id:
        filters.append(KnowledgeDocument.knowledge_base_id == knowledge_base_id)
    if search:
        like = f"%{search}%"
        filters.append(
            or_(
                KnowledgeDocument.title.like(like),
                KnowledgeDocument.document_key.like(like),
                KnowledgeDocument.source_path.like(like),
            )
        )
    stmt = select(KnowledgeDocument).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_document_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_knowledge_document_detail(db: Session, *, document_id: int) -> dict[str, Any]:
    doc = db.get(KnowledgeDocument, document_id)
    if doc is None:
        raise AppException(
            code=404,
            message="knowledge document not found",
            error={"error_code": "knowledge_document_not_found"},
        )
    versions = db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.created_at.desc())
    ).all()
    return {
        **_document_projection(doc),
        "versions": [
            {
                "id": v.id,
                "version_key": v.version_key,
                "source_version": v.source_version,
                "source_sha256": v.source_sha256,
                "source_size_bytes": v.source_size_bytes,
                "media_type": v.media_type,
                "parser_name": v.parser_name,
                "parser_version": v.parser_version,
                "parse_status": v.parse_status,
                "parse_error_code": v.parse_error_code,
                "execution_mode": v.execution_mode,
                "provider_role": v.provider_role,
                "data_scope": v.data_scope,
                "formal_gate_refs": v.formal_gate_refs,
                "created_at": _iso(v.created_at),
            }
            for v in versions
        ],
    }


def _chunk_projection(chunk: CanonicalChunk) -> dict[str, Any]:
    return {
        "id": chunk.id,
        "document_version_id": chunk.document_version_id,
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "data_scope": chunk.data_scope,
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "sequence_no": chunk.sequence_no,
        "heading_path": chunk.heading_path,
        "occurrence_index": chunk.occurrence_index,
        "excerpt": chunk.excerpt,
        "content_sha256": chunk.content_sha256,
        "verification_status": chunk.verification_status,
    }


def list_canonical_chunks(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "id",
    sort_order: str = "desc",
    data_scope: str | None = None,
    knowledge_base_id: str | None = None,
    document_version_id: int | None = None,
    verification_status: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "id": CanonicalChunk.id,
        "sequence_no": CanonicalChunk.sequence_no,
        "created_at": None,  # not present on chunk; fall back to id ordering
    }
    if sort_by == "created_at":
        sort_by = "id"
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if data_scope:
        filters.append(CanonicalChunk.data_scope == data_scope)
    if knowledge_base_id:
        filters.append(CanonicalChunk.knowledge_base_id == knowledge_base_id)
    if document_version_id:
        filters.append(CanonicalChunk.document_version_id == document_version_id)
    if verification_status:
        filters.append(
            CanonicalChunk.verification_status == verification_status
        )
    stmt = select(CanonicalChunk).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_chunk_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _index_projection(index: IndexVersion) -> dict[str, Any]:
    return {
        "id": index.id,
        "index_key": index.index_key,
        "knowledge_base_id": index.knowledge_base_id,
        "version_key": index.version_key,
        "data_scope": index.data_scope,
        "status": index.status,
        "signature_sha256": index.signature_sha256,
        "signature_complete": index.signature_complete,
        "source_set_sha256": index.source_set_sha256,
        "execution_mode": index.execution_mode,
        "provider_role": index.provider_role,
        "formal_gate_refs": index.formal_gate_refs,
        "failure_code": index.failure_code,
        "built_at": _iso(index.built_at),
        "validated_at": _iso(index.validated_at),
        "created_at": _iso(index.created_at),
    }


def list_index_versions(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    data_scope: str | None = None,
    status: str | None = None,
    index_key: str | None = None,
    execution_mode: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "created_at": IndexVersion.created_at,
        "updated_at": IndexVersion.updated_at,
        "status": IndexVersion.status,
        "index_key": IndexVersion.index_key,
    }
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if data_scope:
        filters.append(IndexVersion.data_scope == data_scope)
    if status:
        filters.append(IndexVersion.status == status)
    if index_key:
        filters.append(IndexVersion.index_key == index_key)
    if execution_mode:
        filters.append(IndexVersion.execution_mode == execution_mode)
    stmt = select(IndexVersion).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_index_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_index_version_detail(db: Session, *, index_id: int) -> dict[str, Any]:
    index = db.get(IndexVersion, index_id)
    if index is None:
        raise AppException(
            code=404,
            message="index version not found",
            error={"error_code": "index_version_not_found"},
        )
    return {
        **_index_projection(index),
        "signature_payload": index.signature_payload,
        "parser_signature": index.parser_signature,
        "chunker_signature": index.chunker_signature,
        "embedding_signature": index.embedding_signature,
        "retrieval_config": index.retrieval_config,
    }


def _index_event_projection(event: KnowledgeIndexEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "pointer_id": event.pointer_id,
        "index_key": event.index_key,
        "knowledge_base_id": event.knowledge_base_id,
        "data_scope": event.data_scope,
        "event_type": event.event_type,
        "from_index_version_id": event.from_index_version_id,
        "to_index_version_id": event.to_index_version_id,
        "from_revision": event.from_revision,
        "to_revision": event.to_revision,
        "reason_code": event.reason_code,
        "created_at": _iso(event.created_at),
    }


def list_index_events(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_order: str = "desc",
    index_key: str | None = None,
    data_scope: str | None = None,
    event_type: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    filters = []
    if index_key:
        filters.append(KnowledgeIndexEvent.index_key == index_key)
    if data_scope:
        filters.append(KnowledgeIndexEvent.data_scope == data_scope)
    if event_type:
        filters.append(KnowledgeIndexEvent.event_type == event_type)
    stmt = select(KnowledgeIndexEvent).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        KnowledgeIndexEvent.created_at.desc()
        if sort_order == "desc"
        else KnowledgeIndexEvent.created_at.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_index_event_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _retrieval_projection(run: RetrievalRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "run_key": run.run_key,
        "query_sha256": run.query_sha256,
        "purpose": run.purpose,
        "knowledge_base_id": run.knowledge_base_id,
        "data_scope": run.data_scope,
        "index_version_id": run.index_version_id,
        "top_k": run.top_k,
        "status": run.status,
        "candidate_count": run.candidate_count,
        "latency_ms": run.latency_ms,
        "fallback_used": run.fallback_used,
        "fallback_reason_code": run.fallback_reason_code,
        "safety_reason_code": run.safety_reason_code,
        "physical_call_count": run.physical_call_count,
        "external_call_count": run.external_call_count,
        "external_cost_usd": float(run.external_cost_usd or Decimal("0")),
        "execution_mode": run.execution_mode,
        "provider_role": run.provider_role,
        "truth_dimensions": run.truth_dimensions,
        "created_at": _iso(run.created_at),
    }


def list_retrieval_runs(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    data_scope: str | None = None,
    purpose: str | None = None,
    status: str | None = None,
    fallback_used: bool | None = None,
    execution_mode: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "created_at": RetrievalRun.created_at,
        "latency_ms": RetrievalRun.latency_ms,
        "candidate_count": RetrievalRun.candidate_count,
    }
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if data_scope:
        filters.append(RetrievalRun.data_scope == data_scope)
    if purpose:
        filters.append(RetrievalRun.purpose == purpose)
    if status:
        filters.append(RetrievalRun.status == status)
    if fallback_used is not None:
        filters.append(RetrievalRun.fallback_used == fallback_used)
    if execution_mode:
        filters.append(RetrievalRun.execution_mode == execution_mode)
    stmt = select(RetrievalRun).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_retrieval_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _lineage_projection(row: ArtifactSourceLineage) -> dict[str, Any]:
    return {
        "id": row.id,
        "artifact_type": row.artifact_type,
        "artifact_id": row.artifact_id,
        "artifact_version": row.artifact_version,
        "knowledge_base_id": row.knowledge_base_id,
        "canonical_ref_hash": row.canonical_ref_hash,
        "document_version_id": row.document_version_id,
        "canonical_chunk_id": row.canonical_chunk_id,
        "index_version_id": row.index_version_id,
        "resolution_status": row.resolution_status,
        "freshness_status": row.freshness_status,
        "review_status": row.review_status,
        "unresolved_reason_code": row.unresolved_reason_code,
        "stale_reason_code": row.stale_reason_code,
        "data_scope": row.data_scope,
        "execution_mode": row.execution_mode,
        "provider_role": row.provider_role,
        "formal_gate_refs": row.formal_gate_refs,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def list_artifact_lineage(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_order: str = "desc",
    data_scope: str | None = None,
    artifact_type: str | None = None,
    resolution_status: str | None = None,
    freshness_status: str | None = None,
    review_status: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    filters = []
    if data_scope:
        filters.append(ArtifactSourceLineage.data_scope == data_scope)
    if artifact_type:
        filters.append(ArtifactSourceLineage.artifact_type == artifact_type)
    if resolution_status:
        filters.append(
            ArtifactSourceLineage.resolution_status == resolution_status
        )
    if freshness_status:
        filters.append(
            ArtifactSourceLineage.freshness_status == freshness_status
        )
    if review_status:
        filters.append(ArtifactSourceLineage.review_status == review_status)
    stmt = select(ArtifactSourceLineage).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        ArtifactSourceLineage.created_at.desc()
        if sort_order == "desc"
        else ArtifactSourceLineage.created_at.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_lineage_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


# ---------------------------------------------------------------------------
# Task / decision / evidence governance
# ---------------------------------------------------------------------------


def _multi_agent_projection(task: MultiAgentTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "contract_version": task.contract_version,
        "generation_task_id": task.generation_task_id,
        "state": task.state,
        "current_round": task.current_round,
        "idempotency_key": task.idempotency_key,
        "max_rounds": task.max_rounds,
        "budget_used": task.budget_used,
        "budget_limit": task.budget_limit,
        "data_scope": task.data_scope,
        "execution_mode": task.execution_mode,
        "provider_role": task.provider_role,
        "formal_gate_refs": getattr(task, "formal_gate_refs", None),
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
        "finalized_at": _iso(task.finalized_at),
    }


def list_multi_agent_tasks(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    state: str | None = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
    generation_task_id: int | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "created_at": MultiAgentTask.created_at,
        "updated_at": MultiAgentTask.updated_at,
        "state": MultiAgentTask.state,
        "current_round": MultiAgentTask.current_round,
    }
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if state:
        filters.append(MultiAgentTask.state == state)
    if data_scope:
        filters.append(MultiAgentTask.data_scope == data_scope)
    if execution_mode:
        filters.append(MultiAgentTask.execution_mode == execution_mode)
    if generation_task_id:
        filters.append(
            MultiAgentTask.generation_task_id == generation_task_id
        )
    stmt = select(MultiAgentTask).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_multi_agent_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_multi_agent_task_detail(
    db: Session, *, task_id: int
) -> dict[str, Any]:
    task = db.get(MultiAgentTask, task_id)
    if task is None:
        raise AppException(
            code=404,
            message="multi-agent task not found",
            error={"error_code": "multi_agent_task_not_found"},
        )
    from app.models.multi_agent import (
        MultiAgentArbitration,
        MultiAgentCritique,
        MultiAgentDispute,
        MultiAgentProposal,
        MultiAgentRevision,
        MultiAgentVote,
    )

    def _count(model: Any) -> int:
        return int(
            db.scalar(
                select(func.count()).select_from(model).where(model.task_id == task.id)
            )
            or 0
        )

    return {
        **_multi_agent_projection(task),
        "artifact_counts": {
            "proposals": _count(MultiAgentProposal),
            "critiques": _count(MultiAgentCritique),
            "votes": _count(MultiAgentVote),
            "disputes": _count(MultiAgentDispute),
            "arbitrations": _count(MultiAgentArbitration),
            "revisions": _count(MultiAgentRevision),
        },
    }


def _review_log_projection(log: ReviewLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "contract_version": log.contract_version,
        "review_card_id": log.review_card_id,
        "review_session_id": log.review_session_id,
        "user_id": log.user_id,
        "course_id": log.course_id,
        "knowledge_point_id": log.knowledge_point_id,
        "data_scope": log.data_scope,
        "execution_mode": log.execution_mode,
        "provider_role": log.provider_role,
        "stable_event_key": log.stable_event_key,
        "reviewed_at": _iso(log.reviewed_at),
        "rating": log.rating,
        "is_correct": log.is_correct,
        "hint_used": log.hint_used,
        "attempt_count": log.attempt_count,
        "qualification_status": log.qualification_status,
        "qualification_reason_code": log.qualification_reason_code,
        "retrievability_at_review": log.retrievability_at_review,
        "input_sha256": log.input_sha256,
        "created_at": _iso(log.created_at),
    }


def list_review_logs(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str = "reviewed_at",
    sort_order: str = "desc",
    user_id: int | None = None,
    course_id: int | None = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
    qualification_status: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    allowed = {
        "reviewed_at": ReviewLog.reviewed_at,
        "created_at": ReviewLog.created_at,
        "attempt_count": ReviewLog.attempt_count,
    }
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    filters = []
    if user_id:
        filters.append(ReviewLog.user_id == user_id)
    if course_id:
        filters.append(ReviewLog.course_id == course_id)
    if data_scope:
        filters.append(ReviewLog.data_scope == data_scope)
    if execution_mode:
        filters.append(ReviewLog.execution_mode == execution_mode)
    if qualification_status:
        filters.append(
            ReviewLog.qualification_status == qualification_status
        )
    stmt = select(ReviewLog).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        column.desc() if sort_order == "desc" else column.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_review_log_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


# ---------------------------------------------------------------------------
# Learning-state read-only projections
# ---------------------------------------------------------------------------


def _profile_projection(profile: LearnerProfile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "user_id": profile.user_id,
        "education_level": profile.education_level,
        "major": profile.major,
        "grade": profile.grade,
        "skill_tags": profile.skill_tags,
        "project_experience": profile.project_experience,
        "learning_goal": profile.learning_goal,
        "target_level": profile.target_level,
        "learning_preference": profile.learning_preference,
        "weekly_time": profile.weekly_time,
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores,
        "weak_points": profile.weak_points,
        "strong_points": profile.strong_points,
        "recommended_difficulty": profile.recommended_difficulty,
        "profile_source": profile.profile_source,
        "last_diagnosis_at": _iso(profile.last_diagnosis_at),
        "created_at": _iso(profile.created_at),
        "updated_at": _iso(profile.updated_at),
    }


def list_learner_profiles(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_order: str = "desc",
    user_id: int | None = None,
    profile_source: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    filters = []
    if user_id:
        filters.append(LearnerProfile.user_id == user_id)
    if profile_source:
        filters.append(LearnerProfile.profile_source == profile_source)
    stmt = select(LearnerProfile).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        LearnerProfile.updated_at.desc()
        if sort_order == "desc"
        else LearnerProfile.updated_at.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_profile_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _mastery_projection(snapshot: MasterySnapshot) -> dict[str, Any]:
    return {
        "id": snapshot.id,
        "projection_run_id": snapshot.projection_run_id,
        "user_id": snapshot.user_id,
        "course_id": snapshot.course_id,
        "knowledge_point_id": snapshot.knowledge_point_id,
        "data_scope": snapshot.data_scope,
        "status": snapshot.status,
        "evidence_level": snapshot.evidence_level,
        "eligible_observation_count": snapshot.eligible_observation_count,
        "distinct_question_count": snapshot.distinct_question_count,
        "distinct_submission_count": snapshot.distinct_submission_count,
        "weighted_accuracy": snapshot.weighted_accuracy,
        "latest_evidence_at": _iso(snapshot.latest_evidence_at),
        "explanation": snapshot.explanation,
        "created_at": _iso(snapshot.created_at),
    }


def list_mastery_snapshots(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_order: str = "desc",
    user_id: int | None = None,
    course_id: int | None = None,
    data_scope: str | None = None,
    evidence_level: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    filters = []
    if user_id:
        filters.append(MasterySnapshot.user_id == user_id)
    if course_id:
        filters.append(MasterySnapshot.course_id == course_id)
    if data_scope:
        filters.append(MasterySnapshot.data_scope == data_scope)
    if evidence_level:
        filters.append(MasterySnapshot.evidence_level == evidence_level)
    stmt = select(MasterySnapshot).where(*filters)
    total = _count_query(db, stmt)
    ordered = stmt.order_by(
        MasterySnapshot.created_at.desc()
        if sort_order == "desc"
        else MasterySnapshot.created_at.asc()
    )
    rows = db.scalars(
        ordered.offset((page - 1) * page_size).limit(page_size)
    ).all()
    return _page_payload(
        [_mastery_projection(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


# ---------------------------------------------------------------------------
# Governance overview with reproducible provenance
# ---------------------------------------------------------------------------


def get_governance_overview(db: Session) -> dict[str, Any]:
    """Aggregate read-only counters, each with a reproducible data source.

    Every number is derived from a concrete table + filter so a reviewer can
    re-run the underlying query.  Seed/demo rows are counted separately via
    ``data_scope`` so Demo facts never masquerade as production facts.
    """

    def _count(model: Any, *filters: Any) -> int:
        stmt = select(func.count()).select_from(model)
        if filters:
            stmt = stmt.where(*filters)
        return int(db.scalar(stmt) or 0)

    prod_scope = "formal"
    return {
        "knowledge": {
            "documents_total": _count(KnowledgeDocument),
            "documents_formal": _count(
                KnowledgeDocument, KnowledgeDocument.data_scope == prod_scope
            ),
            "chunks_total": _count(CanonicalChunk),
            "index_versions_total": _count(IndexVersion),
            "index_versions_validated": _count(
                IndexVersion, IndexVersion.status == "validated"
            ),
            "retrieval_runs_total": _count(RetrievalRun),
            "retrieval_runs_fallback": _count(
                RetrievalRun, RetrievalRun.fallback_used.is_(True)
            ),
            "lineage_total": _count(ArtifactSourceLineage),
            "lineage_stale_needs_review": _count(
                ArtifactSourceLineage,
                ArtifactSourceLineage.review_status == "needs_review",
            ),
        },
        "tasks": {
            "generation_tasks_total": _count_any(
                db,
                "generation_task",
            ),
            "multi_agent_tasks_total": _count(MultiAgentTask),
            "multi_agent_finalized": _count(
                MultiAgentTask, MultiAgentTask.state.in_(
                    ("FINALIZED", "UNRESOLVED")
                )
            ),
        },
        "learning": {
            "learner_profiles_total": _count(LearnerProfile),
            "mastery_snapshots_total": _count(MasterySnapshot),
            "review_logs_total": _count(ReviewLog),
            "review_logs_human_authored": _count(
                ReviewLog,
                ReviewLog.execution_mode == "human_authored",
            ),
        },
        "provenance": {
            "data_scope": "admin_read_only_projection",
            "data_sources": [
                "knowledge_document",
                "document_version",
                "canonical_chunk",
                "index_version",
                "knowledge_index_event",
                "retrieval_run",
                "artifact_source_lineage",
                "generation_task",
                "multi_agent_task",
                "learner_profile",
                "mastery_snapshot",
                "review_log",
            ],
            "reproducibility": "每个计数均可通过对应表 + 过滤条件重跑；"
            "formal 计数按 data_scope='formal' 隔离，"
            "Seed/Mock/demo 行不并入 formal 口径。",
        },
    }


def _count_any(db: Session, table_name: str) -> int:
    from sqlalchemy import text

    try:
        return int(
            db.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar() or 0
        )
    except Exception:
        return 0


def _test_item_projection(item: Any) -> dict[str, Any]:
    return {
        "id": item.id,
        "course_id": item.course_id,
        "question_type": item.question_type,
        "question": item.question,
        "options": item.options,
        "knowledge_tags": item.knowledge_tags,
        "difficulty": item.difficulty,
        "score": item.score,
        "created_at": _iso(item.created_at) if hasattr(item, "created_at") else None,
    }


def list_test_items(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    course_id: int | None = None,
    question_type: str | None = None,
    difficulty: str | None = None,
) -> dict[str, Any]:
    """Read-only test-item operations view (Stage 12B: 测试用例仅只读)."""
    _validate_page(page, page_size)
    from app.models.course import CourseTestItem

    filters = []
    if course_id:
        filters.append(CourseTestItem.course_id == course_id)
    if question_type:
        filters.append(CourseTestItem.question_type == question_type)
    if difficulty:
        filters.append(CourseTestItem.difficulty == difficulty)
    stmt = select(CourseTestItem).where(*filters)
    total = int(
        db.scalar(
            select(func.count()).select_from(stmt.order_by(None).subquery())
        )
        or 0
    )
    rows = db.scalars(
        stmt.order_by(CourseTestItem.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [_test_item_projection(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": ceil(total / page_size) if total else 0,
    }
