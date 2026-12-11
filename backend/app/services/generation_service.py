from decimal import Decimal
import logging
import math
import os
import re
from typing import Any, Mapping
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import mock_orchestrator
from app.core.config import get_settings
from app.core.exceptions import AppException
from app.llm.base import LLMClientError
from app.llm.factory import get_llm_client
from app.models.course import Course, CourseSlide
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.profile import LearnerProfile
from app.services.course_variant import FORMAL_GENERATION_MODE
from app.services.course_variant import FORMAL_VARIANT
from app.services.course_variant import PREVIEW_GENERATION_MODE
from app.services.course_variant import PREVIEW_REVIEW_STATUSES
from app.services.course_variant import metadata_from_course
from app.services.course_variant import metadata_from_task
from app.services.course_variant import normalized_generation_options
from app.services.llm_service import fallback_reason_from_exception
from app.services.planning_outline_service import (
    FROZEN_OUTLINE_CONTRACT_VERSION,
    outline_hash_for_plan,
)
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    canonical_stage_code,
    generation_failure_for_task,
    generation_source_for_task,
    sanitize_public_metadata,
    stage_display_name,
)
from app.services.generation_artifact_service import conditional_transition_task
from app.services.generation_runtime import (
    GenerationIdempotencyConflict,
    GenerationRuntimeError,
    claim_generation_task,
    find_idempotent_task,
    generation_request_fingerprint,
    get_runtime_summary,
    initialize_task_runtime,
    list_public_events,
    record_terminal_event,
    resume_task,
    utc_now,
)
from app.services.rag_demo_seed_service import profile_seed_metadata
from app.services.personalized_rag_quality_service import (
    quality_gate_for_course as personalized_rag_quality_gate_for_course,
)
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
)
from app.services.planning_diagnostic_observability import PlanningDiagnosticSession


logger = logging.getLogger(__name__)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)

GENERATION_CHAT_SYSTEM_PROMPT = """你是智学工坊课程生成页的对话助手。
你的职责是围绕用户正在生成或调整的课程进行澄清、建议和内容修改说明。
要求：
- 全程使用中文回答。
- 优先追问能影响课程结构、难度、实操任务或测评方式的信息。
- 如果用户要求调整课程，明确说明你会如何调整目标、章节、练习或测评。
- 不要声称已经完成数据库写入、课程发布或后台任务，除非调用方提供了明确结果。"""
LOCAL_DEMO_LLM_PROVIDER = "local-simulated"
LOCAL_DEMO_LLM_MODEL = "course-chat-demo"


