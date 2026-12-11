from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.exceptions import AppException
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.schemas.generation_source import (
    GenerationFailurePublicV1,
    GenerationSourceSummary,
    StageCode,
)
from app.services.generation_service import cancel_generation_task
from app.services.generation_service import chat_with_generation_agent
from app.services.generation_service import create_generation_task
from app.services.generation_service import get_generation_agent_progress
from app.services.generation_service import get_generation_task_live_preview
from app.services.generation_service import get_generation_task
from app.services.generation_service import get_generation_task_events
from app.services.generation_service import get_generation_task_result
from app.services.generation_service import resume_generation_task
from app.services.generation_service import run_generation_task
from app.services.generation_runtime import wake_generation_worker

router = APIRouter(prefix="/generation", tags=["generation"])


class GenerationOptions(BaseModel):
    need_courseware: bool = True
    need_practice_guide: bool = True
    need_test_items: bool = True
    need_learning_path: bool = True
    need_review_report: bool = True
    generation_mode: Literal["project_fast", "full", "fast"] | None = None
    course_variant: Literal["preview", "personal", "formal"] | None = None
    source_preview_course_id: int | None = Field(default=None, ge=1)


class CreateGenerationTaskRequest(BaseModel):
    learning_goal_id: int = Field(..., ge=1)
    generation_options: GenerationOptions = Field(default_factory=GenerationOptions)


class GenerationChatMessage(BaseModel):
    role: Literal["user", "assistant", "ai", "system"]
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("content cannot be blank")
        return stripped


class GenerationChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[GenerationChatMessage] = Field(default_factory=list, max_length=20)

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("message cannot be blank")
        return stripped


class GenerationKnowledgeGapSummary(BaseModel):
    """Residual high-risk / knowledge-insufficient summary for partial delivery.

    blocks_learning=true only when there is no delivered content and the task
    is a genuine blocked/insufficient state; false when passed pages are
    delivered normally and the remaining gap is marked without blocking.
    """

    blocks_learning: bool
    searched_topics: list[str] = Field(default_factory=list)
    supported_topics: list[str] = Field(default_factory=list)
    missing_topics: list[str] = Field(default_factory=list)
    retrieved_evidence_count: int = 0


class GenerationTaskPublicV1(BaseModel):
    """Public polling contract; detailed diagnostics stay in audit logs only."""

    task_id: int
    status: Literal["created", "running", "completed", "failed", "cancelled"]
    current_stage: StageCode
    progress: float
    created_at: str
    updated_at: str
    generation_mode: str | None = None
    course_variant: str | None = None
    is_preview: bool | None = None
    source_preview_course_id: int | None = None
    formal_course_id: int | None = None
    can_generate_full: bool | None = None
    early_publish_course_id: int | None = None
    generation_source: GenerationSourceSummary
    failure: GenerationFailurePublicV1 | None = None
    knowledge_gap: GenerationKnowledgeGapSummary | None = None
    runtime: "GenerationRuntimePublicV1"


class GenerationRuntimeCheckpointPublicV1(BaseModel):
    stage_code: str
    sequence: int
    content_hash: str
    created_at: str


class GenerationRuntimeBudgetCounterPublicV1(BaseModel):
    used: int
    limit: int


class GenerationRuntimeBudgetPublicV1(BaseModel):
    provider_requests: GenerationRuntimeBudgetCounterPublicV1
    model_repairs: GenerationRuntimeBudgetCounterPublicV1


class GenerationRuntimePublicV1(BaseModel):
    contract_version: Literal["generation.runtime.v1"]
    lifecycle: Literal["queued", "running", "recovering", "terminal"]
    checkpoint: GenerationRuntimeCheckpointPublicV1 | None = None
    attempt_count: int
    recovery_count: int
    heartbeat_at: str | None = None
    deadline_at: str | None = None
    budget: GenerationRuntimeBudgetPublicV1
    can_cancel: bool
    can_resume: bool


class GenerationTaskEventPublicV1(BaseModel):
    event_id: int
    event_type: str
    stage_code: str | None = None
    reason_code: str | None = None
    metadata: dict[str, Any]
    created_at: str


class GenerationTaskEventsPublicV1(BaseModel):
    task_id: int
    events: list[GenerationTaskEventPublicV1]
    next_after_event_id: int
    has_more: bool


