from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.generation_source import ContentSource, ExecutionMode, ProfileSource
from app.schemas.task7 import (
    FrozenTask7Model,
    TutorAnswerBlock,
    TutorCitationPublic,
    TutorKnowledgeStatus,
    TutorMessageStatus,
    TutorSafeUsage,
    TutorSuggestedAction,
)


class CreateTutorMessage(FrozenTask7Model):
    session_id: int | None = Field(default=None, ge=1)
    question: str = Field(min_length=1, max_length=2000)
    chapter_id: str | None = Field(default=None, min_length=1, max_length=128)
    slide_no: int | None = Field(default=None, ge=1)
    slide_id: str | None = Field(default=None, min_length=1, max_length=128)
    retry_of_message_id: int | None = Field(default=None, ge=1)
    client_request_id: str = Field(min_length=1, max_length=128)


class TutorAnswerPublic(FrozenTask7Model):
    contract_version: str
    answer: str
    answer_blocks: tuple[TutorAnswerBlock, ...]
    answer_type: str
    learner_segment: str
    course_id: int
    chapter_id: str | None
    slide_no: int | None
    knowledge_status: TutorKnowledgeStatus
    citations: tuple[TutorCitationPublic, ...]
    missing_points: tuple[str, ...]
    suggested_actions: tuple[TutorSuggestedAction, ...]
    source: ContentSource
    course_source: ContentSource
    course_seed_family: str | None
    course_seed_key: str | None
    course_seed_version: str | None
    profile_source: ProfileSource
    profile_seed_family: str | None
    profile_seed_key: str | None
    profile_seed_version: str | None
    seed_notice: str | None
    fallback_used: bool
    retrieval_strategy: str
    retrieval_fallback_used: bool
    retrieval_hybrid_success: bool
    retrieval_safety_reason_code: str
    execution_mode: ExecutionMode
    error_code: str | None
    safe_usage: TutorSafeUsage


class TutorMessagePublic(FrozenTask7Model):
    id: int
    session_id: int
    sequence_no: int
    role: str
    status: TutorMessageStatus
    content: str | None
    answer: TutorAnswerPublic | None
    source: ContentSource
    course_source: ContentSource
    profile_source: ProfileSource
    fallback_used: bool
    execution_mode: ExecutionMode
    error_code: str | None
    safe_usage: TutorSafeUsage | None
    created_at: datetime


class TutorSessionPublic(FrozenTask7Model):
    id: int
    course_id: int
    title: str
    status: str
    message_count: int
    last_message_at: datetime
    created_at: datetime
    updated_at: datetime


class TutorRequestPublic(FrozenTask7Model):
    id: int
    course_id: int
    session_id: int | None
    status: str
    http_status: int | None
    error_code: str | None
    replayed: bool
    retryable: bool
    created_at: datetime
    completed_at: datetime | None


class TutorMessageResponse(FrozenTask7Model):
    request: TutorRequestPublic
    session: TutorSessionPublic
    user_message: TutorMessagePublic
    assistant_message: TutorMessagePublic
    answer: TutorAnswerPublic
    interaction_event_id: int | None = None


class TutorRunningResponse(FrozenTask7Model):
    request_id: int
    status: str
    retry_after_seconds: int = Field(ge=1)


class TutorSessionPage(FrozenTask7Model):
    items: tuple[TutorSessionPublic, ...]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total: int = Field(ge=0)


class TutorMessagePage(FrozenTask7Model):
    items: tuple[TutorMessagePublic, ...]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total: int = Field(ge=0)


class TutorSessionDetail(FrozenTask7Model):
    session: TutorSessionPublic
    messages: TutorMessagePage


class TutorSessionTombstone(FrozenTask7Model):
    session_id: int
    status: str
    content_purged: bool
    deleted_at: datetime
