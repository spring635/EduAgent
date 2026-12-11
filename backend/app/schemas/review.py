"""Strict public contracts for the Stage 8 FSRS review API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.review import (
    REVIEW_ALGORITHM_VERSION,
    REVIEW_DEFAULT_PARAMETER_KEY,
    REVIEW_QUEUE_CONTRACT_VERSION,
)


ReviewDataScope = Literal["formal", "demo", "test"]
PublicReviewDataScope = Literal["formal", "demo"]
ReviewQueueStatus = Literal["overdue", "due", "upcoming", "blocked"]
ReviewRating = Literal["Again", "Hard", "Good", "Easy"]
ReviewSessionStatus = Literal["open", "completed", "expired", "abandoned"]


class FrozenReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReviewSessionCreateRequest(FrozenReviewModel):
    """The server accepts either this request id or the Idempotency-Key header."""

    client_request_id: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("client_request_id")
    @classmethod
    def non_blank_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("client_request_id cannot be blank")
        return value


class ReviewAttemptRequest(FrozenReviewModel):
    """Raw answer is accepted transiently and never returned or written to logs."""

    answer: str | None = Field(default=None, min_length=1, max_length=2000)
    give_up: bool = False
    easy: bool = False
    client_request_id: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("answer", "client_request_id")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("field cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_attempt_shape(self):
        if not self.give_up and self.answer is None:
            raise ValueError("answer is required unless give_up is true")
        if self.give_up and self.easy:
            raise ValueError("easy cannot be selected when giving up")
        return self


class ReviewParameterRead(FrozenReviewModel):
    parameter_key: Literal["fsrs-6-default-unoptimized-v1"] = REVIEW_DEFAULT_PARAMETER_KEY
    algorithm_version: Literal["fsrs-6/py-fsrs-6.3.1"] = REVIEW_ALGORITHM_VERSION
    desired_retention: float = Field(ge=0, le=1)
    learning_steps_seconds: tuple[int, ...]
    relearning_steps_seconds: tuple[int, ...]
    enable_fuzzing: Literal[False] = False
    timezone_name: Literal["UTC"] = "UTC"
    optimization_status: Literal["default_unoptimized"] = "default_unoptimized"


class ReviewQueueItem(FrozenReviewModel):
    card_id: int = Field(ge=1)
    course_id: int = Field(ge=1)
    knowledge_point_key: str = Field(min_length=1)
    knowledge_point_label: str = Field(min_length=1)
    state: ReviewQueueStatus
    fsrs_state: Literal["Learning", "Review", "Relearning"]
    difficulty: float | None = None
    stability: float | None = None
    retrievability: float | None = Field(default=None, ge=0, le=1)
    next_due_at: datetime
    last_reviewed_at: datetime | None = None
    source_status: Literal["eligible", "blocked"]
    source_reason_code: str
    default_parameter_set: bool = True


class ReviewQueueSummary(FrozenReviewModel):
    overdue: int = Field(ge=0)
    due: int = Field(ge=0)
    upcoming: int = Field(ge=0)
    blocked: int = Field(ge=0)


class ReviewQueueResponse(FrozenReviewModel):
    contract_version: Literal["review.queue.v1"] = REVIEW_QUEUE_CONTRACT_VERSION
    data_scope: PublicReviewDataScope
    as_of: datetime
    timezone_name: Literal["UTC"] = "UTC"
    parameter_set: ReviewParameterRead
    summary: ReviewQueueSummary
    items: tuple[ReviewQueueItem, ...]


class ReviewPrompt(FrozenReviewModel):
    question: str = Field(min_length=1)
    options: tuple[dict[str, object], ...] = ()
    knowledge_point_label: str = Field(min_length=1)
    grading_mode: Literal["automatic_exact", "option_match"]


class ReviewSessionRead(FrozenReviewModel):
    session_id: int = Field(ge=1)
    card_id: int = Field(ge=1)
    data_scope: PublicReviewDataScope
    status: ReviewSessionStatus
    opened_at: datetime
    expires_at: datetime
    attempt_count: int = Field(ge=0, le=2)
    hint_used: bool
    prompt: ReviewPrompt


class ReviewHintRead(FrozenReviewModel):
    session_id: int = Field(ge=1)
    hint_used: Literal[True] = True
    explanation: str | None = None
    remaining_attempts: int = Field(ge=0, le=2)


class ReviewAttemptRead(FrozenReviewModel):
    session_id: int = Field(ge=1)
    status: ReviewSessionStatus
    accepted: bool
    is_correct: bool | None = None
    attempt_count: int = Field(ge=0, le=2)
    retry_available: bool
    rating: ReviewRating | None = None
    rating_reason_code: str
    qualification_status: Literal["eligible", "observation_only"] | None = None
    next_due_at: datetime | None = None
    source_reason_code: str | None = None


class ReviewLogRead(FrozenReviewModel):
    log_id: int = Field(ge=1)
    reviewed_at: datetime
    rating: ReviewRating | None = None
    rating_reason_code: str
    qualification_status: Literal["eligible", "observation_only"]
    hint_used: bool
    attempt_count: int = Field(ge=0, le=2)
    retrievability_at_review: float | None = Field(default=None, ge=0, le=1)
    prior_due_at: datetime | None = None
    resulting_due_at: datetime | None = None


class ReviewLogResponse(FrozenReviewModel):
    contract_version: Literal["review.log.v1"] = "review.log.v1"
    card_id: int = Field(ge=1)
    data_scope: PublicReviewDataScope
    logs: tuple[ReviewLogRead, ...]
