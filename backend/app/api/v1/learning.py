from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.exceptions import AppException
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.learning_service import get_learning_records
from app.services.learning_service import get_learning_report
from app.services.learning_service import get_next_recommendation
from app.services.learning_service import submit_feedback
from app.services.learning_service import submit_practice
from app.services.learning_service import submit_test_answers
from app.services.learning_decision_service import (
    apply_recommendation_action,
    get_recommendation,
    list_decision_events,
    list_recommendations,
    list_weak_points,
)
from app.services.mastery_projection_service import get_mastery_read
from app.services.review_scheduler_service import (
    create_or_resume_review_session,
    get_review_logs,
    get_review_queue,
    reveal_review_hint,
    submit_review_attempt,
)
from app.services.learning_memory_service import (
    correct_memory_fact,
    forget_all_learning_memory,
    get_memory_read,
    record_memory_consent,
    withdraw_memory_fact,
)
from app.schemas.learning_memory import (
    ForgetLearningMemoryRequest,
    MemoryActionResponse,
    MemoryConsentActionResponse,
    MemoryConsentRequest,
    MemoryFactActionRequest,
    MemoryReadResponse,
)
from app.schemas.review import (
    ReviewAttemptRead,
    ReviewAttemptRequest,
    ReviewHintRead,
    ReviewLogResponse,
    ReviewQueueResponse,
    ReviewSessionCreateRequest,
    ReviewSessionRead,
)
from app.services.user_learning_content_service import (
    create_note,
    delete_note,
    get_note,
    list_notes,
    list_wrong_answers,
    update_note,
    update_wrong_answer,
)
from app.schemas.task7 import RecommendationUserAction

router = APIRouter(prefix="/learning", tags=["learning"])

PracticeCompletionStatus = Literal["not_started", "in_progress", "completed"]
DifficultyFeedback = Literal["too_easy", "suitable", "too_hard"]


class TestSubmissionAnswer(BaseModel):
    item_id: int = Field(..., ge=1)
    answer: str = Field(..., min_length=1, max_length=2000)


class SubmitTestRequest(BaseModel):
    course_id: int = Field(..., ge=1)
    answers: list[TestSubmissionAnswer] = Field(..., min_length=1)


class SubmitPracticeRequest(BaseModel):
    course_id: int = Field(..., ge=1)
    practice_guide_id: int = Field(..., ge=1)
    completion_status: PracticeCompletionStatus
    submission_text: str | None = Field(default=None, max_length=5000)


class SubmitFeedbackRequest(BaseModel):
    course_id: int = Field(..., ge=1)
    difficulty_feedback: DifficultyFeedback
    content_rating: int = Field(..., ge=1, le=5)
    usefulness_rating: int = Field(..., ge=1, le=5)
    feedback_text: str | None = Field(default=None, max_length=5000)


class Task7RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _require_idempotency_key(
    *,
    header_value: str | None,
    payload_value: str | None,
) -> str:
    """Keep mutation replay behavior explicit instead of guessing from content.

    An attempt body may contain learner input, so it is deliberately never used
    as an implicit idempotency key.
    """

    value = (header_value or payload_value or "").strip()
    if len(value) < 8 or len(value) > 128:
        raise AppException(
            code=422,
            message="Idempotency-Key 或 client_request_id 为必填项",
            error={"error_code": "idempotency_key_required"},
        )
    return value


def _require_timezone_aware_as_of(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise AppException(
            code=422,
            message="as_of 必须包含时区偏移；服务端会以 UTC 计算",
            error={"error_code": "as_of_timezone_required"},
        )
    return value


class CreateLearningNoteRequest(Task7RequestModel):
    course_id: int = Field(ge=1)
    chapter_id: str | None = Field(default=None, max_length=128)
    slide_no: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=160)
    content_markdown: str = Field(min_length=1, max_length=20000)

    @field_validator("title", "content_markdown")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("field cannot be blank")
        return value

    @field_validator("chapter_id")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None


class UpdateLearningNoteRequest(Task7RequestModel):
    course_id: int | None = Field(default=None, ge=1)
    chapter_id: str | None = Field(default=None, max_length=128)
    slide_no: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    content_markdown: str | None = Field(default=None, min_length=1, max_length=20000)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        if "course_id" in self.model_fields_set and self.course_id is None:
            raise ValueError("course_id cannot be null")
        return self

    @field_validator("title", "content_markdown")
    @classmethod
    def strip_required_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("field cannot be blank")
        return value

    @field_validator("chapter_id")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None


class UpdateWrongAnswerRequest(Task7RequestModel):
    status: Literal["unreviewed", "reviewing", "mastered"] | None = None
    user_note: str | None = Field(default=None, max_length=5000)
    expected_updated_at: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def require_change(self):
        if not ({"status", "user_note"} & self.model_fields_set):
            raise ValueError("status or user_note is required")
        return self


