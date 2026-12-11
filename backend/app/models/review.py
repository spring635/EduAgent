"""Stage 8 replayable FSRS review scheduling models.

The scheduler's mutable user interaction (an in-progress review session) is
kept separate from the auditable inputs and projections.  ``ReviewLog`` and
all projections are append-only facts: a later source-contract drift produces
a new projection rather than rewriting the history that led to it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    event,
    func,
    inspect,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm.attributes import NEVER_SET, NO_VALUE

from app.db.base import Base
from app.models.knowledge import DATA_SCOPES, EXECUTION_MODES, PROVIDER_ROLES


REVIEW_PARAMETER_CONTRACT_VERSION = "review.parameter-set.v1"
REVIEW_CARD_CONTRACT_VERSION = "review.card.v1"
REVIEW_SESSION_CONTRACT_VERSION = "review.session.v1"
REVIEW_LOG_CONTRACT_VERSION = "review.log.v1"
REVIEW_PROJECTION_CONTRACT_VERSION = "review.projection.v1"
REVIEW_SNAPSHOT_CONTRACT_VERSION = "review.snapshot.v1"
REVIEW_ALGORITHM_VERSION = "fsrs-6/py-fsrs-6.3.1"
REVIEW_QUEUE_CONTRACT_VERSION = "review.queue.v1"
REVIEW_DEFAULT_PARAMETER_KEY = "fsrs-6-default-unoptimized-v1"

REVIEW_RATINGS = ("Again", "Hard", "Good", "Easy")
REVIEW_SESSION_STATUSES = ("open", "completed", "expired", "abandoned")
REVIEW_CARD_STATUSES = ("active", "blocked")
REVIEW_LOG_QUALIFICATIONS = ("eligible", "observation_only")
REVIEW_PROJECTION_STATUSES = ("completed", "failed")

# A ReviewCard may change only its current availability state.  The remaining
# fields below bind a card to one learner/course/point/source/FSRS parameter
# set and preserve its source-derived activation anchor for replay.  Changing
# any of them would silently replace the question or rewrite history.
REVIEW_CARD_FROZEN_FIELDS = (
    "contract_version",
    "user_id",
    "course_id",
    "knowledge_point_id",
    "data_scope",
    "parameter_set_id",
    "source_question_mapping_id",
    "source_course_test_item_id",
    "source_contract_sha256",
    "created_at",
)

# A session is an interaction envelope bound to exactly one card/source and a
# server-issued lifetime.  Its progress/result fields remain mutable, but
# rebinding it or stretching its time window would corrupt its review log
# lineage and idempotency semantics.
REVIEW_SESSION_FROZEN_FIELDS = (
    "contract_version",
    "review_card_id",
    "user_id",
    "course_id",
    "data_scope",
    "source_question_mapping_id",
    "source_course_test_item_id",
    "idempotency_key",
    "opened_at",
    "expires_at",
    "created_at",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class ReviewParameterSet(Base):
    """Frozen, public-default FSRS configuration; never user-optimised in v1."""

    __tablename__ = "review_parameter_set"
    __table_args__ = (
        UniqueConstraint("parameter_key", name="uq_review_parameter_set_key"),
        CheckConstraint(
            "desired_retention > 0 AND desired_retention < 1",
            name="ck_review_parameter_set_retention",
        ),
        CheckConstraint(
            "enable_fuzzing IN (0, 1)",
            name="ck_review_parameter_set_fuzzing",
        ),
        CheckConstraint(
            "optimization_status IN ('default_unoptimized')",
            name="ck_review_parameter_set_optimization",
        ),
        CheckConstraint(
            "timezone_name = 'UTC'", name="ck_review_parameter_set_timezone"
        ),
        CheckConstraint(
            "length(input_sha256) = 64", name="ck_review_parameter_set_hash"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_PARAMETER_CONTRACT_VERSION,
        server_default=REVIEW_PARAMETER_CONTRACT_VERSION,
    )
    parameter_key: Mapped[str] = mapped_column(String(96), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    py_fsrs_version: Mapped[str] = mapped_column(String(32), nullable=False)
    weights: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    desired_retention: Mapped[float] = mapped_column(Float, nullable=False)
    learning_steps_seconds: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    relearning_steps_seconds: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    maximum_interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    enable_fuzzing: Mapped[bool] = mapped_column(Boolean, nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(32), nullable=False)
    optimization_status: Mapped[str] = mapped_column(String(32), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReviewCard(Base):
    """A card is identity-bound to one user, course, point and data scope."""

    __tablename__ = "review_card"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "course_id",
            "knowledge_point_id",
            "data_scope",
            name="uq_review_card_user_course_point_scope",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_review_card_scope",
        ),
        CheckConstraint(
            f"status IN ({_quoted(REVIEW_CARD_STATUSES)})",
            name="ck_review_card_status",
        ),
        CheckConstraint(
            "length(source_contract_sha256) = 64",
            name="ck_review_card_source_hash",
        ),
        Index(
            "ix_review_card_user_course_scope_status",
            "user_id",
            "course_id",
            "data_scope",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_CARD_CONTRACT_VERSION,
        server_default=REVIEW_CARD_CONTRACT_VERSION,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    parameter_set_id: Mapped[int] = mapped_column(
        ForeignKey("review_parameter_set.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_question_mapping_id: Mapped[int] = mapped_column(
        ForeignKey("question_knowledge_point_mapping.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_course_test_item_id: Mapped[int] = mapped_column(
        ForeignKey("course_test_item.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    blocked_reason_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ReviewSession(Base):
    """Server-owned 30-minute review interaction with no persisted answer text."""

    __tablename__ = "review_session"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_review_session_user_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_review_session_scope",
        ),
        CheckConstraint(
            f"status IN ({_quoted(REVIEW_SESSION_STATUSES)})",
            name="ck_review_session_status",
        ),
        CheckConstraint("attempt_count >= 0 AND attempt_count <= 2", name="ck_review_session_attempts"),
        CheckConstraint(
            "length(trim(idempotency_key)) >= 1", name="ck_review_session_key"
        ),
        Index(
            "ix_review_session_user_card_status",
            "user_id",
            "review_card_id",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_SESSION_CONTRACT_VERSION,
        server_default=REVIEW_SESSION_CONTRACT_VERSION,
    )
    review_card_id: Mapped[int] = mapped_column(
        ForeignKey("review_card.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    source_question_mapping_id: Mapped[int] = mapped_column(
        ForeignKey("question_knowledge_point_mapping.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_course_test_item_id: Mapped[int] = mapped_column(
        ForeignKey("course_test_item.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", server_default="open"
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    hint_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    attempt_receipts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    completed_rating: Mapped[str | None] = mapped_column(String(16))
    completion_reason_code: Mapped[str | None] = mapped_column(String(128))
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ReviewLog(Base):
    """Append-only, privacy-safe scheduler input.  No answer/prompt is stored."""

    __tablename__ = "review_log"
    __table_args__ = (
        UniqueConstraint("stable_event_key", name="uq_review_log_event_key"),
        UniqueConstraint("review_session_id", name="uq_review_log_session"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_review_log_scope",
        ),
        CheckConstraint(
            f"qualification_status IN ({_quoted(REVIEW_LOG_QUALIFICATIONS)})",
            name="ck_review_log_qualification",
        ),
        CheckConstraint(
            "rating IS NULL OR rating IN ('Again', 'Hard', 'Good', 'Easy')",
            name="ck_review_log_rating",
        ),
        CheckConstraint("attempt_count >= 0 AND attempt_count <= 2", name="ck_review_log_attempts"),
        CheckConstraint("length(input_sha256) = 64", name="ck_review_log_hash"),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_review_log_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_review_log_provider_role",
        ),
        Index(
            "ix_review_log_card_time_key",
            "review_card_id",
            "reviewed_at",
            "stable_event_key",
        ),
        Index(
            "ix_review_log_user_course_scope_time",
            "user_id",
            "course_id",
            "data_scope",
            "reviewed_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_LOG_CONTRACT_VERSION,
        server_default=REVIEW_LOG_CONTRACT_VERSION,
    )
    review_card_id: Mapped[int] = mapped_column(
        ForeignKey("review_card.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    review_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("review_session.id", ondelete="RESTRICT"), index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # 11A: 复习日志由真人操作产生（评级 Again/Hard/Good/Easy），默认
    # human_authored + none；若后续出现模拟/Seed 复习写入须显式传值。
    execution_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="human_authored", server_default="human_authored"
    )
    provider_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    parameter_set_id: Mapped[int] = mapped_column(
        ForeignKey("review_parameter_set.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_question_mapping_id: Mapped[int] = mapped_column(
        ForeignKey("question_knowledge_point_mapping.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    stable_event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rating: Mapped[str | None] = mapped_column(String(16))
    is_correct: Mapped[bool | None] = mapped_column(Boolean)
    hint_used: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    qualification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    qualification_reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    retrievability_at_review: Mapped[float | None] = mapped_column(Float)
    prior_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resulting_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fsrs_log_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReviewProjectionRun(Base):
    """Immutable replay run across one user/course/scope review ledger."""

    __tablename__ = "review_projection_run"
    __table_args__ = (
        UniqueConstraint("run_key", name="uq_review_projection_run_key"),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_review_projection_run_scope",
        ),
        CheckConstraint(
            f"status IN ({_quoted(REVIEW_PROJECTION_STATUSES)})",
            name="ck_review_projection_run_status",
        ),
        CheckConstraint("length(input_sha256) = 64", name="ck_review_projection_run_hash"),
        Index(
            "ix_review_projection_run_user_course_scope_created",
            "user_id",
            "course_id",
            "data_scope",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_PROJECTION_CONTRACT_VERSION,
        server_default=REVIEW_PROJECTION_CONTRACT_VERSION,
    )
    run_key: Mapped[str] = mapped_column(String(160), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    parameter_set_id: Mapped[int] = mapped_column(
        ForeignKey("review_parameter_set.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    event_cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_reason_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewScheduleSnapshot(Base):
    """Immutable, derived card state for one replay run."""

    __tablename__ = "review_schedule_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "projection_run_id", "review_card_id", name="uq_review_snapshot_run_card"
        ),
        CheckConstraint(
            "fsrs_state IN ('Learning', 'Review', 'Relearning')",
            name="ck_review_snapshot_state",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_review_snapshot_scope",
        ),
        CheckConstraint(
            "retrievability IS NULL OR (retrievability >= 0 AND retrievability <= 1)",
            name="ck_review_snapshot_retrievability",
        ),
        CheckConstraint("length(input_sha256) = 64", name="ck_review_snapshot_hash"),
        Index(
            "ix_review_schedule_snapshot_card_as_of",
            "review_card_id",
            "as_of",
        ),
        Index(
            "ix_review_schedule_snapshot_user_course_scope_due",
            "user_id",
            "course_id",
            "data_scope",
            "next_due_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=REVIEW_SNAPSHOT_CONTRACT_VERSION,
        server_default=REVIEW_SNAPSHOT_CONTRACT_VERSION,
    )
    projection_run_id: Mapped[int] = mapped_column(
        ForeignKey("review_projection_run.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    review_card_id: Mapped[int] = mapped_column(
        ForeignKey("review_card.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_point.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    parameter_set_id: Mapped[int] = mapped_column(
        ForeignKey("review_parameter_set.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fsrs_card_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    fsrs_state: Mapped[str] = mapped_column(String(16), nullable=False)
    fsrs_step: Mapped[int | None] = mapped_column(Integer)
    difficulty: Mapped[float | None] = mapped_column(Float)
    stability: Mapped[float | None] = mapped_column(Float)
    retrievability: Mapped[float | None] = mapped_column(Float)
    next_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_review_log_id: Mapped[int | None] = mapped_column(
        ForeignKey("review_log.id", ondelete="RESTRICT"), index=True
    )
    source_qualification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _reject_review_mutation(_mapper: Any, _connection: Any, _target: Any) -> None:
    """Enforce append-only audit rows on every SQLAlchemy-supported dialect."""

    raise RuntimeError("review scheduling evidence rows are append-only")


def _reject_review_card_identity_mutation(
    _mapper: Any,
    _connection: Any,
    target: ReviewCard,
) -> None:
    """Prevent ORM flushes from changing a card's bound source identity."""

    state = inspect(target)
    changed = [
        field
        for field in REVIEW_CARD_FROZEN_FIELDS
        if state.attrs[field].history.has_changes()
    ]
    if changed:
        raise RuntimeError("review card source identity is immutable")


