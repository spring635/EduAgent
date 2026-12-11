from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LearningGoal(Base):
    __tablename__ = "learning_goal"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    raw_input: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(128))
    topic: Mapped[str | None] = mapped_column(String(128))
    target_depth: Mapped[str | None] = mapped_column(String(128))
    intent_type: Mapped[str | None] = mapped_column(String(64))
    clarification_needed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    clarification_questions: Mapped[list[str] | None] = mapped_column(JSON)
    clarification_answers: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    # Phase 1.1 plan-first: outline frozen by POST /goals/{id}/confirm-plan.
    plan_outline: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    outline_hash: Mapped[str | None] = mapped_column(String(64))
    outline_frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class GenerationTask(Base):
    __tablename__ = "generation_task"
    # 与既有数据库（20260730_1100 迁移创建的唯一索引）形态一致：
    # 声明为 unique index 而非 UniqueConstraint，alembic check 方可识别为同一对象
    __table_args__ = (
        Index(
            "uq_generation_task_user_idempotency_key",
            "user_id",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    learning_goal_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_goal.id"),
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="created",
        server_default="created",
    )
    current_stage: Mapped[str | None] = mapped_column(String(64))
    progress: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default="0",
    )
    generation_options: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result_course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id"),
        index=True,
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    runtime_contract_version: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    worker_owner: Mapped[str | None] = mapped_column(String(128))
    lease_epoch: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    provider_request_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    provider_request_limit: Mapped[int | None] = mapped_column(Integer)
    model_repair_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    model_repair_limit: Mapped[int | None] = mapped_column(Integer)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    recovery_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    safe_failure_code: Mapped[str | None] = mapped_column(String(64))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class GenerationTaskCheckpoint(Base):
    __tablename__ = "generation_task_checkpoint"
    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "stage_code",
            name="uq_generation_task_checkpoint_stage",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id"),
        index=True,
        nullable=False,
    )
    stage_code: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    contract_version: Mapped[str] = mapped_column(String(64), nullable=False)
    context_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    evidence_trace_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    compressed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class GenerationTaskEvent(Base):
    __tablename__ = "generation_task_event"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id"),
        index=True,
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    stage_code: Mapped[str | None] = mapped_column(String(64))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    lease_epoch: Mapped[int | None] = mapped_column(Integer)
    public_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class AgentLog(Base):
    __tablename__ = "agent_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id"),
        index=True,
        nullable=False,
    )
    agent_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    agent_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        index=True,
        nullable=False,
        default="pending",
        server_default="pending",
    )
    input_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    output_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    summary: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ReviewReport(Base):
    __tablename__ = "review_report"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    task_id: Mapped[int] = mapped_column(
        ForeignKey("generation_task.id"),
        index=True,
        nullable=False,
    )
    review_status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="passed",
        server_default="passed",
    )
    risk_level: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="low",
        server_default="low",
    )
    hallucination_risk: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    knowledge_coverage: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    difficulty_match: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