@router.get("/mastery")
async def read_learning_mastery(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    data_scope: Literal["formal", "demo"] = Query(default="formal"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    """Return the scope-explicit Stage 7 mastery read model.

    The endpoint intentionally has no ``test`` selector and never substitutes
    Demo data when formal evidence is unavailable.
    """

    return success_response(
        data=get_mastery_read(
            db,
            user_id=current_user.id,
            course_id=course_id,
            data_scope=data_scope,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/reviews")
async def read_review_queue(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    data_scope: Literal["formal", "demo"] = Query(default="formal"),
    status: Literal["due", "overdue", "upcoming", "blocked"] | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    """Return the server-derived FSRS queue; no client scheduler is trusted."""

    queue = get_review_queue(
        db,
        user_id=current_user.id,
        course_id=course_id,
        data_scope=data_scope,
        status=status,
        as_of=_require_timezone_aware_as_of(as_of),
    )
    # The first queue read can materialise a deterministic card/projection.
    # Commit before returning its identifier, otherwise get_db() closes and
    # rolls back the card a subsequent session request needs to resolve.
    db.commit()
    return success_response(
        data=ReviewQueueResponse.model_validate(queue).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.post("/reviews/{card_id}/sessions")
async def create_review_session(
    card_id: int,
    payload: ReviewSessionCreateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    key = _require_idempotency_key(
        header_value=idempotency_key,
        payload_value=payload.client_request_id,
    )
    result = create_or_resume_review_session(
        db,
        user_id=current_user.id,
        card_id=card_id,
        idempotency_key=key,
    )
    db.commit()
    return success_response(
        data=ReviewSessionRead.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.post("/review-sessions/{session_id}/hint")
async def reveal_hint_for_review_session(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = reveal_review_hint(db, user_id=current_user.id, session_id=session_id)
    db.commit()
    return success_response(
        data=ReviewHintRead.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.post("/review-sessions/{session_id}/attempts")
async def submit_attempt_for_review_session(
    session_id: int,
    payload: ReviewAttemptRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    key = _require_idempotency_key(
        header_value=idempotency_key,
        payload_value=payload.client_request_id,
    )
    result = submit_review_attempt(
        db,
        user_id=current_user.id,
        session_id=session_id,
        answer=(payload.answer or "").strip(),
        give_up=payload.give_up,
        easy=payload.easy,
        idempotency_key=key,
    )
    db.commit()
    return success_response(
        data=ReviewAttemptRead.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.get("/reviews/{card_id}/logs")
async def read_review_card_logs(
    card_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=ReviewLogResponse.model_validate(
            get_review_logs(db, user_id=current_user.id, card_id=card_id)
        ).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.get("/memory")
async def read_learning_memory(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    data_scope: Literal["formal", "demo"] = Query(default="formal"),
    layer: Literal["L2", "L3"] | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=MemoryReadResponse.model_validate(
            get_memory_read(
                db,
                user_id=current_user.id,
                course_id=course_id,
                data_scope=data_scope,
                layer=layer,
                as_of=_require_timezone_aware_as_of(as_of),
            )
        ).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.put("/memory/consents/{purpose}")
async def set_learning_memory_consent(
    purpose: Literal["scene_learning_memory", "cross_scene_personalization"],
    payload: MemoryConsentRequest,
    request: Request,
    data_scope: Literal["formal", "demo"] = Query(default="formal"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    key = _require_idempotency_key(
        header_value=idempotency_key,
        payload_value=payload.client_request_id,
    )
    result = record_memory_consent(
        db,
        user_id=current_user.id,
        data_scope=data_scope,
        purpose=purpose,
        decision="granted" if payload.action == "grant" else "withdrawn",
        stable_event_key=f"memory-consent:{purpose}:{key}",
    )
    db.commit()
    return success_response(
        data=MemoryConsentActionResponse.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.post("/memory/facts/{fact_id}/actions")
async def act_on_learning_memory_fact(
    fact_id: int,
    payload: MemoryFactActionRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    key = _require_idempotency_key(
        header_value=idempotency_key,
        payload_value=payload.client_request_id,
    )
    if payload.action == "correct":
        result = correct_memory_fact(
            db,
            user_id=current_user.id,
            fact_id=fact_id,
            value_code=(payload.value or "").strip(),
            stable_event_key=f"memory-fact-correct:{fact_id}:{key}",
            allow_test_scope=False,
        )
    else:
        result = withdraw_memory_fact(
            db,
            user_id=current_user.id,
            fact_id=fact_id,
            stable_event_key=f"memory-fact-withdraw:{fact_id}:{key}",
            allow_test_scope=False,
        )
    db.commit()
    return success_response(
        data=MemoryActionResponse.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.post("/memory/actions")
async def act_on_learning_memory(
    payload: ForgetLearningMemoryRequest,
    request: Request,
    data_scope: Literal["formal", "demo"] = Query(default="formal"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    key = _require_idempotency_key(
        header_value=idempotency_key,
        payload_value=payload.client_request_id,
    )
    result = forget_all_learning_memory(
        db,
        user_id=current_user.id,
        data_scope=data_scope,
        stable_event_key=f"memory-forget-all:{key}",
    )
    db.commit()
    return success_response(
        data=MemoryActionResponse.model_validate(result).model_dump(mode="json"),
        trace_id=request.state.trace_id,
    )


@router.get("/records")
async def list_learning_records(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_learning_records(
            db,
            user_id=current_user.id,
            course_id=course_id,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/test-submissions")
async def submit_course_test(
    payload: SubmitTestRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = submit_test_answers(
        db,
        user_id=current_user.id,
        course_id=payload.course_id,
        answers=[answer.model_dump() for answer in payload.answers],
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/practice-submissions")
async def submit_course_practice(
    payload: SubmitPracticeRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    submit_practice(
        db,
        user_id=current_user.id,
        course_id=payload.course_id,
        practice_guide_id=payload.practice_guide_id,
        completion_status=payload.completion_status,
        submission_text=payload.submission_text,
    )
    return success_response(data={}, trace_id=request.state.trace_id)


@router.post("/feedback")
async def submit_course_feedback(
    payload: SubmitFeedbackRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = submit_feedback(
        db,
        user_id=current_user.id,
        course_id=payload.course_id,
        difficulty_feedback=payload.difficulty_feedback,
        content_rating=payload.content_rating,
        usefulness_rating=payload.usefulness_rating,
        feedback_text=payload.feedback_text,
    )
    return success_response(
        data={"decision_receipt": result},
        trace_id=request.state.trace_id,
    )


@router.get("/notes")
async def list_learning_notes(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    chapter_id: str | None = Query(default=None, max_length=128),
    slide_no: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=list_notes(
            db,
            user_id=current_user.id,
            course_id=course_id,
            chapter_id=chapter_id,
            slide_no=slide_no,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/notes")
async def create_learning_note(
    payload: CreateLearningNoteRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=create_note(db, user_id=current_user.id, **payload.model_dump()),
        trace_id=request.state.trace_id,
    )


@router.get("/notes/{note_id}")
async def read_learning_note(
    note_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_note(db, user_id=current_user.id, note_id=note_id),
        trace_id=request.state.trace_id,
    )


@router.patch("/notes/{note_id}")
async def patch_learning_note(
    note_id: int,
    payload: UpdateLearningNoteRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=update_note(
            db,
            user_id=current_user.id,
            note_id=note_id,
            values=payload.model_dump(exclude_unset=True),
        ),
        trace_id=request.state.trace_id,
    )


@router.delete("/notes/{note_id}")
async def remove_learning_note(
    note_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    delete_note(db, user_id=current_user.id, note_id=note_id)
    return success_response(data={}, trace_id=request.state.trace_id)


@router.get("/wrong-answers")
async def list_learning_wrong_answers(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    knowledge_tag: str | None = Query(default=None, max_length=128),
    status: Literal["unreviewed", "reviewing", "mastered"] | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=list_wrong_answers(
            db,
            user_id=current_user.id,
            course_id=course_id,
            knowledge_tag=knowledge_tag,
            status=status,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.patch("/wrong-answers/{submission_id}/{item_id}")
async def patch_learning_wrong_answer(
    submission_id: int,
    item_id: str,
    payload: UpdateWrongAnswerRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=update_wrong_answer(
            db,
            user_id=current_user.id,
            submission_id=submission_id,
            item_id=item_id,
            status=payload.status,
            user_note=payload.user_note,
            update_user_note="user_note" in payload.model_fields_set,
            expected_updated_at=payload.expected_updated_at,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/next-recommendation")
async def read_next_recommendation(
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_next_recommendation(db, user_id=current_user.id),
        trace_id=request.state.trace_id,
    )


@router.get("/recommendations")
async def list_dynamic_recommendations(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    status: Literal[
        "pending", "accepted", "ignored", "snoozed", "completed", "withdrawn"
    ]
    | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=list_recommendations(
            db,
            user_id=current_user.id,
            course_id=course_id,
            status=status,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/weak-points")
async def list_dynamic_weak_points(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    status: Literal["observed", "active", "resolved"] | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=list_weak_points(
            db,
            user_id=current_user.id,
            course_id=course_id,
            status=status,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/decision-events")
async def list_dynamic_decision_events(
    request: Request,
    course_id: int | None = Query(default=None, ge=1),
    recommendation_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=list_decision_events(
            db,
            user_id=current_user.id,
            course_id=course_id,
            recommendation_id=recommendation_id,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/recommendations/{recommendation_id}")
async def read_dynamic_recommendation(
    recommendation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_recommendation(
            db,
            user_id=current_user.id,
            recommendation_id=recommendation_id,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/recommendations/{recommendation_id}/actions")
async def act_on_dynamic_recommendation(
    recommendation_id: int,
    payload: RecommendationUserAction,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = apply_recommendation_action(
        db,
        user_id=current_user.id,
        recommendation_id=recommendation_id,
        action=payload,
    )
    db.commit()
    return success_response(data=result, trace_id=request.state.trace_id)


@router.get("/report")
async def read_learning_report(
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_learning_report(db, user_id=current_user.id),
        trace_id=request.state.trace_id,
    )