def create_generation_task(
    db: Session,
    *,
    user_id: int,
    learning_goal_id: int,
    generation_options: dict[str, Any],
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    goal = _get_goal_for_user(db, user_id=user_id, learning_goal_id=learning_goal_id)
    if not goal.confirmed:
        raise AppException(code=400, message="learning goal must be confirmed first")
    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    )
    profile_metadata = profile_seed_metadata(profile)
    profile_source = (
        str(profile.profile_source)
        if profile is not None
        and profile.profile_source in {"questionnaire", "diagnosed", "seed"}
        else "unknown"
    )
    normalized_options = dict(normalized_generation_options(generation_options))
    request_fingerprint = generation_request_fingerprint(
        learning_goal_id=goal.id,
        generation_options=normalized_options,
    )
    normalized_idempotency_key = (
        str(idempotency_key).strip() if idempotency_key is not None else None
    )
    if normalized_idempotency_key:
        try:
            existing_task = find_idempotent_task(
                db,
                user_id=user_id,
                idempotency_key=normalized_idempotency_key,
                request_fingerprint=request_fingerprint,
            )
        except GenerationIdempotencyConflict as exc:
            raise AppException(
                code=409,
                message=str(exc),
            ) from exc
        if existing_task is not None:
            return _task_created_response(db, existing_task)
    normalized_options["_task_meta"] = {
        "contract_version": CONTRACT_VERSION,
        "current_stage": "target_recognition",
        "execution_mode": "live",
        "profile_source": profile_source,
        "profile_seed_family": profile_metadata.get("seed_family"),
        "profile_seed_key": profile_metadata.get("seed_key"),
        "profile_seed_version": profile_metadata.get("seed_version"),
        "metrics_status": "not_measured",
    }
    # Phase 1.1 plan-first: snapshot a confirmed frozen outline onto the task
    # so planning replays exactly what the user confirmed (decision B). The
    # snapshot happens after request-fingerprint computation on purpose —
    # idempotency stays a function of the client-visible request only.
    frozen_entry = goal.plan_outline if isinstance(goal.plan_outline, dict) else {}
    frozen_plan = frozen_entry.get("plan") if isinstance(frozen_entry.get("plan"), dict) else None
    if frozen_plan is not None:
        recomputed = outline_hash_for_plan(frozen_plan)
        if str(frozen_entry.get("outline_hash") or "") != recomputed:
            raise AppException(
                code=409,
                message="frozen_outline_hash_mismatch",
                error={"reason_code": "frozen_outline_hash_mismatch"},
            )
        normalized_options["_frozen_plan"] = {
            "contract_version": FROZEN_OUTLINE_CONTRACT_VERSION,
            "outline_hash": recomputed,
            "confirmed_at": str(frozen_entry.get("confirmed_at") or ""),
            "plan": frozen_plan,
        }
    source_preview_course_id = _positive_int(normalized_options.get("source_preview_course_id"))
    if source_preview_course_id is not None:
        get_preview_course_for_user(
            db,
            user_id=user_id,
            preview_course_id=source_preview_course_id,
        )

    task = GenerationTask(
        user_id=user_id,
        learning_goal_id=goal.id,
        status="created",
        current_stage="target_recognition",
        progress=Decimal("0.00"),
        generation_options=normalized_options,
    )
    db.add(task)
    try:
        initialize_task_runtime(
            db,
            task=task,
            idempotency_key=normalized_idempotency_key,
            request_fingerprint=request_fingerprint,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        if not normalized_idempotency_key:
            raise
        try:
            existing_task = find_idempotent_task(
                db,
                user_id=user_id,
                idempotency_key=normalized_idempotency_key,
                request_fingerprint=request_fingerprint,
            )
        except GenerationIdempotencyConflict as conflict:
            raise AppException(
                code=409,
                message=str(conflict),
            ) from conflict
        if existing_task is None:
            raise
        return _task_created_response(db, existing_task)
    db.refresh(task)
    return _task_created_response(db, task)


def create_full_generation_task_from_preview(
    db: Session,
    *,
    user_id: int,
    preview_course_id: int,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    preview_course = get_preview_course_for_user(
        db,
        user_id=user_id,
        preview_course_id=preview_course_id,
    )
    preview_task = (
        db.get(GenerationTask, preview_course.generation_task_id)
        if preview_course.generation_task_id is not None
        else None
    )
    if preview_task is None or preview_task.learning_goal_id is None:
        raise AppException(code=400, message="preview course is missing generation task")

    options = dict(preview_task.generation_options or {})
    for pointer_key in (
        "_evidence_meta",
        "_evidence_sidecar_policy",
        "_evidence_sidecar_meta",
        "formal_course_id",
        "formal_generation_task_id",
    ):
        options.pop(pointer_key, None)
    options.update(
        {
            "generation_mode": FORMAL_GENERATION_MODE,
            "course_variant": FORMAL_VARIANT,
            "is_preview": False,
            "source_preview_course_id": preview_course.id,
        }
    )
    return create_generation_task(
        db,
        user_id=user_id,
        learning_goal_id=preview_task.learning_goal_id,
        generation_options=options,
        idempotency_key=idempotency_key,
    )


def run_generation_task(
    db: Session,
    task_id: int,
    *,
    diagnostic_session: PlanningDiagnosticSession | None = None,
) -> None:
    bind = db.get_bind()
    try:
        with Session(bind=bind, future=True) as task_db:
            if diagnostic_session is not None:
                mock_orchestrator.run_planning_diagnostic_task(
                    task_db,
                    task_id=task_id,
                    diagnostic_session=diagnostic_session,
                )
                return

            task = task_db.get(GenerationTask, task_id)
            if task is None:
                # Preserve the historical safe-error path used by diagnostics
                # and callers that pass an invalid identifier.
                mock_orchestrator.run_mock_generation_task(
                    task_db,
                    task_id=task_id,
                )
                return
            settings = get_settings()
            guard = claim_generation_task(
                task_db,
                worker_owner=f"inline:{os.getpid()}:{uuid4().hex[:16]}",
                task_id=task_id,
                lease_seconds=settings.generation_worker_lease_seconds,
                max_recoveries=settings.generation_worker_max_recoveries,
            )
            if guard is None:
                return
            from app.services.formal_generation_service import (
                requires_formal_generation_gateway,
                run_formal_generation_task,
            )

            if requires_formal_generation_gateway(task, settings=settings):
                run_formal_generation_task(
                    task_db,
                    task_id=task_id,
                    runtime_guard=guard,
                )
            else:
                mock_orchestrator.run_mock_generation_task(
                    task_db,
                    task_id=task_id,
                    runtime_guard=guard,
                )
    except Exception as exc:
        if diagnostic_session is not None:
            logger.error(
                "Planning diagnostic task execution failed",
                extra={
                    "task_id": task_id,
                    "error_type": exc.__class__.__name__,
                    "error_message": "planning_diagnostic_execution_failed",
                },
            )
            raise
        safe_error_code = fallback_reason_from_exception(exc)
        if (
            safe_error_code not in _PUBLIC_AGENT_ERROR_CODES
            or safe_error_code == "unknown_error"
        ):
            safe_error_code = "generation_failed"
        logger.error(
            "Generation task background execution failed with safe code %s (%s)",
            safe_error_code,
            exc.__class__.__name__,
            extra={
                "task_id": task_id,
                "error_type": exc.__class__.__name__,
                "error_code": safe_error_code,
            },
        )


async def chat_with_generation_agent(
    *,
    user_id: int,
    message: str,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    settings = get_settings()
    if not _has_llm_config(settings):
        return _local_generation_chat_response(
            message=message,
            history=history,
            fallback_reason="missing_config",
        )

    messages = [{"role": "system", "content": GENERATION_CHAT_SYSTEM_PROMPT}]
    messages.extend(_normalize_chat_history(history))
    messages.append({"role": "user", "content": message})

    llm_client = get_llm_client(settings=settings)
    try:
        reply = await llm_client.achat_text(
            messages,
            max_tokens=min(settings.llm_max_tokens, 900),
            temperature=settings.llm_temperature,
        )
    except LLMClientError as exc:
        fallback_reason = getattr(exc, "fallback_reason", "llm_unavailable")
        logger.warning(
            "Generation chat LLM call failed",
            extra={
                "user_id": user_id,
                "provider": settings.llm_provider,
                "model": settings.llm_model,
                "fallback_reason": fallback_reason,
                "error_type": exc.__class__.__name__,
            },
        )
        raise AppException(
            code=503,
            message="本地大模型暂时不可用，请检查 Ollama 服务、模型名称或后端环境变量",
        )

    reply = _strip_think_blocks(reply).strip()
    if not reply:
        raise AppException(
            code=503,
            message="本地大模型返回为空，请稍后重试",
        )

    return {
        "reply": reply,
        "model": settings.llm_model,
        "provider": settings.llm_provider,
        "simulated": False,
        "fallback_reason": None,
    }


def get_generation_task(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    task = _get_task_for_user(db, user_id=user_id, task_id=task_id)
    return _task_response(db, task)


# --- Phase 1.4 live-preview -------------------------------------
def get_generation_task_live_preview(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    # First-pages snapshot for immersive learning. Available once the
    # Early Publish course exists with materialized slides; later
    # stages (assessment/review/correction) may still be running.
    task = _get_task_for_user(db, user_id=user_id, task_id=task_id)
    base: dict[str, Any] = {
        "task_id": task.id,
        "task_status": task.status,
        "available": False,
        "reason": "content_stage_pending",
        "course_id": None,
        "pages": [],
    }
    if task.result_course_id is None:
        return base
    course = db.get(Course, task.result_course_id)
    if course is None:
        return base
    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
        .limit(50)
    ).all()
    pages = [
        {
            "slide_no": s.slide_no,
            "title": s.title,
            "content_md": s.content_md or "",
            # Display-ready HTML: content_md is a storage codec for some
            # course families (e.g. Phase 4 RAG handouts embed JSON payloads),
            # so immersive rendering must prefer this presentation field.
            "content_html": s.content_html or "",
            "layout_type": s.layout_type or "",
        }
        for s in slides
    ]
    base.update({
        "available": bool(pages),
        "reason": "" if pages else "slides_pending",
        "course_id": course.id,
        "course_title": course.title,
        "review_status": course.review_status,
        "generated_while_waiting": task.status == "running",
        "source_note": "early_publish",
        "pages": pages,
    })
    return base

def get_generation_agent_progress(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    task = _get_task_for_user(db, user_id=user_id, task_id=task_id)
    logs = db.scalars(
        select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
    ).all()

    return {
        "task_id": task.id,
        "agents": [_agent_progress_response(log) for log in logs],
    }


def get_generation_task_result(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    task = _get_task_for_user(db, user_id=user_id, task_id=task_id)
    if task.status == "failed":
        source = generation_source_for_task(db, task)
        logs = db.scalars(
            select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
        ).all()
        failure = generation_failure_for_task(
            task,
            logs=logs,
            fallback_used=bool(source.get("fallback_used")),
        )
        raise AppException(
            code=400,
            message=str(
                (failure or {}).get("reason_code")
                or source.get("error_code")
                or "generation_failed"
            ),
        )
    if task.status != "completed" or task.result_course_id is None:
        raise AppException(code=400, message="generation task is not completed")

    course = db.get(Course, task.result_course_id)
    if course is None:
        raise AppException(code=404, message="generated course not found")
    quality = _quality_gate_for_course(db, course=course)
    course_task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else task
    metadata = metadata_from_course(course, course_task)
    review_logs = db.scalars(
        select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
    ).all()

    return {
        "task_id": task.id,
        "learning_goal_id": task.learning_goal_id,
        "status": task.status,
        "course_id": course.id,
        "course_title": course.title,
        "generation_mode": metadata["generation_mode"],
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "formal_course_id": metadata["formal_course_id"],
        "can_generate_full": quality["can_generate_full"],
        "quality_gate_version": quality["quality_gate_version"],
        "quality_status": quality["quality_status"],
        "quality_risk_level": quality["quality_risk_level"],
        "quality_message": quality["quality_message"],
        "can_start_learning": quality["can_start_learning"],
        "knowledge_gap": _review_knowledge_gap_from_logs(review_logs),
        "generation_source": generation_source_for_task(db, task),
    }


def cancel_generation_task(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    task = _get_task_for_user(db, user_id=user_id, task_id=task_id)
    terminal_at = utc_now()
    transitioned = conditional_transition_task(
        db,
        task_id=task.id,
        from_statuses={"created", "running"},
        to_status="cancelled",
        values={
            "current_stage": "cancelled",
            "error_message": "cancelled_by_user",
            "safe_failure_code": "cancelled_by_user",
            "terminal_at": terminal_at,
            "worker_owner": None,
            "lease_token": None,
            "lease_expires_at": None,
        },
    )
    if transitioned:
        db.flush()
        db.refresh(task)
        record_terminal_event(
            db,
            task_id=task.id,
            terminal_status="cancelled",
            reason_code="cancelled_by_user",
            lease_epoch=int(task.lease_epoch or 0) or None,
            now=terminal_at,
        )
        db.commit()
        db.refresh(task)
    else:
        db.rollback()
        db.refresh(task)
        if task.status != "cancelled":
            raise AppException(
                code=409,
                message="generation_task_not_cancellable",
            )

    return _task_response(db, task)


def get_generation_task_events(
    db: Session,
    *,
    user_id: int,
    task_id: int,
    after_event_id: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    try:
        return list_public_events(
            db,
            user_id=user_id,
            task_id=task_id,
            after_event_id=after_event_id,
            limit=limit,
        )
    except LookupError as exc:
        raise AppException(code=404, message=str(exc)) from exc


def resume_generation_task(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> dict[str, Any]:
    try:
        task = resume_task(
            db,
            user_id=user_id,
            task_id=task_id,
        )
    except LookupError as exc:
        raise AppException(code=404, message=str(exc)) from exc
    except GenerationRuntimeError as exc:
        raise AppException(code=409, message=str(exc)) from exc
    return _task_response(db, task)


def _get_goal_for_user(
    db: Session,
    *,
    user_id: int,
    learning_goal_id: int,
) -> LearningGoal:
    goal = db.scalar(
        select(LearningGoal).where(
            LearningGoal.id == learning_goal_id,
            LearningGoal.user_id == user_id,
        )
    )
    if goal is None:
        raise AppException(code=404, message="learning goal not found")
    return goal


def _get_task_for_user(
    db: Session,
    *,
    user_id: int,
    task_id: int,
) -> GenerationTask:
    task = db.scalar(
        select(GenerationTask).where(
            GenerationTask.id == task_id,
            GenerationTask.user_id == user_id,
        )
    )
    if task is None:
        raise AppException(code=404, message="generation task not found")
    return task


def _review_knowledge_gap_from_logs(logs: list[AgentLog]) -> dict[str, Any] | None:
    """Surface the personal-path knowledge-gap summary stored on the review log.

    The review stage output (persisted to the review AgentLog) carries an
    optional `knowledge_gap` dict for partial-delivery-with-gap results.
    """
    for log in logs:
        output_data = log.output_data if isinstance(log.output_data, dict) else {}
        knowledge_gap = output_data.get("knowledge_gap")
        if isinstance(knowledge_gap, dict):
            return knowledge_gap
    return None


def _task_response(db: Session, task: GenerationTask) -> dict[str, Any]:
    metadata = metadata_from_task(task)
    source = generation_source_for_task(db, task)
    logs = db.scalars(
        select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
    ).all()
    failure = generation_failure_for_task(
        task,
        logs=logs,
        fallback_used=bool(source.get("fallback_used")),
    )
    return {
        "task_id": task.id,
        "status": task.status,
        "current_stage": canonical_stage_code(
            task.current_stage,
            default="target_recognition",
        ),
        "progress": _decimal_to_float(task.progress),
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
        "generation_mode": metadata["generation_mode"],
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "formal_course_id": metadata["formal_course_id"],
        "can_generate_full": metadata["can_generate_full"],
        # Phase 1.3 (decision A1): Early Publish writes result_course_id as
        # soon as course_generation succeeds; expose it while the task is
        # still running so the frontend can enter immersive learning early.
        "early_publish_course_id": (
            task.result_course_id if task.status == "running" else None
        ),
        "generation_source": source,
        "failure": failure,
        "knowledge_gap": _review_knowledge_gap_from_logs(logs),
        "runtime": get_runtime_summary(db, task=task),
    }


def _task_created_response(
    db: Session,
    task: GenerationTask,
) -> dict[str, Any]:
    metadata = metadata_from_task(task)
    return {
        "task_id": task.id,
        "status": task.status,
        "current_stage": canonical_stage_code(
            task.current_stage,
            default="target_recognition",
        ),
        "generation_mode": metadata["generation_mode"],
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "can_generate_full": metadata["can_generate_full"],
        "generation_source": generation_source_for_task(db, task),
    }


def _quality_gate_for_course(db: Session, *, course: Course) -> dict[str, Any]:
    task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else None
    metadata = metadata_from_course(course, task)
    report = db.scalar(
        select(ReviewReport)
        .where(ReviewReport.course_id == course.id)
        .order_by(ReviewReport.id.desc())
    )
    review_status = str(course.review_status or (report.review_status if report else "") or "pending")
    risk_level = str(report.risk_level if report is not None else "")
    if metadata["is_preview"]:
        status = review_status if review_status in PREVIEW_REVIEW_STATUSES else "preview_ready"
        failed = status == "preview_failed"
        return {
            "quality_status": status,
            "quality_gate_version": None,
            "quality_risk_level": "high" if failed else risk_level or "medium",
            "quality_message": (
                "课程预览检查未通过，请重新生成预览或调整学习目标。"
                if failed
                else "课程预览已生成，用于确认课程方向；确认后可生成正式课程。"
            ),
            "can_start_learning": False,
            "can_generate_full": (not failed) and metadata["formal_course_id"] is None,
        }
    is_phase4 = load_personalized_rag_package(db, course=course) is not None
    result = personalized_rag_quality_gate_for_course(db, course=course)
    return {
        "quality_gate_version": result.quality_gate_version if is_phase4 else None,
        "quality_status": result.status,
        "quality_risk_level": {
            "approved": "low",
            "warning": "medium",
            "rejected": "high",
        }[result.status],
        "quality_message": result.message,
        "can_start_learning": result.can_start,
        "can_generate_full": False,
    }


def get_preview_course_for_user(
    db: Session,
    *,
    user_id: int,
    preview_course_id: int,
) -> Course:
    course = db.get(Course, preview_course_id)
    if course is None:
        raise AppException(code=404, message="preview course not found")
    if course.user_id != user_id:
        raise AppException(code=403, message="preview course access denied")
    task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else None
    metadata = metadata_from_course(course, task)
    if not metadata["is_preview"]:
        raise AppException(code=400, message="course is not a preview course")
    return course


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _agent_progress_response(log: AgentLog) -> dict[str, Any]:
    output_data = log.output_data if isinstance(log.output_data, dict) else {}
    meta = output_data.get("_agent_meta") if isinstance(output_data, dict) else {}
    if not isinstance(meta, dict):
        meta = {}
    meta_trusted = meta.get("contract_version") == CONTRACT_VERSION
    trusted_meta = meta if meta_trusted else {}
    if meta_trusted:
        source = _public_agent_source(trusted_meta.get("source"))
        if source is None:
            source = _public_agent_source(_infer_source(output_data, log.status)) or "unknown"
        fallback_used = (
            _bool_value(
                trusted_meta.get("fallback_used"),
                _infer_fallback(output_data, log.status),
            )
            or source == "rule_fallback"
        )
    else:
        source = "unknown"
        fallback_used = log.status == "fallback"
    raw_fallback_reason = (
        _string_value(trusted_meta.get("fallback_reason"))
        or _fallback_reason(output_data)
    )
    raw_error_message = (
        log.error_message
        or _string_value(trusted_meta.get("error_message"))
        or _error_message(output_data)
    )
    fallback_reason = _normalize_fallback_reason(
        raw_fallback_reason,
        error_message=raw_error_message,
    )
    if fallback_used and not fallback_reason:
        fallback_reason = "unknown_error"
    error_message = _public_agent_error_code(
        status=log.status,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
        raw_error_message=raw_error_message,
    )
    profile_summary = _public_profile_summary(output_data.get("profile_summary"))
    profile_weak_points = _public_profile_weak_points(output_data.get("weaknesses"))
    profile_evidence_sources = _public_profile_evidence_sources(
        output_data.get("profile_evidence_sources")
    )
    # Collaboration evidence is only public when it was persisted under the
    # versioned agent contract.  A legacy/untrusted AgentLog can still report
    # an unresolved decision, but must not turn arbitrary output into apparent
    # participant opinions, votes, or arbitration evidence.
    if meta_trusted:
        scores = _public_decision_scores(output_data.get("scores"))
        disputes = _public_decision_disputes(output_data.get("disputes"))
        votes = _public_decision_votes(output_data.get("votes"))
        arbitration = _public_decision_arbitration(output_data.get("arbitration"))
        collaboration_state_output = output_data
    else:
        scores = []
        disputes = []
        votes = []
        arbitration = None
        collaboration_state_output = {"disputes": output_data.get("disputes")}
    collaboration_state = _public_decision_collaboration_state(
        collaboration_state_output,
        disputes=disputes,
    )
    has_collaboration = bool(scores or disputes or votes or arbitration)
    decision_truth = _public_decision_truth(output_data) if meta_trusted else {}
    stage_code = canonical_stage_code(
        trusted_meta.get("stage_code") or log.agent_key
    )
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": stage_code,
        "agent_key": _public_log_agent_key(log.agent_key, stage_code=stage_code),
        "agent_name": _PUBLIC_AGENT_TECHNICAL_NAMES.get(stage_code, "UnknownAgent"),
        "status": log.status,
        "summary": stage_display_name(log.agent_key),
        "source": source,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason if fallback_used else "",
        "started_at": log.started_at.isoformat() if log.started_at else "",
        "ended_at": log.ended_at.isoformat() if log.ended_at else "",
        "duration_ms": _int_value(
            trusted_meta.get("duration_ms"), _duration_ms(log)
        ),
        "input_summary": _public_agent_input_summary(log),
        "output_summary": _public_agent_output_summary(
            trusted_meta.get("output_summary")
        ),
        "error_message": error_message,
        "model_provider": _public_model_identifier(
            trusted_meta.get("model_provider")
        ),
        "model_name": _public_model_identifier(trusted_meta.get("model_name")),
        "profile_summary": profile_summary,
        "profile_weak_points": profile_weak_points,
        "profile_evidence_sources": profile_evidence_sources,
        "scores": scores,
        "disputes": disputes,
        "votes": votes,
        "arbitration": arbitration,
        "decision_status": collaboration_state["decision_status"],
        "evidence_status": collaboration_state["evidence_status"],
        "missing_fields": collaboration_state["missing_fields"],
        # 11A: 决策产物真值四维 + 协同形态 + 人类可读标签（仅版本化合同下透传，
        # 与 agent 级 execution_mode 区分命名，避免字段冲突）。
        "decision_execution_mode": decision_truth.get("decision_execution_mode", ""),
        "decision_provider_role": decision_truth.get("decision_provider_role", ""),
        "decision_data_scope": decision_truth.get("decision_data_scope", ""),
        "collaboration_mode": decision_truth.get("collaboration_mode", ""),
        "formal_gate_refs": decision_truth.get("formal_gate_refs", []),
        "truth_label": decision_truth.get("truth_label", ""),
        "collaboration_summary": (
            _public_progress_text(output_data.get("collaboration_summary"), limit=240)
            if meta_trusted and has_collaboration
            else ""
        ),
        "display_name": stage_display_name(stage_code),
        "execution_mode": _public_execution_mode(
            trusted_meta.get("execution_mode")
        ),
        "attempt_count": _int_value(trusted_meta.get("attempt_count"), 0),
        "retry_count": _int_value(trusted_meta.get("retry_count"), 0),
        "repair_count": _int_value(trusted_meta.get("repair_count"), 0),
        "partial_output": _bool_value(
            trusted_meta.get("partial_output"), False
        ),
        "partial_recovered": _bool_value(
            trusted_meta.get("partial_recovered"), False
        ),
        "output_complete": _bool_value(
            trusted_meta.get("output_complete"), False
        ),
        "origin_task_id": _positive_int(trusted_meta.get("origin_task_id")),
        "origin_source": _public_content_source(
            trusted_meta.get("origin_source")
        ),
        "origin_content_sha256": _public_sha256(
            trusted_meta.get("origin_content_sha256")
        ),
    }


def _duration_ms(log: AgentLog) -> int:
    if log.started_at is None or log.ended_at is None:
        return 0
    started_at = log.started_at
    ended_at = log.ended_at
    if (started_at.tzinfo is None) != (ended_at.tzinfo is None):
        started_at = started_at.replace(tzinfo=None)
        ended_at = ended_at.replace(tzinfo=None)
    return max(0, int((ended_at - started_at).total_seconds() * 1000))


def _infer_source(output: dict[str, Any], status: str) -> str:
    if status == "fallback":
        return "fallback"
    source = _find_string(output, "source")
    if source:
        normalized = source.strip().lower()
        if normalized in {"rule", "rules", "rule_context", "none"}:
            return "rules"
        if normalized in {"mock", "mocked", "local-simulated"}:
            return "mock"
        if normalized == "fallback":
            return "fallback"
        return "llm" if normalized == "llm" else normalized
    return ""


def _infer_fallback(output: dict[str, Any], status: str) -> bool:
    if status == "fallback":
        return True
    return _find_bool(output, "fallback") or _find_bool(output, "fallback_used") or _find_string(output, "source") == "fallback"


def _fallback_reason(output: dict[str, Any]) -> str:
    return _find_string(output, "fallback_reason")


def _normalize_fallback_reason(reason: str, *, error_message: str) -> str:
    if reason in _PUBLIC_AGENT_ERROR_CODES:
        return reason
    if error_message:
        return fallback_reason_from_exception(Exception(error_message))
    return ""


_PUBLIC_AGENT_ERROR_CODES = {
    "all_chapter_assessments_failed",
    "all_full_chapter_content_failed",
    "cancelled_by_user",
    "chapter_assessment_failed",
    "chapter_content_failed",
    "generation_cancelled",
    "generation_failed",
    "invalid_schema",
    "json_parse_failed",
    "llm_empty_response",
    "llm_invalid_json",
    "llm_timeout",
    "llm_unavailable",
    "missing_config",
    "model_repair_failed",
    "model_repairs_budget_exceeded",
    "partial_output_incomplete",
    "provider_disabled",
    "provider_requests_budget_exceeded",
    "quality_correction_failed",
    "runtime_budget_exceeded",
    "schema_validation_failed",
    "unknown_error",
}

_PUBLIC_AGENT_SOURCES = {
    "deterministic": "deterministic",
    "fallback": "rule_fallback",
    "llm": "llm",
    "mock": "mock",
    "real_llm": "llm",
    "rule": "rule_fallback",
    "rule_fallback": "rule_fallback",
    "rules": "rule_fallback",
    "seed": "seed",
    "unknown": "unknown",
}

_PUBLIC_PROGRESS_METRIC_KEYS = {
    "arbitration",
    "course_id",
    "covered_chapters",
    "derived_hands_on_guide",
    "derived_lecture_notes",
    "derived_slide_outline",
    "disputes",
    "fallback_chapters",
    "fallback_content",
    "full_chapters",
    "knowledge_insufficient",
    "knowledge_points",
    "llm_generated_content",
    "llm_success_chapters",
    "mode",
    "modules",
    "practice_guide_id",
    "quality_status",
    "retrieved_chunks",
    "review_status",
    "risk",
    "scores",
    "slides",
    "summary_chapters",
    "tests",
    "timeout_chapters",
    "total_duration_ms",
    "total_full_chapters",
    "variant",
    "votes",
}
_PUBLIC_PROGRESS_METRIC_VALUE = re.compile(r"^[A-Za-z0-9_.:/-]{0,64}$")
_PUBLIC_NUMERIC_METRIC_KEYS = {
    "course_id",
    "derived_hands_on_guide",
    "derived_lecture_notes",
    "derived_slide_outline",
    "disputes",
    "fallback_chapters",
    "fallback_content",
    "full_chapters",
    "knowledge_points",
    "llm_generated_content",
    "llm_success_chapters",
    "modules",
    "practice_guide_id",
    "retrieved_chunks",
    "scores",
    "slides",
    "summary_chapters",
    "tests",
    "timeout_chapters",
    "total_duration_ms",
    "total_full_chapters",
    "votes",
}
_PUBLIC_PROGRESS_ENUM_VALUES = {
    "arbitration": {
        "allow_with_warnings",
        "approve_learning",
        "generate_formal_course",
        "revise_before_learning",
        "revise_preview",
    },
    "mode": {"fast", "full", "project_fast"},
    "quality_status": {
        "failed",
        "not_measured",
        "passed",
        "pending",
        "preview_failed",
        "preview_ready",
        "preview_warning",
        "rejected",
        "warning",
    },
    "review_status": {
        "failed",
        "not_measured",
        "passed",
        "pending",
        "preview_failed",
        "preview_ready",
        "preview_warning",
        "rejected",
        "warning",
    },
    "risk": {"high", "low", "medium", "unknown"},
    "variant": {"formal", "personal", "preview"},
}
_PUBLIC_RUNTIME_IDENTIFIER_FORBIDDEN = re.compile(
    r"authorization|credential|exception|header|key|payload|private|prompt|"
    r"request|response|secret|token",
    re.IGNORECASE,
)


def _public_agent_error_code(
    *,
    status: str,
    fallback_used: bool,
    fallback_reason: str,
    raw_error_message: str,
) -> str:
    if status == "failed" and not fallback_used:
        return (
            raw_error_message
            if raw_error_message in _PUBLIC_AGENT_ERROR_CODES
            else "generation_failed"
        )
    if fallback_reason in _PUBLIC_AGENT_ERROR_CODES and (fallback_used or raw_error_message):
        return fallback_reason
    if raw_error_message in _PUBLIC_AGENT_ERROR_CODES:
        return raw_error_message
    if fallback_used:
        return "unknown_error"
    return ""


def _public_agent_source(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return _PUBLIC_AGENT_SOURCES.get(value.strip().lower())


def _public_execution_mode(value: Any) -> str:
    if not isinstance(value, str):
        return "deterministic"
    normalized = value.strip().lower()
    return (
        normalized
        if normalized
        in {"live", "seed_fixture", "test_double", "reused", "deterministic"}
        else "deterministic"
    )


def _public_content_source(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return (
        normalized
        if normalized
        in {"real_llm", "mixed", "rule_fallback", "seed", "mock", "unknown"}
        else None
    )


def _public_sha256(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if re.fullmatch(r"[0-9a-f]{64}", normalized) else None


def _public_agent_input_summary(log: AgentLog) -> str:
    input_data = log.input_data if isinstance(log.input_data, dict) else {}
    known_context_keys = input_data.get("known_context_keys")
    if isinstance(known_context_keys, list):
        safe_keys = [
            str(item)
            for item in known_context_keys[:8]
            if isinstance(item, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", item)
        ]
        if safe_keys:
            return f"context={','.join(safe_keys)}"
    return ""


def _public_agent_output_summary(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    metrics: list[str] = []
    for part in value.split(","):
        key, separator, raw_value = part.strip().partition("=")
        metric_value = _public_metric_value(key, raw_value.strip())
        if (
            separator
            and key in _PUBLIC_PROGRESS_METRIC_KEYS
            and metric_value is not None
        ):
            metrics.append(f"{key}={metric_value}")
    return ", ".join(metrics)[:300]


def _public_metric_value(key: str, value: str) -> str | None:
    if not _PUBLIC_PROGRESS_METRIC_VALUE.fullmatch(value):
        return None
    if key in _PUBLIC_NUMERIC_METRIC_KEYS:
        return value if re.fullmatch(r"\d+(?:\.\d+)?", value) else None
    if key == "covered_chapters":
        return value if re.fullmatch(r"\d+/\d+", value) else None
    if key == "knowledge_insufficient":
        return value if value in {"true", "false"} else None
    allowed = _PUBLIC_PROGRESS_ENUM_VALUES.get(key)
    return value if allowed is not None and value in allowed else None


def _public_progress_text(value: Any, *, limit: int) -> str:
    text = value if isinstance(value, str) else ""
    text = text.strip()
    if not text:
        return ""
    sanitized = sanitize_public_metadata({"value": text})
    if not isinstance(sanitized, dict) or not isinstance(sanitized.get("value"), str):
        return ""
    clean_text = sanitized["value"]
    return clean_text if len(clean_text) <= limit else f"{clean_text[:limit]}..."


def _public_progress_value(value: Any) -> Any:
    sanitized = sanitize_public_metadata(value)
    if isinstance(sanitized, dict):
        return {
            str(key): _public_progress_value(item)
            for key, item in sanitized.items()
        }
    if isinstance(sanitized, list):
        return [_public_progress_value(item) for item in sanitized]
    if isinstance(sanitized, str):
        return _public_progress_text(sanitized, limit=500)
    return sanitized


_PUBLIC_PROFILE_EVIDENCE_SOURCES = {
    "learner_profile",
    "learning_record",
    "practice_submission",
    "questionnaire",
    "seed",
    "test_submission",
    "user_feedback",
}
_PUBLIC_DECISION_SEVERITIES = {"low", "medium", "high"}
_PUBLIC_DECISION_VOTES = {
    "approve",
    "warning",
    "revise",
    "remediate",
    "advance",
    "hold_preview",
}
_PUBLIC_LOG_AGENT_KEYS = {
    "target_recognition",
    "diagnosis",
    "profile_diagnosis",
    "retrieval",
    "planning",
    "course_generation",
    "content_generation",
    "practice_test",
    "assessment",
    "review",
    "decision",
    "quality_correction",
    "correction",
    "completed",
    "failed",
    "cancelled",
}
_PUBLIC_AGENT_TECHNICAL_NAMES = {
    "target_recognition": "TargetRecognitionRules",
    "profile_diagnosis": "ProfileDiagnosisAgent",
    "retrieval": "MarkdownKnowledgeBase",
    "planning": "CoursePlanningAgent",
    "content_generation": "CourseContentAgent",
    "assessment": "AssessmentAgent",
    "review": "QualityAuditAgent",
    "decision": "DecisionAgent",
    "correction": "QualityCorrection",
    "completed": "GenerationFinalizer",
    "failed": "GenerationFailure",
    "cancelled": "GenerationCancellation",
}
_PUBLIC_DECISION_DIMENSIONS = {
    "assessment_coverage",
    "difficulty_alignment",
    "difficulty_readiness",
    "evidence_completeness",
    "fallback_stability",
    "hallucination_safety",
    "issue_control",
    "item_completeness",
    "knowledge_coverage",
    "knowledge_traceability",
    "profile_match",
    "resource_completeness",
    "source_traceability",
    "structure_completeness",
}
def _public_profile_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, Any] = {}
    for key in ("current_level", "recommended_difficulty"):
        text = _public_progress_text(value.get(key), limit=128)
        if text:
            result[key] = text
    for key in ("weak_points", "strong_points"):
        points = _public_profile_weak_points(value.get(key))
        if points:
            result[key] = points
    evidence_count = _public_nonnegative_number(value.get("evidence_count"))
    if evidence_count is not None:
        result["evidence_count"] = int(evidence_count)
    return result or None


def _public_profile_weak_points(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value[:12]:
        text = _public_progress_text(item, limit=160)
        if text:
            result.append(text)
    return result


def _public_profile_evidence_sources(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        item
        for item in value[:12]
        if isinstance(item, str) and item in _PUBLIC_PROFILE_EVIDENCE_SOURCES
    ]


def _public_decision_scores(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:8]:
        if not isinstance(item, dict):
            continue
        agent_key = _public_decision_agent_key(item.get("agent_key") or item.get("agent"))
        agent_name = _public_progress_text(item.get("agent_name"), limit=80)
        overall_score = _public_unit_number(item.get("overall_score"))
        rationale = _public_progress_text(item.get("rationale"), limit=240)
        if not agent_key or not agent_name or overall_score is None or not rationale:
            continue
        dimensions: dict[str, float] = {}
        raw_dimensions = item.get("dimensions")
        if isinstance(raw_dimensions, dict):
            for raw_key, raw_value in list(raw_dimensions.items())[:12]:
                key = _public_identifier(raw_key)
                score = _public_unit_number(raw_value)
                if key in _PUBLIC_DECISION_DIMENSIONS and score is not None:
                    dimensions[key] = score
        if not dimensions:
            continue
        result.append(
            {
                "agent_key": agent_key,
                "agent_name": agent_name,
                "dimensions": dimensions,
                "overall_score": overall_score,
                "rationale": rationale,
            }
        )
    return result


def _public_decision_disputes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:6]:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "").strip().lower()
        participants = _public_decision_text_list(item.get("participants"), limit=80)
        opinions: dict[str, str] = {}
        raw_opinions = item.get("opinions")
        if isinstance(raw_opinions, dict):
            for participant in participants:
                opinion = _public_progress_text(raw_opinions.get(participant), limit=240)
                if opinion:
                    opinions[participant] = opinion
        topic = _public_progress_text(item.get("topic"), limit=160)
        decision = _public_progress_text(item.get("decision"), limit=240)
        evidence = _public_decision_text_list(item.get("evidence"), limit=240)
        if not any((topic, severity, participants, opinions, decision, evidence)):
            continue
        result.append(
            {
                "topic": topic,
                "severity": severity if severity in _PUBLIC_DECISION_SEVERITIES else "",
                "participants": participants,
                "opinions": opinions,
                "decision": decision,
                "evidence": evidence,
            }
        )
    return result


def _public_decision_votes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:8]:
        if not isinstance(item, dict):
            continue
        agent_key = _public_decision_agent_key(item.get("agent_key") or item.get("agent"))
        agent_name = _public_progress_text(item.get("agent_name"), limit=80)
        vote = str(item.get("vote") or "").strip().lower()
        vote_label = _public_progress_text(item.get("vote_label"), limit=80)
        reason = _public_progress_text(item.get("reason"), limit=240)
        confidence = _public_unit_number(item.get("confidence"))
        if (
            not agent_key
            or not agent_name
            or vote not in _PUBLIC_DECISION_VOTES
            or not vote_label
            or not reason
            or confidence is None
        ):
            continue
        result.append(
            {
                "agent_key": agent_key,
                "agent_name": agent_name,
                "vote": vote,
                "vote_label": vote_label,
                "reason": reason,
                "confidence": confidence,
            }
        )
    return result


def _public_decision_arbitration(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    final_action = _public_identifier(value.get("final_action"))
    action_label = _public_progress_text(value.get("action_label"), limit=80)
    reason = _public_progress_text(value.get("reason"), limit=240)
    rule_basis = _public_decision_text_list(value.get("rule_basis"), limit=240)
    evidence = _public_decision_text_list(value.get("evidence"), limit=240)
    quality_status = _public_identifier(value.get("quality_status"))
    can_start_learning = value.get("can_start_learning")
    if (
        not final_action
        or not action_label
        or not reason
        or not rule_basis
        or not evidence
        or not quality_status
        or not isinstance(can_start_learning, bool)
    ):
        return None
    return {
        "final_action": final_action,
        "action_label": action_label,
        "reason": reason,
        "rule_basis": rule_basis,
        "evidence": evidence,
        "quality_status": quality_status,
        "can_start_learning": can_start_learning,
    }


def _public_decision_text_list(value: Any, *, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value[:12]:
        text = _public_progress_text(item, limit=limit)
        if text:
            result.append(text)
    return result


def _public_decision_collaboration_state(
    output: dict[str, Any],
    *,
    disputes: list[dict[str, Any]],
) -> dict[str, Any]:
    persisted_status = _public_identifier(output.get("decision_status"))
    persisted_missing_fields = _public_decision_missing_fields(
        output.get("missing_fields")
        if isinstance(output.get("missing_fields"), list)
        else []
    )
    raw_disputes = output.get("disputes")
    if not isinstance(raw_disputes, list) or not raw_disputes:
        if persisted_status == "unresolved":
            return {
                "decision_status": "unresolved",
                "evidence_status": "incomplete",
                "missing_fields": persisted_missing_fields or ["disputes"],
            }
        return {
            "decision_status": "not_applicable",
            "evidence_status": "complete",
            "missing_fields": [],
        }

    missing_fields: list[str] = []
    for index, dispute in enumerate(disputes):
        base = f"disputes.{index}"
        if not dispute.get("topic"):
            missing_fields.append(f"{base}.topic")
        if dispute.get("severity") not in _PUBLIC_DECISION_SEVERITIES:
            missing_fields.append(f"{base}.severity")
        participants = dispute.get("participants")
        if not isinstance(participants, list) or not participants:
            missing_fields.append(f"{base}.participants")
        opinions = dispute.get("opinions")
        if not isinstance(opinions, dict) or not opinions:
            missing_fields.append(f"{base}.opinions")
        elif isinstance(participants, list):
            for participant in participants:
                if participant not in opinions:
                    missing_fields.append(f"{base}.opinions.*")
        if not dispute.get("evidence"):
            missing_fields.append(f"{base}.evidence")
        if not dispute.get("decision"):
            missing_fields.append(f"{base}.decision")
    if not disputes:
        # An unparseable internal dispute list must not look like a clean absence
        # of disputes in the public collaboration panel.
        missing_fields.append("disputes")
    safe_missing_fields = _public_decision_missing_fields(missing_fields)
    # The persisted terminal state is authoritative when it records an
    # unresolved arbitration.  Recomputing solely from a redacted public view
    # could otherwise turn a deliberate safe-stop into a misleading "resolved"
    # result.  A supposedly complete evidence state cannot override unresolved.
    if persisted_status == "unresolved":
        return {
            "decision_status": "unresolved",
            "evidence_status": "incomplete",
            "missing_fields": persisted_missing_fields or safe_missing_fields or ["disputes"],
        }
    return {
        "decision_status": "unresolved" if safe_missing_fields else "resolved",
        "evidence_status": "incomplete" if safe_missing_fields else "complete",
        "missing_fields": safe_missing_fields,
    }


def _public_decision_missing_fields(value: list[Any]) -> list[str]:
    result: list[str] = []
    for raw in value[:20]:
        parts = str(raw or "").split(".")
        safe_parts: list[str] = []
        for part in parts:
            token = part.strip()
            if token.isdigit() or token == "*":
                safe_parts.append("*")
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", token):
                safe_parts.append(token)
            elif token:
                safe_parts.append("*")
        field_path = ".".join(safe_parts[:12])
        if field_path and field_path not in result:
            result.append(field_path)
    return result


def _public_decision_truth(output_data: Mapping[str, Any]) -> dict[str, Any]:
    """11A: 决策产物的真值四维 + 协同形态 + 人类可读标签（白名单透传）。

    仅透传字符串/字符串列表白名单值，不暴露内部 hash、Prompt 或敏感字段；
    与 agent 级 execution_mode（_public_execution_mode）区分命名。
    """
    return {
        "decision_execution_mode": _string_value(output_data.get("execution_mode")),
        "decision_provider_role": _string_value(output_data.get("provider_role")),
        "decision_data_scope": _string_value(output_data.get("data_scope")),
        "collaboration_mode": _string_value(output_data.get("collaboration_mode")),
        "formal_gate_refs": [
            item
            for item in (output_data.get("formal_gate_refs") or [])
            if isinstance(item, str)
        ],
        "truth_label": _string_value(output_data.get("truth_label")),
    }


def _public_log_agent_key(value: Any, *, stage_code: str) -> str:
    if isinstance(value, str) and value in _PUBLIC_LOG_AGENT_KEYS:
        return value
    return stage_code


def _public_decision_agent_key(value: Any) -> str:
    if not isinstance(value, str) or value not in _PUBLIC_LOG_AGENT_KEYS:
        return ""
    stage_code = canonical_stage_code(value)
    return value if stage_code in _PUBLIC_AGENT_TECHNICAL_NAMES else ""


def _public_identifier(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().lower()
    return text if re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", text) else ""


def _public_model_identifier(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    sanitized = sanitize_public_metadata({"value": text})
    if not isinstance(sanitized, dict) or sanitized.get("value") != text:
        return ""
    if "://" in text:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", text):
        return ""
    return "" if _PUBLIC_RUNTIME_IDENTIFIER_FORBIDDEN.search(text) else text


def _public_nonnegative_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _public_unit_number(value: Any) -> float | None:
    number = _public_nonnegative_number(value)
    return number if number is not None and number <= 1 else None


def _error_message(output: dict[str, Any]) -> str:
    return _find_string(output, "error_message")


def _find_string(value: Any, key: str) -> str:
    if isinstance(value, dict):
        raw = value.get(key)
        if isinstance(raw, str) and raw:
            return raw
        for item_key, item_value in value.items():
            if item_key == "_agent_meta":
                continue
            found = _find_string(item_value, key)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = _find_string(item, key)
            if found:
                return found
    return ""


def _find_bool(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        raw = value.get(key)
        if isinstance(raw, bool):
            return raw
        for item_key, item_value in value.items():
            if item_key == "_agent_meta":
                continue
            if _find_bool(item_value, key):
                return True
    if isinstance(value, list):
        return any(_find_bool(item, key) for item in value)
    return False


def _string_value(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _bool_value(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _int_value(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return max(0, default)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return max(0, default)


def _decimal_to_float(value: Decimal | None) -> float:
    return 0.0 if value is None else float(value)


def _strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks)


def _has_llm_config(settings: Any) -> bool:
    return bool(settings.llm_enabled and settings.llm_base_url and settings.llm_model)


def _local_generation_chat_response(
    *,
    message: str,
    history: list[dict[str, Any]],
    fallback_reason: str,
) -> dict[str, Any]:
    return {
        "reply": _build_local_demo_reply(message=message, history=history),
        "model": LOCAL_DEMO_LLM_MODEL,
        "provider": LOCAL_DEMO_LLM_PROVIDER,
        "simulated": True,
        "fallback_reason": fallback_reason,
    }


def _build_local_demo_reply(*, message: str, history: list[dict[str, Any]]) -> str:
    normalized_message = message.lower()
    latest_context = _latest_user_context(history)

    if _mentions_any(normalized_message, ["实操", "项目", "练习", "实践", "practice", "project"]):
        action = "我会把课程调整为项目实操导向：每章保留必要概念说明，并增加可交付的小练习、验收标准和常见错误提示。"
    elif _mentions_any(normalized_message, ["难度", "基础", "进阶", "简单", "difficulty", "beginner"]):
        action = "我会重新校准课程难度：先补齐基础概念，再逐步过渡到综合案例，避免一开始就进入过重的工程细节。"
    elif _mentions_any(normalized_message, ["测试", "测评", "题", "quiz", "test"]):
        action = "我会增强测评设计：加入基础理解题、场景分析题和实操检查点，用来判断是否真正掌握关键知识点。"
    elif _mentions_any(normalized_message, ["时间", "时长", "节奏", "duration", "schedule"]):
        action = "我会按学习时长重新压缩章节节奏：优先保留核心路径，把扩展阅读和高阶任务放到选学部分。"
    else:
        action = "我会把你的反馈转成课程调整建议，优先影响章节顺序、案例选择、练习任务和测评方式。"

    context_hint = (
        f"我也会结合前面的目标「{_short_text(latest_context, 36)}」保持课程方向一致。"
        if latest_context
        else "如果你愿意，也可以继续告诉我希望偏理论、偏项目，还是偏面试/测评。"
    )
    return f"{action}{context_hint}（当前为本地模拟大模型回复，配置真实 LLM 后会自动切换为真实调用。）"


def _latest_user_context(history: list[dict[str, Any]]) -> str:
    for item in reversed(history):
        role = str(item.get("role") or "").strip()
        content = str(item.get("content") or "").strip()
        if role == "user" and content:
            return content
    return ""


def _mentions_any(text: str, keywords: list[str]) -> bool:
    return any(keyword in text for keyword in keywords)


def _short_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}..."


def _normalize_chat_history(history: list[dict[str, Any]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in history[-20:]:
        raw_role = str(item.get("role") or "").strip()
        content = str(item.get("content") or "").strip()
        if not raw_role or not content:
            continue

        role = "assistant" if raw_role == "ai" else raw_role
        if role not in {"user", "assistant", "system"}:
            continue
        normalized.append({"role": role, "content": content})
    return normalized