class GenerationTaskEventsEnvelopeV1(BaseModel):
    code: int
    message: str
    data: GenerationTaskEventsPublicV1
    trace_id: str | None = None


class GenerationTaskEnvelopeV1(BaseModel):
    code: int
    message: str
    data: GenerationTaskPublicV1
    trace_id: str | None = None


@router.post("/tasks")
async def create_task(
    payload: CreateGenerationTaskRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
    ),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    generation_mode = payload.generation_options.generation_mode
    course_variant = payload.generation_options.course_variant
    source_preview_course_id = payload.generation_options.source_preview_course_id
    is_direct_personal_generation = (
        generation_mode == "full"
        and course_variant == "personal"
        and source_preview_course_id is None
    )
    if course_variant == "personal" and not is_direct_personal_generation:
        raise AppException(
            code=400,
            message="personal_generation_contract_invalid",
            error={
                "reason_code": "personal_generation_requires_full_mode",
                "user_message": "个人学习课程需要使用完整生成模式。",
            },
        )
    if (
        course_variant == "formal"
        or source_preview_course_id is not None
        or (generation_mode == "full" and not is_direct_personal_generation)
    ):
        raise AppException(
            code=409,
            message="formal_generation_requires_authorized_session",
            error={
                "reason_code": "formal_session_required",
                "user_message": "正式课程生成需要受控授权，普通用户不能直接创建正式任务。",
            },
        )
    result = create_generation_task(
        db,
        user_id=current_user.id,
        learning_goal_id=payload.learning_goal_id,
        generation_options=payload.generation_options.model_dump(),
        idempotency_key=idempotency_key,
    )
    _dispatch_runtime_task(
        request=request,
        background_tasks=background_tasks,
        db=db,
        task_id=result["task_id"],
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/chat")
async def chat(
    payload: GenerationChatRequest,
    request: Request,
    current_user: UserAccount = Depends(require_user),
):
    result = await chat_with_generation_agent(
        user_id=current_user.id,
        message=payload.message,
        history=[item.model_dump() for item in payload.history],
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.get("/tasks/{task_id}", response_model=GenerationTaskEnvelopeV1)
async def read_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_generation_task(db, user_id=current_user.id, task_id=task_id),
        trace_id=request.state.trace_id,
    )


@router.get("/tasks/{task_id}/agent-progress")
async def read_agent_progress(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_generation_agent_progress(
            db,
            user_id=current_user.id,
            task_id=task_id,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/tasks/{task_id}/live-preview")
async def read_task_live_preview(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    """Phase 1.4: first-pages snapshot for immersive learning while later
    generation stages are still running."""
    return success_response(
        data=get_generation_task_live_preview(
            db,
            user_id=current_user.id,
            task_id=task_id,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/tasks/{task_id}/result")
async def read_task_result(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_generation_task_result(db, user_id=current_user.id, task_id=task_id),
        trace_id=request.state.trace_id,
    )


@router.get(
    "/tasks/{task_id}/events",
    response_model=GenerationTaskEventsEnvelopeV1,
)
async def read_task_events(
    task_id: int,
    request: Request,
    after_event_id: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_generation_task_events(
            db,
            user_id=current_user.id,
            task_id=task_id,
            after_event_id=after_event_id,
            limit=limit,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/tasks/{task_id}/resume", response_model=GenerationTaskEnvelopeV1)
async def resume_task(
    task_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = resume_generation_task(
        db,
        user_id=current_user.id,
        task_id=task_id,
    )
    _dispatch_runtime_task(
        request=request,
        background_tasks=background_tasks,
        db=db,
        task_id=task_id,
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/tasks/{task_id}/cancel", response_model=GenerationTaskEnvelopeV1)
async def cancel_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=cancel_generation_task(db, user_id=current_user.id, task_id=task_id),
        trace_id=request.state.trace_id,
    )


def _dispatch_runtime_task(
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session,
    task_id: int,
) -> None:
    if wake_generation_worker():
        return
    if not bool(
        getattr(
            request.app.state,
            "generation_worker_lifespan_initialized",
            False,
        )
    ):
        # Compatibility for unit tests and embedded ASGI clients that do not
        # enter the application lifespan. Production dispatch is owned by the
        # persistent worker, including its explicitly disabled state.
        background_tasks.add_task(run_generation_task, db, task_id)