def _reject_review_card_identity_assignment(
    target: ReviewCard,
    value: Any,
    oldvalue: Any,
    _initiator: Any,
) -> Any:
    """Fail fast when persisted card identity/anchor attributes are assigned.

    The mapper hook below remains the dialect-independent backstop for an
    expired/bypassed attribute history.  Initial construction is deliberately
    allowed, because the scheduler must set ``created_at`` to the immutable
    source activation anchor before the card is first persisted.
    """

    if not inspect(target).persistent:
        return value
    if oldvalue is NO_VALUE or oldvalue is NEVER_SET:
        return value
    if oldvalue != value:
        raise RuntimeError("review card source identity is immutable")
    return value


def _reject_review_session_identity_mutation(
    _mapper: Any,
    _connection: Any,
    target: ReviewSession,
) -> None:
    """Prevent ORM flushes from rebinding a server-issued review session."""

    state = inspect(target)
    changed = [
        field
        for field in REVIEW_SESSION_FROZEN_FIELDS
        if state.attrs[field].history.has_changes()
    ]
    if changed:
        raise RuntimeError("review session identity is immutable")


def _reject_review_session_identity_assignment(
    target: ReviewSession,
    value: Any,
    oldvalue: Any,
    _initiator: Any,
) -> Any:
    """Fail fast for persisted session identity/time-window assignments."""

    if not inspect(target).persistent:
        return value
    if oldvalue is NO_VALUE or oldvalue is NEVER_SET:
        return value
    if oldvalue != value:
        raise RuntimeError("review session identity is immutable")
    return value


for _immutable_review_model in (
    ReviewParameterSet,
    ReviewLog,
    ReviewProjectionRun,
    ReviewScheduleSnapshot,
):
    event.listen(_immutable_review_model, "before_update", _reject_review_mutation)
    event.listen(_immutable_review_model, "before_delete", _reject_review_mutation)


event.listen(ReviewCard, "before_update", _reject_review_card_identity_mutation)
for _review_card_frozen_field in REVIEW_CARD_FROZEN_FIELDS:
    event.listen(
        getattr(ReviewCard, _review_card_frozen_field),
        "set",
        _reject_review_card_identity_assignment,
        retval=True,
        active_history=True,
    )


event.listen(ReviewSession, "before_update", _reject_review_session_identity_mutation)
for _review_session_frozen_field in REVIEW_SESSION_FROZEN_FIELDS:
    event.listen(
        getattr(ReviewSession, _review_session_frozen_field),
        "set",
        _reject_review_session_identity_assignment,
        retval=True,
        active_history=True,
    )
