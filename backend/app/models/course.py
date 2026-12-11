from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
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


class Course(Base):
    __tablename__ = "course"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    generation_task_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    domain: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    topic: Mapped[str | None] = mapped_column(String(128))
    difficulty: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str | None] = mapped_column(Text)
    target_level: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="draft",
        server_default="draft",
    )
    review_status: Mapped[str | None] = mapped_column(String(64))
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


class CourseSlide(Base):
    __tablename__ = "course_slide"
    __table_args__ = (UniqueConstraint("course_id", "slide_no"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    slide_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content_md: Mapped[str | None] = mapped_column(Text)
    content_html: Mapped[str | None] = mapped_column(Text)
    layout_type: Mapped[str | None] = mapped_column(String(64))
    used_chunk_ids: Mapped[list[int] | None] = mapped_column(JSON)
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


class PracticeGuide(Base):
    __tablename__ = "practice_guide"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    objective: Mapped[str | None] = mapped_column(Text)
    prerequisites: Mapped[list[str] | None] = mapped_column(JSON)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    example_code: Mapped[str | None] = mapped_column(Text)
    acceptance_criteria: Mapped[list[str] | None] = mapped_column(JSON)
    common_errors: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    troubleshooting: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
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


class CourseTestItem(Base):
    __tablename__ = "course_test_item"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    question_type: Mapped[str] = mapped_column(String(64), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    answer: Mapped[str | None] = mapped_column(Text)
    explanation: Mapped[str | None] = mapped_column(Text)
    knowledge_tags: Mapped[list[str] | None] = mapped_column(JSON)
    difficulty: Mapped[str | None] = mapped_column(String(64))
    score: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class LearningPath(Base):
    __tablename__ = "learning_path"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    path_nodes: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    current_node: Mapped[str | None] = mapped_column(String(128))
    next_recommendation: Mapped[str | None] = mapped_column(Text)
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


class UserCourse(Base):
    __tablename__ = "user_course"
    __table_args__ = (UniqueConstraint("user_id", "course_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="saved",
        server_default="saved",
    )
    progress: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    current_slide_no: Mapped[int | None] = mapped_column(Integer)
    last_study_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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


class LearningRecord(Base):
    __tablename__ = "learning_record"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    learning_time_seconds: Mapped[int | None] = mapped_column(Integer)
    completion_status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="not_started",
        server_default="not_started",
    )
    progress: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    current_slide_no: Mapped[int | None] = mapped_column(Integer)
    test_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    weak_points: Mapped[list[str] | None] = mapped_column(JSON)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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


class TestSubmission(Base):
    __tablename__ = "test_submission"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    answers: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    correct_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    wrong_items: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    weak_points: Mapped[list[str] | None] = mapped_column(JSON)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class PracticeSubmission(Base):
    __tablename__ = "practice_submission"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id"),
        index=True,
        nullable=False,
    )
    practice_guide_id: Mapped[int] = mapped_column(
        ForeignKey("practice_guide.id"),
        index=True,
        nullable=False,
    )
    completion_status: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
        default="not_started",
        server_default="not_started",
    )
    submission_text: Mapped[str | None] = mapped_column(Text)
    attachment_url: Mapped[str | None] = mapped_column(String(500))
    detected_errors: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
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


class UserFeedback(Base):
    __tablename__ = "user_feedback"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id"),
        index=True,
    )
    difficulty_feedback: Mapped[str | None] = mapped_column(String(64))
    content_rating: Mapped[int | None] = mapped_column(Integer)
    usefulness_rating: Mapped[int | None] = mapped_column(Integer)
    feedback_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
