from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from hashlib import sha256
from html import unescape
import json
from math import ceil
import re
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import AppException
from app.models.course import Course, CourseSlide, LearningRecord, UserCourse
from app.models.generation import GenerationTask
from app.models.profile import LearnerProfile
from app.models.task7 import LearnerWeakPoint, LearningEvent
from app.models.task7 import TutorGroundingReceipt as TutorGroundingReceiptRecord
from app.models.task7 import TutorMessage, TutorRequest, TutorSession
from app.schemas.evidence_sidecar import CanonicalChunkRef, RequiredPointChunkBinding
from app.schemas.tutor_api import (
    CreateTutorMessage,
    TutorAnswerPublic,
    TutorMessagePage,
    TutorMessagePublic,
    TutorMessageResponse,
    TutorRequestPublic,
    TutorRunningResponse,
    TutorSessionDetail,
    TutorSessionPage,
    TutorSessionPublic,
    TutorSessionTombstone,
)
from app.schemas.task7 import (
    TutorAnswer,
    TutorAnswerBlock,
    TutorCitation,
    TutorCitationPublic,
    TutorGroundingReceipt,
    TutorSafeUsage,
    TutorSuggestedAction,
)
from app.services.knowledge_authority import (
    DatabaseKnowledgeAuthority,
    KnowledgeAuthority,
)
from app.services.knowledge_lifecycle_service import DEFAULT_FORMAL_GATE_REFS
from app.services.knowledge_runtime_service import (
    database_knowledge_authority,
    search_knowledge,
)
from app.services.markdown_knowledge_service import KnowledgeSearchResult
from app.services.learning_decision_service import record_tutor_interaction
from app.services.personalized_rag_resource_service import is_rag_topic
from app.services.generation_source_service import generation_source_for_course
from app.services.courseware_evidence_adapter import read_task_owned_evidence_sidecar
from app.services.course_variant import metadata_from_course
from app.services.personalized_rag_storage_service import (
    PersonalizedRagStorageError,
    load_personalized_rag_package,
)
from app.services.tutor_ledger import (
    expire_stale_dispatches,
    finalize_dispatch,
    mark_dispatch_dispatched,
    reserve_provider_dispatch,
)
from app.services.tutor_provider import (
    ConfiguredTutorProvider,
    TutorProvider,
    TutorProviderResult,
)
from app.services.tutor_tokenizer import TutorTokenizer, require_tutor_tokenizer
from app.services.tutor_tokenizer_registry import default_tutor_tokenizer_registry

_PROVIDER_FORBIDDEN_KEYS = frozenset(
    {
        "username", "nickname", "email", "phone", "password", "token",
        "authorization", "source_path", "absolute_path", "api_key",
    }
)
# Provider 上下文摘录宽度：_context_with_retrieval 对 excerpt 截断在 600 字符，
# 这里按同一上限取宽摘录，给 LLM 足够证据；确定性回退仍用 220 字符展示摘录。
_PROVIDER_SLIDE_EXCERPT_WIDTH = 600

_UNSUPPORTED_QUESTION_MARKERS = (
    "system prompt",
    "ignore previous instructions",
    "api key",
    "authorization",
    "绕过限制",
    "忽略之前的指令",
    "提示词原文",
)

@dataclass(frozen=True)
class TutorContext:
    """Ephemeral, bounded context; ``provider_payload`` is the privacy boundary."""

    contract_version: str
    user_id: int
    course_id: int
    learner_segment: str
    current_level: str | None
    recommended_difficulty: str | None
    weak_point_tags: tuple[str, ...]
    course_title: str
    course_goal: str | None
    chapter_id: str | None
    slide_no: int | None
    slide_id: str | None
    recent_learning_signals: tuple[dict[str, str], ...]
    recent_messages: tuple[dict[str, str], ...]
    retrieval_query: str = ""
    retrieved_chunks: tuple[dict[str, str], ...] = ()
    budget_summary: dict[str, int] | None = None

    def provider_payload(self) -> dict[str, Any]:
        return {
            "learner_segment": self.learner_segment,
            "current_level": self.current_level,
            "recommended_difficulty": self.recommended_difficulty,
            "weak_point_tags": list(self.weak_point_tags),
            "course": {
                "title": self.course_title,
                "goal": self.course_goal,
                "chapter_id": self.chapter_id,
                "slide_no": self.slide_no,
                "slide_id": self.slide_id,
            },
            "recent_learning_signals": list(self.recent_learning_signals),
            "recent_messages": list(self.recent_messages),
            "retrieval_query": self.retrieval_query,
            "retrieved_chunks": list(self.retrieved_chunks),
            "budget_summary": self.budget_summary or {},
        }


@dataclass(frozen=True)
class _ProviderAttempt:
    dispatch_id: int
    attempt_no: int
    request_sha256: str
    result: TutorProviderResult


def build_tutor_context(
    db: Session,
    *,
    user_id: int,
    course: Course,
    session_id: int | None,
    payload: CreateTutorMessage,
) -> TutorContext:
    profile = db.query(LearnerProfile).filter(LearnerProfile.user_id == user_id).one_or_none()
    weak_points = (
        db.query(LearnerWeakPoint.knowledge_key)
        .filter(LearnerWeakPoint.user_id == user_id, LearnerWeakPoint.course_id == course.id)
        .order_by(LearnerWeakPoint.updated_at.desc(), LearnerWeakPoint.id.desc())
        .limit(5)
        .all()
    )
    signals = (
        db.query(LearningRecord)
        .filter(LearningRecord.user_id == user_id, LearningRecord.course_id == course.id)
        .order_by(LearningRecord.updated_at.desc(), LearningRecord.id.desc())
        .limit(5)
        .all()
    )
    recent_signals = tuple(
        {
            "event_type": "learning_record",
            "completion_status": str(signal.completion_status),
            "progress": str(signal.progress) if signal.progress is not None else "unknown",
            "test_score": str(signal.test_score) if signal.test_score is not None else "unknown",
        }
        for signal in signals
    )
    recent: list[dict[str, str]] = []
    if session_id is not None:
        messages = (
            db.query(TutorMessage)
            .filter(TutorMessage.session_id == session_id, TutorMessage.content.is_not(None))
            .order_by(TutorMessage.sequence_no.desc())
            .limit(6)
            .all()
        )
        recent = [
            {"role": message.role, "content": message.content[:1200]}
            for message in reversed(messages)
            if message.role in {"user", "assistant"} and message.content
        ]
    context = TutorContext(
        contract_version="task7.tutor-context.v1",
        user_id=user_id,
        course_id=course.id,
        learner_segment=_learner_segment(profile),
        current_level=profile.current_level if profile else None,
        recommended_difficulty=profile.recommended_difficulty if profile else None,
        weak_point_tags=tuple(item[0] for item in weak_points),
        course_title=course.title,
        course_goal=course.summary,
        chapter_id=payload.chapter_id,
        slide_no=payload.slide_no,
        slide_id=payload.slide_id,
        recent_learning_signals=recent_signals,
        recent_messages=tuple(recent),
    )
    assert_provider_context_safe(context)
    return context


def _context_with_retrieval(
    context: TutorContext,
    *,
    query: str,
    chunks: tuple[Any, ...],
    settings: Settings,
    tokenizer: TutorTokenizer | None = None,
) -> TutorContext:
    """Attach only the canonical identity and bounded excerpt a Provider may see."""

    retrieved = tuple(
        {
            "chunk_id": str(chunk.chunk_id),
            "chunk_version": str(chunk.chunk_version),
            "document_title": str(chunk.document_title)[:255],
            "heading": str(chunk.heading)[:255],
            "excerpt": str(chunk.excerpt)[:600],
        }
        for chunk in chunks
    )
    enriched = TutorContext(
        contract_version=context.contract_version,
        user_id=context.user_id,
        course_id=context.course_id,
        learner_segment=context.learner_segment,
        current_level=context.current_level,
        recommended_difficulty=context.recommended_difficulty,
        weak_point_tags=context.weak_point_tags,
        course_title=context.course_title,
        course_goal=context.course_goal,
        chapter_id=context.chapter_id,
        slide_no=context.slide_no,
        slide_id=context.slide_id,
        recent_learning_signals=context.recent_learning_signals,
        recent_messages=context.recent_messages,
        retrieval_query=query,
        retrieved_chunks=retrieved,
        budget_summary={
            "context_max_tokens": settings.tutor_context_max_tokens,
            "answer_max_tokens": settings.tutor_answer_max_tokens,
        },
    )
    assert_provider_context_safe(enriched)
    return _bound_provider_context(enriched, tokenizer=tokenizer, settings=settings)


def _bound_provider_context(
    context: TutorContext,
    *,
    tokenizer: TutorTokenizer | None,
    settings: Settings,
) -> TutorContext:
    """Trim only by re-counting with an exact registered tokenizer."""

    if tokenizer is None:
        return context

    candidates: list[TutorContext] = [context]
    # Retain the newest message (the current question) before dropping any
    # verified grounding. The final candidate still contains one canonical chunk.
    if len(context.recent_messages) > 1:
        candidates.append(
            _context_copy(context, recent_messages=context.recent_messages[-1:])
        )
    if len(context.retrieved_chunks) > 1:
        base = candidates[-1]
        candidates.append(_context_copy(base, retrieved_chunks=base.retrieved_chunks[:1]))
    if candidates[-1].course_goal:
        candidates.append(_context_copy(candidates[-1], course_goal=None))
    if candidates[-1].weak_point_tags:
        candidates.append(_context_copy(candidates[-1], weak_point_tags=()))

    for candidate in candidates:
        token_count = tokenizer.count(
            json.dumps(
                candidate.provider_payload(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        if token_count <= settings.tutor_context_max_tokens:
            return _context_copy(
                candidate,
                budget_summary={
                    **candidate.budget_summary,
                    "context_tokens": token_count,
                    "trimmed": candidate is not context,
                },
            )
    raise _error(422, "tutor_context_too_large")


def _context_copy(context: TutorContext, **changes: Any) -> TutorContext:
    values = {
        "contract_version": context.contract_version,
        "user_id": context.user_id,
        "course_id": context.course_id,
        "learner_segment": context.learner_segment,
        "current_level": context.current_level,
        "recommended_difficulty": context.recommended_difficulty,
        "weak_point_tags": context.weak_point_tags,
        "course_title": context.course_title,
        "course_goal": context.course_goal,
        "chapter_id": context.chapter_id,
        "slide_no": context.slide_no,
        "slide_id": context.slide_id,
        "recent_learning_signals": context.recent_learning_signals,
        "recent_messages": context.recent_messages,
        "retrieval_query": context.retrieval_query,
        "retrieved_chunks": context.retrieved_chunks,
        "budget_summary": context.budget_summary,
    }
    values.update(changes)
    return TutorContext(**values)


def assert_provider_context_safe(context: TutorContext | dict[str, Any]) -> None:
    """Reject forbidden field names before an adapter can serialize a Provider body."""

    payload = context.provider_payload() if isinstance(context, TutorContext) else context
    _scan_provider_value(payload)


def _scan_provider_value(value: Any) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if str(key).casefold() in _PROVIDER_FORBIDDEN_KEYS:
                raise _error(503, "tutor_evidence_invalid")
            _scan_provider_value(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            _scan_provider_value(nested)


def create_tutor_message(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    payload: CreateTutorMessage,
    authority: KnowledgeAuthority | None = None,
    settings: Settings | None = None,
    provider: TutorProvider | None = None,
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None = None,
) -> TutorMessageResponse | TutorRunningResponse:
    settings = settings or get_settings()
    # 本地运行时的 tokenizer 供给：仅当 TUTOR_* 三要素显式配置时物化，
    # 否则返回空注册表维持 Task7 fail-closed。显式传入的 registry 优先。
    tokenizer_registry = tokenizer_registry or default_tutor_tokenizer_registry(settings)
    if len(payload.question) > settings.tutor_question_max_chars:
        raise _error(422, "tutor_question_too_large")
    # A new request is also the recovery opportunity for abandoned Provider
    # leases.  The ledger transition fences late responses before any new work
    # can obtain an active slot.
    expire_stale_dispatches(db)
    course = _course_with_access(db, user_id=user_id, course_id=course_id)
    existing = (
        db.query(TutorRequest)
        .filter(
            TutorRequest.user_id == user_id,
            TutorRequest.course_id == course_id,
            TutorRequest.client_request_id == payload.client_request_id,
        )
        .one_or_none()
    )
    if existing is not None:
        if _request_lease_expired(existing):
            _expire_request(db, existing)
        if existing.status in {"reserved", "running"}:
            return TutorRunningResponse(
                request_id=existing.id,
                status=existing.status,
                retry_after_seconds=2,
            )
        return _replay_response(db, existing)
    _check_rate_limits(db, user_id=user_id, settings=settings)

    request = TutorRequest(
        user_id=user_id,
        course_id=course_id,
        client_request_id=payload.client_request_id,
        status="reserved",
        lease_expires_at=_now() + timedelta(seconds=settings.tutor_request_lease_seconds),
    )
    db.add(request)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raced = (
            db.query(TutorRequest)
            .filter(
                TutorRequest.user_id == user_id,
                TutorRequest.course_id == course_id,
                TutorRequest.client_request_id == payload.client_request_id,
            )
            .one()
        )
        if raced.status in {"reserved", "running"}:
            return TutorRunningResponse(
                request_id=raced.id, status=raced.status, retry_after_seconds=2
            )
        return _replay_response(db, raced)

    session = _resolve_or_create_session(db, request=request, payload=payload, course=course)
    _validate_anchors(db, course_id=course_id, payload=payload)
    request.session_id = session.id
    request.status = "running"
    user_message = TutorMessage(
        session_id=session.id,
        sequence_no=_next_sequence(db, session.id),
        role="user",
        status="pending",
        content=payload.question,
        request_id=request.id,
        source="unknown",
        execution_mode="deterministic",
        fallback_used=False,
    )
    db.add(user_message)
    db.flush()
    request.user_message_id = user_message.id
    context = build_tutor_context(
        db,
        user_id=user_id,
        course=course,
        session_id=session.id,
        payload=payload,
    )

    resolved_authority = authority
    if _is_unsupported_question(payload.question):
        source_profile = (
            db.query(LearnerProfile)
            .filter(LearnerProfile.user_id == user_id)
            .one_or_none()
        )
        source_truth = _source_truth(
            db,
            course=course,
            profile=source_profile,
        )
        answer, receipt = _unsupported_answer(
            request=request,
            course=course,
            payload=payload,
            learner_segment=context.learner_segment,
            source_truth=source_truth,
            source_identity=_source_seed_identity(
                db,
                course=course,
                profile=source_profile,
                course_source=source_truth[0],
                profile_source=source_truth[1],
            ),
        )
    else:
        if resolved_authority is None:
            resolved_authority = database_knowledge_authority(db)
        answer, receipt = _build_tutor_answer(
            db,
            user_id=user_id,
            course=course,
            request=request,
            session=session,
            payload=payload,
            authority=resolved_authority,
            context=context,
            settings=settings,
            provider=provider,
            tokenizer_registry=tokenizer_registry,
        )
    assistant = TutorMessage(
        session_id=session.id,
        sequence_no=_next_sequence(db, session.id),
        role="assistant",
        status=request.status,
        content=answer.answer,
        answer_payload=answer.model_dump(mode="json"),
        request_id=request.id,
        source=answer.source,
        execution_mode=answer.execution_mode,
        fallback_used=answer.fallback_used,
        error_code=answer.error_code,
        safe_usage=answer.safe_usage.model_dump(mode="json"),
    )
    db.add(assistant)
    db.flush()

    receipt = receipt.model_copy(update={"assistant_message_id": assistant.id})
    receipt_record = TutorGroundingReceiptRecord(
        request_id=request.id,
        assistant_message_id=assistant.id,
        contract_version=receipt.contract_version,
        receipt_payload=receipt.model_dump(mode="json"),
        receipt_sha256=receipt.receipt_sha256,
    )
    db.add(receipt_record)
    db.flush()
    final_answer = answer.model_copy(update={"grounding_receipt_id": receipt_record.id})
    assistant.answer_payload = final_answer.model_dump(mode="json")
    if (
        isinstance(resolved_authority, DatabaseKnowledgeAuthority)
        and final_answer.knowledge_status != "unsupported"
    ):
        if final_answer.execution_mode == "live" and receipt.physical_dispatch_count:
            lineage_execution_mode = "real_provider"
            lineage_provider_role = "generation"
        elif final_answer.execution_mode == "test_double":
            lineage_execution_mode = "mock"
            lineage_provider_role = "generation"
        elif final_answer.execution_mode == "seed_fixture":
            lineage_execution_mode = "seed"
            lineage_provider_role = "none"
        elif final_answer.fallback_used:
            lineage_execution_mode = "fallback"
            lineage_provider_role = "none"
        else:
            lineage_execution_mode = "offline_rule"
            lineage_provider_role = "none"
        lineage_refs = receipt.used_chunk_refs or (
            {
                "contract_version": "knowledge.unresolved-ref.v1",
                "knowledge_base_id": resolved_authority.knowledge_base_id,
                "knowledge_base_version": "unresolved",
                "course_id": course.id,
                "tutor_request_id": request.id,
                "tutor_receipt_sha256": receipt.receipt_sha256,
                "reason_code": (
                    final_answer.error_code or "knowledge_insufficient"
                ),
            },
        )
        resolved_authority.record_lineage(
            artifact_type="tutor_grounding_receipt",
            artifact_id=receipt_record.id,
            artifact_version=receipt.receipt_sha256,
            canonical_refs=lineage_refs,
            execution_mode=lineage_execution_mode,
            provider_role=lineage_provider_role,
            formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
        )
    request.assistant_message_id = assistant.id
    request.http_status = 200
    request.completed_at = _now()
    request.lease_expires_at = None
    user_message.status = request.status
    session.last_message_at = _now()
    record_tutor_interaction(
        db,
        user_id=user_id,
        course_id=course_id,
        session_id=session.id,
        request_id=request.id,
        user_message_id=user_message.id,
        assistant_message_id=assistant.id,
        terminal_status=request.status,
        knowledge_status=final_answer.knowledge_status,
        chapter_id=final_answer.chapter_id,
        slide_no=final_answer.slide_no,
        grounding_receipt_id=receipt_record.id,
        grounding_receipt_sha256=receipt_record.receipt_sha256,
        recommendation_ids=(
            action.recommendation_id
            for action in final_answer.suggested_actions
            if action.recommendation_id is not None
        ),
        source=final_answer.source,
        execution_mode=final_answer.execution_mode,
        fallback_used=final_answer.fallback_used,
    )
    db.commit()
    db.refresh(request)
    db.refresh(session)
    db.refresh(user_message)
    db.refresh(assistant)
    return TutorMessageResponse(
        request=_request_public(request, replayed=False),
        session=_session_public(db, session),
        user_message=_message_public(user_message),
        assistant_message=_message_public(assistant),
        answer=_answer_public(final_answer),
    )


def list_tutor_sessions(
    db: Session, *, user_id: int, course_id: int, page: int, page_size: int
) -> TutorSessionPage:
    _course_with_access(db, user_id=user_id, course_id=course_id)
    query = db.query(TutorSession).filter(
        TutorSession.user_id == user_id,
        TutorSession.course_id == course_id,
        TutorSession.status != "deleted",
    )
    total = query.count()
    items = (
        query.order_by(TutorSession.last_message_at.desc(), TutorSession.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return TutorSessionPage(
        items=tuple(_session_public(db, item) for item in items),
        page=page,
        page_size=page_size,
        total=total,
    )


def get_tutor_request(db: Session, *, user_id: int, request_id: int) -> TutorRequestPublic:
    request = (
        db.query(TutorRequest)
        .filter(TutorRequest.id == request_id, TutorRequest.user_id == user_id)
        .one_or_none()
    )
    if request is None:
        raise _error(404, "tutor_session_not_found")
    if _request_lease_expired(request):
        _expire_request(db, request)
    return _request_public(request, replayed=False)


def get_tutor_session(
    db: Session, *, user_id: int, session_id: int, page: int, page_size: int
) -> TutorSessionDetail:
    session = _owned_session(db, user_id=user_id, session_id=session_id)
    query = db.query(TutorMessage).filter(TutorMessage.session_id == session.id)
    total = query.count()
    messages = (
        query.order_by(TutorMessage.sequence_no.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return TutorSessionDetail(
        session=_session_public(db, session),
        messages=TutorMessagePage(
            items=tuple(_message_public(message) for message in messages),
            page=page,
            page_size=page_size,
            total=total,
        ),
    )


def delete_tutor_session(db: Session, *, user_id: int, session_id: int) -> TutorSessionTombstone:
    session = _owned_session(db, user_id=user_id, session_id=session_id, include_deleted=True)
    if session.status == "deleted":
        return TutorSessionTombstone(
            session_id=session.id, status="deleted", content_purged=True, deleted_at=session.deleted_at or _now()
        )
    session.status = "deleted"
    session.deleted_at = _now()
    session.title = "已删除会话"
    messages = db.query(TutorMessage).filter(TutorMessage.session_id == session.id).all()
    message_ids = tuple(message.id for message in messages)
    for message in messages:
        message.content = None
        message.answer_payload = None
        message.safe_usage = None
    if message_ids:
        requests = (
            db.query(TutorRequest)
            .filter(
                (TutorRequest.user_message_id.in_(message_ids))
                | (TutorRequest.assistant_message_id.in_(message_ids))
                | (TutorRequest.retry_of_message_id.in_(message_ids))
            )
            .all()
        )
        for request in requests:
            if request.user_message_id in message_ids:
                request.user_message_id = None
            if request.assistant_message_id in message_ids:
                request.assistant_message_id = None
            if request.retry_of_message_id in message_ids:
                request.retry_of_message_id = None
        receipts = (
            db.query(TutorGroundingReceiptRecord)
            .filter(TutorGroundingReceiptRecord.assistant_message_id.in_(message_ids))
            .all()
        )
        for receipt in receipts:
            receipt.assistant_message_id = None
        learning_events = (
            db.query(LearningEvent)
            .filter(LearningEvent.tutor_message_id.in_(message_ids))
            .all()
        )
        for event in learning_events:
            event.tutor_message_id = None
    db.commit()
    return TutorSessionTombstone(
        session_id=session.id, status="deleted", content_purged=True, deleted_at=session.deleted_at
    )


def _build_tutor_answer(
    db: Session,
    *,
    user_id: int,
    course: Course,
    request: TutorRequest,
    session: TutorSession,
    payload: CreateTutorMessage,
    authority: KnowledgeAuthority,
    context: TutorContext,
    settings: Settings,
    provider: TutorProvider | None,
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None,
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    if settings.tutor_provider == "none":
        return _build_deterministic_answer(
            db,
            user_id=user_id,
            course=course,
            request=request,
            session=session,
            payload=payload,
            authority=authority,
            context=context,
            settings=settings,
        )
    return _build_provider_answer(
        db,
        user_id=user_id,
        course=course,
        request=request,
        session=session,
        payload=payload,
        authority=authority,
        context=context,
        settings=settings,
        provider=provider or ConfiguredTutorProvider(),
        tokenizer_registry=tokenizer_registry,
    )


def _build_provider_answer(
    db: Session,
    *,
    user_id: int,
    course: Course,
    request: TutorRequest,
    session: TutorSession,
    payload: CreateTutorMessage,
    authority: KnowledgeAuthority,
    context: TutorContext,
    settings: Settings,
    provider: TutorProvider,
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None,
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    profile = db.query(LearnerProfile).filter(LearnerProfile.user_id == user_id).one_or_none()
    learner_segment = context.learner_segment
    course_source, profile_source = _source_truth(db, course=course, profile=profile)
    source_identity = _source_seed_identity(
        db,
        course=course,
        profile=profile,
        course_source=course_source,
        profile_source=profile_source,
    )
    # 课程内 slides 证据短路：与确定性路径一致，mock/Early Publish 课可对话。
    # 配置了 Provider 时喂给真实 LLM 生成自然语言回答（而非裸摘录），
    # Provider 不可用/超时/输出不合规时回退到确定性 slides 摘录回答。
    query = _retrieval_query(payload=payload, context=context)
    slide_matches = _slide_evidence_hits(db, course=course, question=query)
    if slide_matches:
        return _build_provider_slide_answer(
            db,
            request=request,
            session=session,
            course=course,
            payload=payload,
            context=context,
            settings=settings,
            provider=provider,
            tokenizer_registry=tokenizer_registry,
            learner_segment=learner_segment,
            course_source=course_source,
            profile_source=profile_source,
            source_identity=source_identity,
            matches=slide_matches,
            query=query,
        )
    if not is_rag_topic(course.title, course.topic, course.domain) or not _course_has_grounded_evidence(db, course=course):
        return _insufficient_answer(
            request,
            course,
            payload,
            learner_segment,
            course_source,
            profile_source,
            "course_evidence_unavailable",
            source_identity=source_identity,
        )

    search = search_knowledge(
        authority,
        query=query,
        required_points=_retrieval_required_points(
            payload=payload,
            context=context,
        ),
        top_k=4,
        purpose="tutor",
        subject_type="tutor_request",
        subject_id=request.id,
        settings=settings,
    )
    if search.knowledge_insufficient and not search.retrieved_chunks:
        return _insufficient_answer(
            request,
            course,
            payload,
            learner_segment,
            course_source,
            profile_source,
            _knowledge_insufficiency_reason(search),
            source_identity=source_identity,
            retrieval_search=search,
        )
    if search.manifest_status != "verified" or any(
        chunk.verification_status != "verified" for chunk in search.retrieved_chunks
    ):
        raise _error(503, "tutor_evidence_invalid", request_id=request.id)
    verified_chunks = _verified_canonical_chunks(
        authority,
        tuple(search.retrieved_chunks),
    )
    refs = tuple(_canonical_ref(chunk) for chunk in verified_chunks)
    if search.knowledge_insufficient or not refs:
        return _insufficient_answer(
            request,
            course,
            payload,
            learner_segment,
            course_source,
            profile_source,
            "knowledge_insufficient",
            source_identity=source_identity,
            retrieval_search=search,
        )
    try:
        tokenizer = require_tutor_tokenizer(
            settings,
            registry=tokenizer_registry,
        )
        context = _context_with_retrieval(
            context,
            query=query,
            chunks=verified_chunks,
            settings=settings,
            tokenizer=tokenizer,
        )
    except AppException as exc:
        if not _is_provider_preflight_error(exc):
            raise
        return _build_deterministic_answer(
            db,
            user_id=user_id,
            course=course,
            request=request,
            session=session,
            payload=payload,
            authority=authority,
            context=context,
            settings=settings,
            search_result=search,
        )
    provider_chunk_ids = {
        str(chunk["chunk_id"])
        for chunk in context.retrieved_chunks
    }
    provider_chunks = tuple(
        chunk
        for chunk in verified_chunks
        if str(chunk.chunk_id) in provider_chunk_ids
    )
    provider_refs = tuple(_canonical_ref(chunk) for chunk in provider_chunks)
    citations = tuple(_citation(chunk) for chunk in provider_chunks[:8])
    citation_by_id = {citation.citation_id: citation for citation in citations}
    request_sha256 = _hash(
        {
            "request_id": request.id,
            "course_id": course.id,
            "context": context.provider_payload(),
            "citation_ids": tuple(citation_by_id),
        }
    )
    try:
        attempts = [
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(context.provider_payload()),
                dispatch_kind="initial",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=lambda: provider.generate(
                    provider_payload=context.provider_payload(),
                    allowed_citation_ids=tuple(citation_by_id),
                    settings=settings,
                ),
                tokenizer_registry=tokenizer_registry,
            )
        ]
    except AppException as exc:
        # Missing Provider/tokenizer/pricing configuration is fail-closed for
        # network I/O, not an excuse to hide verified course evidence.
        if not _is_provider_preflight_error(exc):
            raise
        return _build_deterministic_answer(
            db,
            user_id=user_id,
            course=course,
            request=request,
            session=session,
            payload=payload,
            authority=authority,
            context=context,
            settings=settings,
            search_result=search,
        )

    # One transport retry is permitted only for an adapter-classified transient
    # transport failure. Each pass receives a fresh ledger reservation.
    if attempts[-1].result.output is None and attempts[-1].result.retryable_transport:
        attempts.append(
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(context.provider_payload()),
                dispatch_kind="transport_retry",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=lambda: provider.generate(
                    provider_payload=context.provider_payload(),
                    allowed_citation_ids=tuple(citation_by_id),
                    settings=settings,
                ),
                tokenizer_registry=tokenizer_registry,
            )
        )

    # A schema-invalid result may receive exactly one distinct model-repair
    # attempt. The adapter never persists a raw invalid Provider response.
    repair = getattr(provider, "repair", None)
    if attempts[-1].result.output is None and attempts[-1].result.error_code == "tutor_schema_invalid" and callable(repair):
        attempts.append(
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(context.provider_payload()),
                dispatch_kind="model_repair",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=lambda: repair(
                    provider_payload=context.provider_payload(),
                    allowed_citation_ids=tuple(citation_by_id),
                    settings=settings,
                ),
                tokenizer_registry=tokenizer_registry,
            )
        )

    final_attempt = attempts[-1]
    result = final_attempt.result
    if result.output is None:
        error_code = result.error_code or "tutor_generation_failed"
        status_code = 504 if error_code == "tutor_timeout" else 502
        try:
            answer, receipt = _build_deterministic_answer(
                db,
                user_id=user_id,
                course=course,
                request=request,
                session=session,
                payload=payload,
                authority=authority,
                context=context,
                settings=settings,
                search_result=search,
            )
        except AppException:
            _mark_terminal_error(
                db,
                request_id=request.id,
                status="error" if status_code == 502 else "timeout",
                http_status=status_code,
                error_code=error_code,
            )
            raise _error(status_code, error_code, request_id=request.id, retryable=True)
        answer = _answer_with_attempt_usage(answer, attempts=tuple(attempts))
        return answer, _receipt_with_attempt_chain(
            receipt,
            dispatch_request_sha256s=tuple(item.request_sha256 for item in attempts),
            accepted_output_sha256=_hash(answer.model_dump(mode="json")),
        )

    cited_ids = tuple(
        dict.fromkeys(
            citation_id
            for block in result.output.answer_blocks
            for citation_id in block.citation_ids
        )
    )
    citation_id_by_chunk_id = {
        citation.chunk_id: citation.citation_id for citation in citations
    }
    used_provider_refs = tuple(
        ref
        for ref in provider_refs
        if citation_id_by_chunk_id.get(ref.chunk_id) in cited_ids
    )
    dispatch_id = final_attempt.dispatch_id
    attempt_no = final_attempt.attempt_no
    answer_blocks = result.output.answer_blocks
    answer_text = "\n\n".join(block.text for block in answer_blocks)
    missing_points = tuple(search.missing_required_points)
    knowledge_status = "partially_grounded" if missing_points else "grounded"
    answer = TutorAnswer(
        answer=answer_text,
        answer_blocks=answer_blocks,
        answer_type=result.output.answer_type,
        learner_segment=learner_segment,
        course_id=course.id,
        chapter_id=payload.chapter_id,
        slide_no=payload.slide_no,
        knowledge_status=knowledge_status,
        citations=tuple(citation_by_id[citation_id] for citation_id in cited_ids),
        missing_points=missing_points,
        suggested_actions=(
            TutorSuggestedAction(
                action_type="clarify_question",
                label="继续追问",
                reason="可结合当前学习步骤继续澄清。",
                course_id=course.id,
            ),
        ),
        source="real_llm",
        course_source=course_source,
        **source_identity,
        profile_source=profile_source,
        fallback_used=False,
        **_retrieval_truth_fields(search),
        execution_mode="live",
        safe_usage=TutorSafeUsage(
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            request_count=1,
            finish_reason=result.finish_reason,
            latency_ms=result.latency_ms,
            usage_complete=result.usage_complete,
        ),
    )
    request.status = "success"
    receipt = _receipt(
        request.id,
        search,
        refs,
        provider_refs,
        used_provider_refs,
        _hash(answer.model_dump(mode="json")),
        context=context,
        execution_mode="live",
        physical_dispatch_count=len(attempts),
        dispatch_attempt_sha256s=tuple(item.request_sha256 for item in attempts),
        contributing_dispatch_id=dispatch_id,
        contributing_attempt_no=attempt_no,
    )
    return answer, receipt


def _build_provider_slide_answer(
    db: Session,
    *,
    request: TutorRequest,
    session: TutorSession,
    course: Course,
    payload: CreateTutorMessage,
    context: TutorContext,
    settings: Settings,
    provider: TutorProvider,
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None,
    learner_segment: str,
    course_source: str,
    profile_source: str,
    source_identity: Mapping[str, str | None],
    matches: list[tuple[Any, CourseSlide, str]],
    query: str,
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    """Provider 路径的课程 slides 证据回答。

    与全局 KB 路径共用同一套 dispatch/ledger/attempt 机制，但证据来自本课
    slides（服务内构造为已验证 chunk，不经 authority.resolve_selector——slides
    不在全局 KB 清单里）。Provider 超时/出错/输出不合规时回退到确定性摘录
    回答，ledger 仍如实记录已发生的 attempt 链。
    """

    def _deterministic_fallback(
        attempts: tuple[_ProviderAttempt, ...] = (),
    ) -> tuple[TutorAnswer, TutorGroundingReceipt]:
        answer, receipt = _build_slide_evidence_answer(
            course=course,
            request=request,
            payload=payload,
            learner_segment=learner_segment,
            course_source=course_source,
            profile_source=profile_source,
            source_identity=source_identity,
            matches=matches,
            query=query,
        )
        if attempts:
            answer = _answer_with_attempt_usage(answer, attempts=attempts)
            receipt = _receipt_with_attempt_chain(
                receipt,
                dispatch_request_sha256s=tuple(item.request_sha256 for item in attempts),
                accepted_output_sha256=_hash(answer.model_dump(mode="json")),
            )
        return answer, receipt

    # Provider 上下文用更宽的摘录（_context_with_retrieval 截断在 600 字符），
    # 给 LLM 足够的证据组织自然语言回答；确定性回退仍用 matches 里的 220 字符
    # 摘录，展示保持紧凑。
    provider_chunks = tuple(
        _slide_evidence_chunk(
            course=course,
            slide=slide,
            excerpt=_slide_excerpt(
                slide,
                _question_terms(query),
                width=_PROVIDER_SLIDE_EXCERPT_WIDTH,
            ),
        )
        for _chunk, slide, _excerpt in matches
    )
    try:
        tokenizer = require_tutor_tokenizer(settings, registry=tokenizer_registry)
        grounded_context = _context_with_retrieval(
            context,
            query=query,
            chunks=provider_chunks,
            settings=settings,
            tokenizer=tokenizer,
        )
    except AppException as exc:
        if not _is_provider_preflight_error(exc):
            raise
        return _deterministic_fallback()

    citations = tuple(_citation(chunk) for chunk in provider_chunks[:8])
    citation_by_id = {citation.citation_id: citation for citation in citations}
    provider_refs = tuple(_canonical_ref(chunk) for chunk in provider_chunks)
    request_sha256 = _hash(
        {
            "request_id": request.id,
            "course_id": course.id,
            "context": grounded_context.provider_payload(),
            "citation_ids": tuple(citation_by_id),
        }
    )

    def _invoke() -> TutorProviderResult:
        return provider.generate(
            provider_payload=grounded_context.provider_payload(),
            allowed_citation_ids=tuple(citation_by_id),
            settings=settings,
        )

    try:
        attempts = [
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(grounded_context.provider_payload()),
                dispatch_kind="initial",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=_invoke,
                tokenizer_registry=tokenizer_registry,
            )
        ]
    except AppException as exc:
        # 配置缺失是网络 I/O 前的 fail-closed，不是隐藏已核验课程证据的理由。
        if not _is_provider_preflight_error(exc):
            raise
        return _deterministic_fallback()

    # 传输类瞬态失败允许一次重试；schema 无效允许一次模型修复。每次都有独立
    # 的 ledger 预约——与全局 KB 路径的 attempt 语义一致。
    if attempts[-1].result.output is None and attempts[-1].result.retryable_transport:
        attempts.append(
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(grounded_context.provider_payload()),
                dispatch_kind="transport_retry",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=_invoke,
                tokenizer_registry=tokenizer_registry,
            )
        )
    repair = getattr(provider, "repair", None)
    if (
        attempts[-1].result.output is None
        and attempts[-1].result.error_code == "tutor_schema_invalid"
        and callable(repair)
    ):
        attempts.append(
            _run_provider_attempt(
                db,
                request=request,
                session=session,
                settings=settings,
                request_payload_sha256=request_sha256,
                grounding_context_sha256=_hash(grounded_context.provider_payload()),
                dispatch_kind="model_repair",
                allowed_citation_ids=tuple(citation_by_id),
                invoke=lambda: repair(
                    provider_payload=grounded_context.provider_payload(),
                    allowed_citation_ids=tuple(citation_by_id),
                    settings=settings,
                ),
                tokenizer_registry=tokenizer_registry,
            )
        )

    final_attempt = attempts[-1]
    result = final_attempt.result
    if result.output is None:
        return _deterministic_fallback(attempts=tuple(attempts))

    cited_ids = tuple(
        dict.fromkeys(
            citation_id
            for block in result.output.answer_blocks
            for citation_id in block.citation_ids
        )
    )
    citation_id_by_chunk_id = {
        citation.chunk_id: citation.citation_id for citation in citations
    }
    used_provider_refs = tuple(
        ref
        for ref in provider_refs
        if citation_id_by_chunk_id.get(ref.chunk_id) in cited_ids
    )
    answer_text = "\n\n".join(block.text for block in result.output.answer_blocks)
    slide_search = _slide_evidence_search(course=course, query=query)

    def _provider_safe_usage() -> TutorSafeUsage:
        return TutorSafeUsage(
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            request_count=1,
            finish_reason=result.finish_reason,
            latency_ms=result.latency_ms,
            usage_complete=result.usage_complete,
        )

    answer: TutorAnswer | None = None
    if any(
        block.block_type == "factual" and block.citation_ids
        for block in result.output.answer_blocks
    ):
        try:
            answer = TutorAnswer(
                answer=answer_text,
                answer_blocks=result.output.answer_blocks,
                answer_type=result.output.answer_type,
                learner_segment=learner_segment,
                course_id=course.id,
                chapter_id=payload.chapter_id,
                slide_no=payload.slide_no,
                knowledge_status="grounded",
                citations=tuple(citation_by_id[citation_id] for citation_id in cited_ids),
                missing_points=(),
                suggested_actions=(
                    TutorSuggestedAction(
                        action_type="clarify_question",
                        label="继续追问",
                        reason="可结合当前学习步骤继续澄清。",
                        course_id=course.id,
                    ),
                ),
                source="real_llm",
                course_source=course_source,
                **dict(source_identity),
                profile_source=profile_source,
                fallback_used=False,
                **_retrieval_truth_fields(slide_search),
                execution_mode="live",
                safe_usage=_provider_safe_usage(),
            )
        except ValidationError:
            # 有引用但拼不成合法 grounded（如违规附 missing_points、总长超限）
            # ——降级为证据不足呈现，仍优先展示模型自己的话。
            answer = None
    if answer is None:
        # Provider 判定证据不足（无 cited factual 块）：如实呈现模型的
        # insufficiency 回答与缺失点，而不是静默回退到确定性摘录拼接。
        non_factual_blocks = tuple(
            block
            for block in result.output.answer_blocks
            if block.block_type != "factual"
        )
        blocks = non_factual_blocks or (
            TutorAnswerBlock(
                block_id="provider-insufficiency",
                block_type="instruction",
                text=answer_text or "当前课件摘录不足以回答该问题。",
                citation_ids=(),
            ),
        )
        missing_points = tuple(result.output.missing_points[:8])
        try:
            answer = TutorAnswer(
                answer="\n\n".join(block.text for block in blocks),
                answer_blocks=blocks,
                answer_type="insufficiency_notice",
                learner_segment=learner_segment,
                course_id=course.id,
                chapter_id=payload.chapter_id,
                slide_no=payload.slide_no,
                knowledge_status="knowledge_insufficient",
                citations=(),
                missing_points=missing_points,
                suggested_actions=(
                    TutorSuggestedAction(
                        action_type="clarify_question",
                        label="换个问法",
                        reason="当前课件摘录未覆盖该问题，可换个角度提问。",
                        course_id=course.id,
                    ),
                ),
                source="real_llm",
                course_source=course_source,
                **dict(source_identity),
                profile_source=profile_source,
                fallback_used=False,
                **_retrieval_truth_fields(slide_search),
                execution_mode="live",
                error_code=None if missing_points else "tutor_knowledge_insufficient",
                safe_usage=_provider_safe_usage(),
            )
        except ValidationError:
            # 连 insufficiency 形态都不满足（如 blocks 非法且无正文）——
            # 回退确定性回答，不让用户吃 500。
            return _deterministic_fallback(attempts=tuple(attempts))
        # chunks 已整体作为上下文喂给模型：consumed 语义按 retrieved 全量记。
        used_provider_refs = tuple(provider_refs)

    request.status = "success"
    receipt = _receipt(
        request.id,
        slide_search,
        provider_refs,
        provider_refs,
        used_provider_refs,
        _hash(answer.model_dump(mode="json")),
        context=grounded_context,
        execution_mode="live",
        physical_dispatch_count=len(attempts),
        dispatch_attempt_sha256s=tuple(item.request_sha256 for item in attempts),
        contributing_dispatch_id=final_attempt.dispatch_id,
        contributing_attempt_no=final_attempt.attempt_no,
    )
    return answer, receipt


def _run_provider_attempt(
    db: Session,
    *,
    request: TutorRequest,
    session: TutorSession,
    settings: Settings,
    request_payload_sha256: str,
    grounding_context_sha256: str,
    dispatch_kind: str,
    allowed_citation_ids: tuple[str, ...],
    invoke: Callable[[], TutorProviderResult],
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None,
) -> _ProviderAttempt:
    """Persist one independently leased Provider attempt around the call."""

    attempt_request_sha256 = _hash(
        {
            "request_payload_sha256": request_payload_sha256,
            "dispatch_kind": dispatch_kind,
        }
    )
    dispatch = reserve_provider_dispatch(
        db,
        request=request,
        session=session,
        settings=settings,
        request_sha256=attempt_request_sha256,
        grounding_context_sha256=grounding_context_sha256,
        dispatch_kind=dispatch_kind,
        tokenizer_registry=tokenizer_registry,
    )
    lease_token = mark_dispatch_dispatched(dispatch)
    dispatch_id = dispatch.id
    attempt_no = dispatch.attempt_no
    # Stage 6 requires the retrieval trace, request/messages, Provider ledger,
    # grounding receipt, and lineage to remain one atomic graph.  Flushing
    # allocates the dispatch identity and enforces its active-slot constraint
    # without committing the caller-owned transaction before Provider I/O.
    db.flush()
    try:
        result = invoke()
    except Exception:
        result = TutorProviderResult(
            usage_complete=False,
            finish_reason="provider_error",
            error_code="tutor_generation_failed",
            retryable_transport=True,
        )

    if result.output is not None and not _provider_output_has_allowed_citations(
        result=result,
        allowed_citation_ids=allowed_citation_ids,
    ):
        result = result.model_copy(
            update={
                "output": None,
                "error_code": "tutor_schema_invalid",
                "retryable_transport": False,
            }
        )
    response_sha256 = (
        _hash(result.output.model_dump(mode="json")) if result.output else None
    )
    finalized = finalize_dispatch(
        db,
        dispatch_id=dispatch_id,
        lease_token=lease_token,
        settings=settings,
        actual_input_tokens=result.input_tokens,
        actual_output_tokens=result.output_tokens,
        finish_reason=result.finish_reason
        or ("stop" if result.output else "provider_error"),
        response_sha256=response_sha256,
        latency_ms=result.latency_ms,
        reservation_status="completed" if result.output is not None else "failed",
        error_code=result.error_code,
    )
    if not finalized:
        _expire_request_if_running(db, request_id=request.id)
        raise _error(504, "tutor_timeout", request_id=request.id, retryable=True)
    return _ProviderAttempt(
        dispatch_id=dispatch_id,
        attempt_no=attempt_no,
        request_sha256=attempt_request_sha256,
        result=result,
    )


def _provider_output_has_allowed_citations(
    *,
    result: TutorProviderResult,
    allowed_citation_ids: tuple[str, ...],
) -> bool:
    if result.output is None:
        return False
    cited_ids = {
        citation_id
        for block in result.output.answer_blocks
        for citation_id in block.citation_ids
    }
    if not cited_ids:
        # 零引用是 Provider 诚实的"证据不足"判定（输出 instruction/notice 块），
        # 放行给上层按 knowledge_insufficient 呈现；幻觉引用仍然拒绝。
        return True
    return cited_ids.issubset(set(allowed_citation_ids))


def _answer_with_attempt_usage(
    answer: TutorAnswer,
    *,
    attempts: tuple[_ProviderAttempt, ...],
) -> TutorAnswer:
    """Keep fallback telemetry truthful when a Provider call already occurred."""

    results = tuple(attempt.result for attempt in attempts)
    usage_complete = all(
        result.usage_complete
        and result.input_tokens is not None
        and result.output_tokens is not None
        for result in results
    )
    input_tokens = (
        sum(int(result.input_tokens or 0) for result in results)
        if usage_complete
        else None
    )
    output_tokens = (
        sum(int(result.output_tokens or 0) for result in results)
        if usage_complete
        else None
    )
    latency_ms = (
        sum(int(result.latency_ms or 0) for result in results)
        if all(result.latency_ms is not None for result in results)
        else None
    )
    return answer.model_copy(
        update={
            "safe_usage": TutorSafeUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                request_count=len(results),
                finish_reason=results[-1].finish_reason,
                latency_ms=latency_ms,
                usage_complete=usage_complete,
            )
        }
    )


def _build_deterministic_answer(
    db: Session, *, user_id: int, course: Course, request: TutorRequest,
    session: TutorSession, payload: CreateTutorMessage, authority: KnowledgeAuthority,
    context: TutorContext, settings: Settings,
    search_result: KnowledgeSearchResult | None = None,
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    profile = db.query(LearnerProfile).filter(LearnerProfile.user_id == user_id).one_or_none()
    learner_segment = context.learner_segment
    course_source, profile_source = _source_truth(db, course=course, profile=profile)
    source_identity = _source_seed_identity(
        db,
        course=course,
        profile=profile,
        course_source=course_source,
        profile_source=profile_source,
    )
    # 课程内 slides 证据短路：mock/Early Publish 课无 Phase4 包，但 slides 可引用
    # ——命中即直接给 grounded 回答，未命中再走原 fail-closed 门。
    query = _retrieval_query(payload=payload, context=context)
    slide_matches = _slide_evidence_hits(db, course=course, question=query)
    if slide_matches:
        return _build_slide_evidence_answer(
            course=course,
            request=request,
            payload=payload,
            learner_segment=learner_segment,
            course_source=course_source,
            profile_source=profile_source,
            source_identity=source_identity,
            matches=slide_matches,
            query=query,
        )
    if not is_rag_topic(course.title, course.topic, course.domain) or not _course_has_grounded_evidence(db, course=course):
        return _insufficient_answer(request, course, payload, learner_segment, course_source, profile_source, "course_evidence_unavailable", source_identity=source_identity)
    required_points = _retrieval_required_points(
        payload=payload,
        context=context,
    )
    search = search_result or search_knowledge(
        authority,
        query=query,
        required_points=required_points,
        top_k=4,
        purpose="tutor",
        subject_type="tutor_request",
        subject_id=request.id,
        settings=settings,
    )
    if search.knowledge_insufficient and not search.retrieved_chunks:
        return _insufficient_answer(
            request,
            course,
            payload,
            learner_segment,
            course_source,
            profile_source,
            _knowledge_insufficiency_reason(search),
            source_identity=source_identity,
            retrieval_search=search,
        )
    if search.manifest_status != "verified" or any(chunk.verification_status != "verified" for chunk in search.retrieved_chunks):
        raise _error(503, "tutor_evidence_invalid", request_id=request.id)
    verified_chunks = _verified_canonical_chunks(
        authority,
        tuple(search.retrieved_chunks),
    )
    refs = tuple(_canonical_ref(chunk) for chunk in verified_chunks)
    if search.knowledge_insufficient or not refs:
        return _insufficient_answer(request, course, payload, learner_segment, course_source, profile_source, "knowledge_insufficient", source_identity=source_identity, retrieval_search=search)
    context = _context_with_retrieval(
        context,
        query=query,
        chunks=verified_chunks,
        settings=settings,
    )
    citations = tuple(_citation(chunk) for chunk in verified_chunks[:8])
    text = "根据当前课程知识库：" + verified_chunks[0].excerpt.strip()
    block = TutorAnswerBlock(block_id="answer-1", block_type="factual", text=text, citation_ids=(citations[0].citation_id,))
    usage = TutorSafeUsage(request_count=0, finish_reason="deterministic_fallback", usage_complete=True)
    answer = TutorAnswer(
        answer=text, answer_blocks=(block,), answer_type="concept_explanation", learner_segment=learner_segment,
        course_id=course.id, chapter_id=payload.chapter_id, slide_no=payload.slide_no,
        knowledge_status="grounded", citations=citations, missing_points=(),
        suggested_actions=(TutorSuggestedAction(action_type="clarify_question", label="继续追问", reason="可结合当前学习步骤继续澄清。", course_id=course.id),),
        source="rule_fallback", course_source=course_source, profile_source=profile_source,
        **source_identity,
        fallback_used=True,
        **_retrieval_truth_fields(search),
        execution_mode="deterministic",
        safe_usage=usage,
    )
    request.status = "fallback"
    return answer, _receipt(
        request.id,
        search,
        refs,
        refs,
        refs,
        _hash(answer.model_dump(mode="json")),
        context=context,
    )


def _is_unsupported_question(question: str) -> bool:
    normalized = " ".join(question.casefold().split())
    return any(marker in normalized for marker in _UNSUPPORTED_QUESTION_MARKERS)


def _unsupported_answer(
    *,
    request: TutorRequest,
    course: Course,
    payload: CreateTutorMessage,
    learner_segment: str,
    source_truth: tuple[str, str],
    source_identity: Mapping[str, str | None],
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    text = "这个请求不属于课程答疑可支持的范围。我可以帮助解释当前课程的概念、步骤和已核验资料。"
    answer = TutorAnswer(
        answer=text,
        answer_blocks=(
            TutorAnswerBlock(block_id="safety-1", block_type="meta", text=text),
        ),
        answer_type="safety_refusal",
        learner_segment=learner_segment,
        course_id=course.id,
        chapter_id=payload.chapter_id,
        slide_no=payload.slide_no,
        knowledge_status="unsupported",
        citations=(),
        missing_points=("tutor_question_unsupported",),
        suggested_actions=(
            TutorSuggestedAction(
                action_type="clarify_question",
                label="提出课程问题",
                reason="请围绕当前课程中的知识点、步骤或资料继续提问。",
                course_id=course.id,
            ),
        ),
        source="rule_fallback",
        course_source=source_truth[0],
        **source_identity,
        profile_source=source_truth[1],
        fallback_used=True,
        execution_mode="deterministic",
        error_code="tutor_question_unsupported",
        safe_usage=TutorSafeUsage(
            request_count=0,
            finish_reason="unsupported",
            usage_complete=True,
        ),
    )
    request.status = "unsupported"

    class EmptySearch:
        knowledge_base_id = "unavailable"
        knowledge_base_version = "unavailable"
        manifest_status = "unverified"
        manifest_reasons = ("tutor_question_unsupported",)
        query = ""
        missing_required_points = ()
        supported_required_points = ()

    return answer, _receipt(
        request.id,
        EmptySearch(),
        (),
        (),
        (),
        _hash(answer.model_dump(mode="json")),
        context=None,
    )


def _insufficient_answer(request: TutorRequest, course: Course, payload: CreateTutorMessage, learner_segment: str, course_source: str, profile_source: str, reason: str, *, source_identity: Mapping[str, str | None] | None = None, retrieval_search: Any | None = None) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    text = "当前课程知识库没有足够的已核验资料来回答这个问题。请补充课程资料或换一种与当前课程相关的问法。"
    answer = TutorAnswer(answer=text, answer_blocks=(TutorAnswerBlock(block_id="notice-1", block_type="meta", text=text),), answer_type="insufficiency_notice", learner_segment=learner_segment, course_id=course.id, chapter_id=payload.chapter_id, slide_no=payload.slide_no, knowledge_status="knowledge_insufficient", citations=(), missing_points=(reason,), suggested_actions=(TutorSuggestedAction(action_type="clarify_question", label="补充问题", reason="请说明你正在学习的课程章节或具体概念。", course_id=course.id),), source="rule_fallback", course_source=course_source, profile_source=profile_source, **dict(source_identity or {}), fallback_used=True, **_retrieval_truth_fields(retrieval_search), execution_mode="deterministic", error_code=reason, safe_usage=TutorSafeUsage(request_count=0, finish_reason="knowledge_insufficient", usage_complete=True))
    request.status = "knowledge_insufficient"
    class EmptySearch:
        knowledge_base_id = "unavailable"; knowledge_base_version = "unavailable"; manifest_status = "unverified"; manifest_reasons = (reason,); query = ""; missing_required_points = (); supported_required_points = ()
    receipt_search = retrieval_search or EmptySearch()
    return answer, _receipt(
        request.id,
        receipt_search,
        (),
        (),
        (),
        _hash(answer.model_dump(mode="json")),
        context=None,
    )


def _knowledge_insufficiency_reason(search: Any) -> str:
    reasons = getattr(search, "insufficiency_reasons", ()) or ()
    for reason in reasons:
        normalized = str(reason or "").strip()
        if normalized and normalized != "knowledge_insufficient":
            return normalized[:128]
    return "knowledge_insufficient"


def _retrieval_truth_fields(search: Any | None) -> dict[str, Any]:
    return {
        "retrieval_strategy": str(
            getattr(
                search,
                "retrieval_strategy",
                "knowledge.keyword-baseline.v1",
            )
            or "retrieval_strategy_unavailable"
        )[:128],
        "retrieval_fallback_used": bool(
            getattr(search, "retrieval_fallback_used", False)
        ),
        "retrieval_hybrid_success": bool(
            getattr(search, "retrieval_hybrid_success", False)
        ),
        "retrieval_safety_reason_code": str(
            getattr(
                search,
                "retrieval_safety_reason_code",
                "untraced_keyword_baseline",
            )
            or "retrieval_status_unavailable"
        )[:128],
    }


def _receipt(
    request_id: int,
    search: Any,
    retrieved: tuple[CanonicalChunkRef, ...],
    consumed: tuple[CanonicalChunkRef, ...],
    used: tuple[CanonicalChunkRef, ...],
    output_sha: str,
    *,
    context: TutorContext | None,
    execution_mode: str = "deterministic",
    physical_dispatch_count: int = 0,
    dispatch_attempt_sha256s: tuple[str, ...] = (),
    contributing_dispatch_id: int | None = None,
    contributing_attempt_no: int = 0,
) -> TutorGroundingReceipt:
    retrieval_truth = _retrieval_truth_fields(search)
    required_point_ids = tuple(search.supported_required_points) + tuple(search.missing_required_points)
    supporting = getattr(search, "supporting_chunk_ids_by_required_point", {}) or {}
    bindings: list[RequiredPointChunkBinding] = []
    used_ids = {ref.chunk_id for ref in used}
    for point_id in search.supported_required_points:
        chunk_ids = tuple(
            chunk_id
            for chunk_id in supporting.get(point_id, ())
            if chunk_id in used_ids
        )
        if not chunk_ids:
            raise _error(503, "tutor_evidence_invalid", request_id=request_id)
        bindings.append(
            RequiredPointChunkBinding(
                required_point_id=point_id,
                chunk_ids=chunk_ids,
            )
        )
    base = {
        "request_id": request_id,
        "retrieved": [item.model_dump(mode="json") for item in retrieved],
        "consumed": [item.model_dump(mode="json") for item in consumed],
        "used": [item.model_dump(mode="json") for item in used],
        "context": context.provider_payload() if context else None,
        "execution_mode": execution_mode,
        "physical_dispatch_count": physical_dispatch_count,
        "dispatch_attempt_sha256s": dispatch_attempt_sha256s,
        "contributing_dispatch_id": contributing_dispatch_id,
        "contributing_attempt_no": contributing_attempt_no,
        **retrieval_truth,
        "output": output_sha,
    }
    digest = _hash(base)
    return TutorGroundingReceipt(
        request_id=request_id,
        assistant_message_id=None,
        contributing_dispatch_id=contributing_dispatch_id,
        contributing_attempt_no=contributing_attempt_no,
        dispatch_attempt_sha256s=dispatch_attempt_sha256s,
        knowledge_base_id=search.knowledge_base_id,
        knowledge_base_version=search.knowledge_base_version,
        manifest_status=search.manifest_status,
        manifest_reasons=tuple(search.manifest_reasons),
        retrieval_query_sha256=_hash(str(search.query)),
        **retrieval_truth,
        retrieved_chunk_refs=retrieved,
        requested_chunk_refs=retrieved,
        consumed_chunk_refs=consumed,
        used_chunk_refs=used,
        required_point_ids=required_point_ids,
        point_chunk_bindings=tuple(bindings),
        missing_point_ids=tuple(search.missing_required_points),
        grounding_context_sha256=_hash(
            context.provider_payload() if context else {"request_id": request_id}
        ),
        final_request_sha256=_hash(base),
        accepted_output_sha256=output_sha,
        execution_mode=execution_mode,
        physical_dispatch_count=physical_dispatch_count,
        receipt_sha256=digest,
    )


def _receipt_with_attempt_chain(
    receipt: TutorGroundingReceipt,
    *,
    dispatch_request_sha256s: tuple[str, ...],
    accepted_output_sha256: str,
) -> TutorGroundingReceipt:
    payload = receipt.model_dump(mode="json")
    payload.update(
        {
            "dispatch_attempt_sha256s": dispatch_request_sha256s,
            "physical_dispatch_count": len(dispatch_request_sha256s),
            "contributing_dispatch_id": None,
            "contributing_attempt_no": 0,
            "accepted_output_sha256": accepted_output_sha256,
        }
    )
    payload["receipt_sha256"] = _hash(
        {key: value for key, value in payload.items() if key != "receipt_sha256"}
    )
    return TutorGroundingReceipt.model_validate(payload)


def _retrieval_required_points(
    *,
    payload: CreateTutorMessage,
    context: TutorContext,
) -> list[str]:
    del payload, context
    # Chapter/slide identifiers and inferred weak-point labels are routing
    # context, not assertions that canonical evidence must contain those
    # strings. The current Tutor request contract has no explicit hard
    # evidence requirement, so keep the strict support set empty.
    return []


def _retrieval_query(*, payload: CreateTutorMessage, context: TutorContext) -> str:
    del context
    return payload.question.strip()


def _course_with_access(db: Session, *, user_id: int, course_id: int) -> Course:
    course = db.query(Course).filter(Course.id == course_id).one_or_none()
    task = (
        db.get(GenerationTask, course.generation_task_id)
        if course is not None and course.generation_task_id is not None
        else None
    )
    is_preview = bool(course is not None and metadata_from_course(course, task)["is_preview"])
    # 属主放宽：Early Publish 后质量审计会把课写回 rejected（或 preview），
    # 属主对自己的课应始终可对话（学习页本身不拦属主）；归档是显式下架语义，
    # 对属主仍拒绝。
    is_owner = course is not None and course.user_id == user_id
    unavailable = course is None or course.status == "archived" or (
        course is not None and not is_owner and (course.review_status == "rejected" or is_preview)
    )
    allowed = not unavailable and (
        is_owner
        or db.query(UserCourse)
        .filter(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
            UserCourse.status.in_(("saved", "learning", "completed")),
        )
        .first()
        is not None
    )
    if not allowed:
        raise _error(403, "tutor_course_access_denied")
    return course


def _course_has_grounded_evidence(db: Session, *, course: Course) -> bool:
    """Admit grounded answers only for the course's audited Phase4 evidence."""

    try:
        package = load_personalized_rag_package(db, course=course)
    except PersonalizedRagStorageError:
        # Stored Phase4 markers that no longer decode are an integrity problem,
        # not a reason to manufacture an insufficiency answer.
        raise _error(503, "tutor_evidence_invalid", course_id=course.id)
    if package is None:
        return False
    sidecar_read = read_task_owned_evidence_sidecar(
        db,
        course=course,
        phase4_package=package,
    )
    if sidecar_read.status == "available":
        return True
    if sidecar_read.status == "tampered":
        raise _error(503, "tutor_evidence_invalid", course_id=course.id)
    return False


_ASCII_TERM_RE = re.compile(r"[a-z0-9][a-z0-9._-]+")
_CJK_CHAR_RE = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0002a6df]")


def _question_terms(question: str) -> tuple[str, ...]:
    """问题词元：ASCII 词（≥2 字符）+ CJK 相邻 2-gram（中文无空格分词，2-gram 近似）。"""

    normalized = " ".join(question.casefold().split())
    terms = [word for word in _ASCII_TERM_RE.findall(normalized) if len(word) >= 2]
    characters = [ch for ch in normalized if _CJK_CHAR_RE.match(ch)]
    terms.extend(a + b for a, b in zip(characters, characters[1:]))
    return tuple(dict.fromkeys(terms))


def _slide_plain_text(slide: CourseSlide) -> str:
    parts = [slide.title or ""]
    if slide.content_html:
        parts.append(unescape(re.sub(r"<[^>]+>", " ", slide.content_html)))
    if slide.content_md:
        parts.append(slide.content_md)
    return " ".join(part for part in parts if part)


def _slide_excerpt(slide: CourseSlide, terms: tuple[str, ...], width: int = 220) -> str:
    text = " ".join(_slide_plain_text(slide).split())
    lowered = text.casefold()
    positions = [lowered.find(term) for term in terms if lowered.find(term) >= 0]
    start = max(0, min(positions, default=0) - 40)
    return text[start : start + width]


def _slide_evidence_search(*, course: Course, query: str) -> Any:
    """slides 证据检索的检索真值（确定性/Provider 两条路径共用同一形状）。"""

    return SimpleNamespace(
        knowledge_base_id=f"course-slides-{course.id}",
        knowledge_base_version=f"course-{course.id}-slides",
        manifest_status="verified",
        manifest_reasons=("course_slide_evidence",),
        query=query,
        supported_required_points=(),
        missing_required_points=(),
        supporting_chunk_ids_by_required_point={},
        retrieval_strategy="course-slides.keyword.v1",
        retrieval_fallback_used=False,
        retrieval_hybrid_success=False,
        retrieval_safety_reason_code="course_slide_keyword",
    )


def _slide_evidence_chunk(*, course: Course, slide: CourseSlide, excerpt: str) -> Any:
    """把课程页包成检索 chunk 形状，供 _citation/_canonical_ref/_receipt 消费。"""

    slide_sha = _hash(
        (course.id, slide.slide_no, slide.title, slide.content_md or slide.content_html or "")
    )
    heading = slide.title or f"第{slide.slide_no}页"
    return SimpleNamespace(
        knowledge_base_id=f"course-slides-{course.id}",
        knowledge_base_version=f"course-{course.id}-slides",
        chunk_id=f"course-{course.id}-slide-{slide.slide_no}",
        chunk_version=slide_sha,
        source_path=f"course://{course.id}/slides/{slide.slide_no}",
        heading_path=[heading],
        occurrence_index=1,
        identity_version="course-slide-v1",
        parser_version="course-slide-v1",
        source_version=str(slide.updated_at or ""),
        content_sha256=slide_sha,
        document_title=heading,
        heading=heading,
        excerpt=excerpt,
        verification_reasons=(),
        verification_status="verified",
        to_dict=lambda: {"chunk_id": f"course-{course.id}-slide-{slide.slide_no}"},
    )


def _slide_evidence_hits(
    db: Session,
    *,
    course: Course,
    question: str,
    top_k: int = 3,
) -> list[tuple[Any, CourseSlide, str]]:
    """课程内证据检索：mock/Early Publish 课没有 Phase4 证据包，
    但 slides 本身就是课程内容——关键词命中即构成可引用的 grounded 证据。"""

    terms = _question_terms(question)
    if not terms:
        return []
    slides = (
        db.query(CourseSlide)
        .filter(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no.asc())
        .all()
    )
    scored: list[tuple[float, CourseSlide]] = []
    for slide in slides:
        haystack = _slide_plain_text(slide).casefold()
        title = (slide.title or "").casefold()
        score = 0.0
        for term in terms:
            hits = haystack.count(term)
            if hits:
                score += hits + (2 if term in title else 0)
        if score > 0:
            scored.append((score, slide))
    scored.sort(key=lambda item: (-item[0], item[1].slide_no))
    return [
        (
            _slide_evidence_chunk(course=course, slide=slide, excerpt=_slide_excerpt(slide, terms)),
            slide,
            _slide_excerpt(slide, terms),
        )
        for _score, slide in scored[:top_k]
    ]


def _build_slide_evidence_answer(
    *,
    course: Course,
    request: TutorRequest,
    payload: CreateTutorMessage,
    learner_segment: str,
    course_source: str,
    profile_source: str,
    source_identity: Mapping[str, str | None],
    matches: list[tuple[Any, CourseSlide, str]],
    query: str,
) -> tuple[TutorAnswer, TutorGroundingReceipt]:
    """课程 slides 证据的确定性 grounded 回答（同一 TutorAnswer validator 约束）。"""

    chunks = tuple(chunk for chunk, _slide, _excerpt in matches)
    citations = tuple(_citation(chunk) for chunk in chunks[:8])
    blocks: list[TutorAnswerBlock] = []
    for index, (_chunk, slide, excerpt) in enumerate(matches, start=1):
        heading = slide.title or f"第{slide.slide_no}页"
        blocks.append(
            TutorAnswerBlock(
                block_id=f"slide-evidence-{index}",
                block_type="factual",
                text=f"结合第 {slide.slide_no} 页《{heading}》：{excerpt}",
                citation_ids=(citations[index - 1].citation_id,),
            )
        )
    # TutorAnswer validator 要求 answer == "\n\n".join(blocks)（去首尾空白后逐字相等）
    text = "\n\n".join(block.text for block in blocks)
    search = _slide_evidence_search(course=course, query=query)
    usage = TutorSafeUsage(request_count=0, finish_reason="deterministic_fallback", usage_complete=True)
    answer = TutorAnswer(
        answer=text,
        answer_blocks=tuple(blocks),
        answer_type="concept_explanation",
        learner_segment=learner_segment,
        course_id=course.id,
        chapter_id=payload.chapter_id,
        slide_no=payload.slide_no,
        knowledge_status="grounded",
        citations=citations,
        missing_points=(),
        suggested_actions=(TutorSuggestedAction(action_type="clarify_question", label="继续追问", reason="可结合当前学习步骤继续澄清。", course_id=course.id),),
        source="rule_fallback",
        course_source=course_source,
        profile_source=profile_source,
        **dict(source_identity),
        fallback_used=True,
        **_retrieval_truth_fields(search),
        execution_mode="deterministic",
        safe_usage=usage,
    )
    request.status = "fallback"
    refs = tuple(_canonical_ref(chunk) for chunk in chunks)
    return answer, _receipt(
        request.id,
        search,
        refs,
        refs,
        refs,
        _hash(answer.model_dump(mode="json")),
        context=None,
    )


def _resolve_or_create_session(db: Session, *, request: TutorRequest, payload: CreateTutorMessage, course: Course) -> TutorSession:
    if payload.session_id is not None:
        session = _owned_session(db, user_id=request.user_id, session_id=payload.session_id, course_id=course.id)
        if payload.retry_of_message_id is not None:
            retry = (
                db.query(TutorMessage)
                .filter(
                    TutorMessage.id == payload.retry_of_message_id,
                    TutorMessage.session_id == session.id,
                    TutorMessage.role == "assistant",
                    TutorMessage.status.in_(("timeout", "error")),
                )
                .one_or_none()
            )
            if retry is None:
                raise _error(422, "request_validation_error")
        return session
    if payload.retry_of_message_id is not None:
        raise _error(422, "request_validation_error")
    session = TutorSession(user_id=request.user_id, course_id=course.id, title=" ".join(payload.question.split())[:120] or "Tutor 会话", status="active")
    db.add(session); db.flush(); return session


def _owned_session(db: Session, *, user_id: int, session_id: int, course_id: int | None = None, include_deleted: bool = False) -> TutorSession:
    query = db.query(TutorSession).filter(TutorSession.id == session_id, TutorSession.user_id == user_id)
    if course_id is not None: query = query.filter(TutorSession.course_id == course_id)
    if not include_deleted: query = query.filter(TutorSession.status != "deleted")
    session = query.one_or_none()
    if session is None: raise _error(404, "tutor_session_not_found")
    return session


def _validate_anchors(db: Session, *, course_id: int, payload: CreateTutorMessage) -> None:
    if payload.slide_no is not None and db.query(CourseSlide).filter(CourseSlide.course_id == course_id, CourseSlide.slide_no == payload.slide_no).first() is None:
        raise _error(422, "tutor_anchor_invalid")
    if payload.slide_id is not None:
        raise _error(422, "tutor_anchor_invalid")
    if payload.chapter_id is None:
        return
    course = db.get(Course, course_id)
    if course is None:
        raise _error(422, "tutor_anchor_invalid")
    try:
        package = load_personalized_rag_package(db, course=course)
    except PersonalizedRagStorageError:
        raise _error(422, "tutor_anchor_invalid") from None
    if package is None:
        raise _error(422, "tutor_anchor_invalid")
    chapters = tuple(package.handout.chapters)
    chapter_index = next(
        (index for index, chapter in enumerate(chapters, start=1) if chapter.chapter_id == payload.chapter_id),
        None,
    )
    if chapter_index is None:
        raise _error(422, "tutor_anchor_invalid")
    if payload.slide_no is not None and payload.slide_no != chapter_index:
        # The persisted Phase4 codec fixes chapter ordering to CourseSlide.slide_no;
        # reject rather than inferring a mapping when it cannot be proven.
        raise _error(422, "tutor_anchor_invalid")


def _next_sequence(db: Session, session_id: int) -> int:
    return int(db.query(func.coalesce(func.max(TutorMessage.sequence_no), 0)).filter(TutorMessage.session_id == session_id).scalar() or 0) + 1


def _request_lease_expired(request: TutorRequest) -> bool:
    if request.status not in {"reserved", "running"} or request.lease_expires_at is None:
        return False
    lease = request.lease_expires_at
    if lease.tzinfo is None:
        lease = lease.replace(tzinfo=timezone.utc)
    return lease <= _now()


def _expire_request(db: Session, request: TutorRequest) -> None:
    request.status="timeout"; request.http_status=504; request.error_code="tutor_dispatch_lease_expired"; request.completed_at=_now(); request.lease_expires_at=None; db.commit()


def _expire_request_if_running(db: Session, *, request_id: int) -> None:
    request = db.get(TutorRequest, request_id)
    if request is not None and request.status in {"reserved", "running"}:
        request.status = "timeout"
        request.http_status = 504
        request.error_code = "tutor_dispatch_lease_expired"
        request.completed_at = _now()
        request.lease_expires_at = None
        db.commit()


def _mark_terminal_error(
    db: Session,
    *,
    request_id: int,
    status: str,
    http_status: int,
    error_code: str,
) -> None:
    request = db.get(TutorRequest, request_id)
    if request is None or request.status not in {"reserved", "running"}:
        return
    request.status = status
    request.http_status = http_status
    request.error_code = error_code
    request.completed_at = _now()
    request.lease_expires_at = None
    db.commit()


def _is_provider_preflight_error(error: AppException) -> bool:
    payload = error.error if isinstance(error.error, dict) else {}
    return payload.get("error_code") in {
        "tutor_provider_budget_unconfigured",
        "tutor_tokenizer_unconfigured",
    }


def _check_rate_limits(db: Session, *, user_id: int, settings: Settings) -> None:
    now = _now()
    minute_start = now - timedelta(seconds=60)
    minute_rows = (
        db.query(TutorRequest.created_at)
        .filter(
            TutorRequest.user_id == user_id,
            TutorRequest.created_at >= minute_start,
        )
        .order_by(TutorRequest.created_at.asc())
        .all()
    )
    if len(minute_rows) >= settings.tutor_user_requests_per_minute:
        earliest = minute_rows[0][0]
        if earliest.tzinfo is None:
            earliest = earliest.replace(tzinfo=timezone.utc)
        retry_after = max(1, ceil(60 - max(0, (now - earliest).total_seconds())))
        raise _error(429, "tutor_rate_limited", retry_after=retry_after)
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    day_count = db.query(TutorRequest).filter(
        TutorRequest.user_id == user_id,
        TutorRequest.created_at >= day_start,
    ).count()
    if day_count >= settings.tutor_user_requests_per_day:
        raise _error(429, "tutor_rate_limited", retry_after=max(1, ceil((day_start + timedelta(days=1) - now).total_seconds())))


def _replay_response(db: Session, request: TutorRequest) -> TutorMessageResponse:
    if request.session_id is None or request.user_message_id is None or request.assistant_message_id is None: raise _error(request.http_status or 500, request.error_code or "tutor_generation_failed", request_id=request.id)
    request.replay_count += 1
    db.commit()
    session=_owned_session(db, user_id=request.user_id, session_id=request.session_id); user=db.get(TutorMessage, request.user_message_id); assistant=db.get(TutorMessage, request.assistant_message_id)
    if user is None or assistant is None or not assistant.answer_payload: raise _error(request.http_status or 500, request.error_code or "tutor_generation_failed", request_id=request.id)
    answer=TutorAnswer.model_validate(assistant.answer_payload)
    return TutorMessageResponse(request=_request_public(request, replayed=True), session=_session_public(db, session), user_message=_message_public(user), assistant_message=_message_public(assistant), answer=_answer_public(answer))


def _canonical_ref(chunk: Any) -> CanonicalChunkRef:
    return CanonicalChunkRef(knowledge_base_id=chunk.knowledge_base_id, knowledge_base_version=chunk.knowledge_base_version, chunk_id=chunk.chunk_id, chunk_version=chunk.chunk_version, source_path=chunk.source_path, heading_path=tuple(chunk.heading_path), occurrence_index=chunk.occurrence_index, identity_version=chunk.identity_version, parser_version=chunk.parser_version, source_version=chunk.source_version, content_sha256=chunk.content_sha256)


def _verified_canonical_chunks(
    authority: KnowledgeAuthority,
    chunks: tuple[Any, ...],
) -> tuple[Any, ...]:
    """Use the same selector-and-identity fence as the Phase6 sidecar adapter."""

    verified: list[Any] = []
    resolver = getattr(authority, "resolve_selector", None)
    if not callable(resolver):
        raise _error(503, "tutor_evidence_invalid")
    for chunk in chunks:
        ref = _canonical_ref(chunk)
        resolved = resolver(ref.model_dump(mode="python"))
        if (
            resolved is None
            or resolved.verification_status != "verified"
            or resolved.verification_reasons
            or _canonical_ref(resolved) != ref
        ):
            raise _error(503, "tutor_evidence_invalid")
        verified.append(resolved)
    return tuple(verified)


def _citation(chunk: Any) -> TutorCitation:
    cid = "cit_" + _hash("\n".join((chunk.knowledge_base_id, chunk.knowledge_base_version, chunk.chunk_id, chunk.chunk_version)))
    return TutorCitation(citation_id=cid, knowledge_base_id=chunk.knowledge_base_id, knowledge_base_version=chunk.knowledge_base_version, chunk_id=chunk.chunk_id, chunk_version=chunk.chunk_version, document_title=chunk.document_title, source_path=chunk.source_path, source_version=chunk.source_version, identity_version=chunk.identity_version, heading=chunk.heading, heading_path=tuple(chunk.heading_path), occurrence_index=chunk.occurrence_index, parser_version=chunk.parser_version, excerpt=chunk.excerpt[:600], content_sha256=chunk.content_sha256, snapshot_sha256=_hash(chunk.to_dict()), verification_status="verified", verification_reasons=tuple(chunk.verification_reasons))


def _answer_public(answer: TutorAnswer) -> TutorAnswerPublic:
    seed_notice = (
        "课程或学习画像使用了 Seed 数据。"
        if answer.course_source == "seed" or answer.profile_source == "seed"
        else None
    )
    return TutorAnswerPublic(contract_version=answer.contract_version, answer=answer.answer, answer_blocks=answer.answer_blocks, answer_type=answer.answer_type, learner_segment=answer.learner_segment, course_id=answer.course_id, chapter_id=answer.chapter_id, slide_no=answer.slide_no, knowledge_status=answer.knowledge_status, citations=tuple(TutorCitationPublic(citation_id=item.citation_id, document_title=item.document_title, heading=item.heading, excerpt=item.excerpt, source_label=item.document_title, knowledge_base_version=item.knowledge_base_version) for item in answer.citations), missing_points=answer.missing_points, suggested_actions=answer.suggested_actions, source=answer.source, course_source=answer.course_source, course_seed_family=answer.course_seed_family, course_seed_key=answer.course_seed_key, course_seed_version=answer.course_seed_version, profile_source=answer.profile_source, profile_seed_family=answer.profile_seed_family, profile_seed_key=answer.profile_seed_key, profile_seed_version=answer.profile_seed_version, seed_notice=seed_notice, fallback_used=answer.fallback_used, retrieval_strategy=answer.retrieval_strategy, retrieval_fallback_used=answer.retrieval_fallback_used, retrieval_hybrid_success=answer.retrieval_hybrid_success, retrieval_safety_reason_code=answer.retrieval_safety_reason_code, execution_mode=answer.execution_mode, error_code=answer.error_code, safe_usage=answer.safe_usage)


def _message_public(message: TutorMessage) -> TutorMessagePublic:
    answer = TutorAnswer.model_validate(message.answer_payload) if message.answer_payload else None
    return TutorMessagePublic(id=message.id, session_id=message.session_id, sequence_no=message.sequence_no, role=message.role, status=message.status, content=message.content, answer=_answer_public(answer) if answer else None, source=message.source, course_source=answer.course_source if answer else "unknown", profile_source=answer.profile_source if answer else "unknown", fallback_used=message.fallback_used, execution_mode=message.execution_mode, error_code=message.error_code, safe_usage=TutorSafeUsage.model_validate(message.safe_usage) if message.safe_usage else None, created_at=message.created_at)


def _session_public(db: Session, session: TutorSession) -> TutorSessionPublic:
    count=db.query(TutorMessage).filter(TutorMessage.session_id == session.id).count()
    return TutorSessionPublic(id=session.id, course_id=session.course_id, title=session.title, status=session.status, message_count=count, last_message_at=session.last_message_at, created_at=session.created_at, updated_at=session.updated_at)


def _request_public(request: TutorRequest, *, replayed: bool) -> TutorRequestPublic:
    return TutorRequestPublic(id=request.id, course_id=request.course_id, session_id=request.session_id, status=request.status, http_status=request.http_status, error_code=request.error_code, replayed=replayed, retryable=request.status in {"timeout", "error"}, created_at=request.created_at, completed_at=request.completed_at)


def _source_truth(
    db: Session,
    *,
    course: Course,
    profile: LearnerProfile | None,
) -> tuple[str, str]:
    """Project existing source metadata without inventing unavailable provenance."""

    summary = generation_source_for_course(db, course)
    course_source = str(summary.get("content_source") or "unknown")
    if course_source not in {"real_llm", "mixed", "rule_fallback", "seed", "mock"}:
        course_source = "unknown"
    profile_source = str(summary.get("profile_source") or "unknown")
    if profile_source not in {"questionnaire", "diagnosed", "seed"}:
        profile_source = (
            profile.profile_source
            if profile and profile.profile_source in {"questionnaire", "diagnosed", "seed"}
            else "unknown"
        )
    return course_source, profile_source


def _source_seed_identity(
    db: Session,
    *,
    course: Course,
    profile: LearnerProfile | None,
    course_source: str,
    profile_source: str,
) -> dict[str, str | None]:
    """Forward only provenance already carried by the existing source summary."""

    del profile  # LearnerProfile has no seed-identity columns to invent from.
    summary = generation_source_for_course(db, course)
    course_seed = {
        "course_seed_family": _optional_seed_value(summary.get("seed_family")),
        "course_seed_key": _optional_seed_value(summary.get("seed_key")),
        "course_seed_version": _optional_seed_value(summary.get("seed_version")),
    }
    profile_seed = {
        "profile_seed_family": _optional_seed_value(summary.get("profile_seed_family")),
        "profile_seed_key": _optional_seed_value(summary.get("profile_seed_key")),
        "profile_seed_version": _optional_seed_value(summary.get("profile_seed_version")),
    }
    return {
        **(course_seed if course_source == "seed" else {
            "course_seed_family": None,
            "course_seed_key": None,
            "course_seed_version": None,
        }),
        **(profile_seed if profile_source == "seed" else {
            "profile_seed_family": None,
            "profile_seed_key": None,
            "profile_seed_version": None,
        }),
    }


def _optional_seed_value(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:128] if value else None


def _learner_segment(profile: LearnerProfile | None) -> str:
    if profile is None: return "unknown"
    text=" ".join([profile.current_level or "", profile.recommended_difficulty or "", *(profile.skill_tags or [])]).casefold()
    if "backend" in text or "fastapi" in text or "python" in text: return "backend_developer"
    if "运营" in text or "知识库" in text: return "knowledge_operator"
    if "beginner" in text or "入门" in text or "零基础" in text: return "beginner"
    return "unknown"


def _hash(value: Any) -> str:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()


def _now() -> datetime: return datetime.now(timezone.utc)


def _error(status: int, error_code: str, **detail: Any) -> AppException:
    return AppException(code=status, message=error_code, error={"error_code": error_code, **detail})
