from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LearnerProfile(Base):
    __tablename__ = "learner_profile"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        unique=True,
        index=True,
        nullable=False,
    )
    education_level: Mapped[str | None] = mapped_column(String(64))
    major: Mapped[str | None] = mapped_column(String(128))
    grade: Mapped[str | None] = mapped_column(String(64))
    skill_tags: Mapped[list[str] | None] = mapped_column(JSON)
    project_experience: Mapped[str | None] = mapped_column(String(255))
    learning_goal: Mapped[str | None] = mapped_column(Text)
    target_level: Mapped[str | None] = mapped_column(String(64))
    learning_preference: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    weekly_time: Mapped[str | None] = mapped_column(String(64))
    current_level: Mapped[str | None] = mapped_column(String(64))
    ability_scores: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    weak_points: Mapped[list[str] | None] = mapped_column(JSON)
    strong_points: Mapped[list[str] | None] = mapped_column(JSON)
    recommended_difficulty: Mapped[str | None] = mapped_column(String(64))
    profile_source: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="questionnaire",
        server_default="questionnaire",
    )
    last_diagnosis_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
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


class QuestionnaireAnswer(Base):
    __tablename__ = "questionnaire_answer"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    questionnaire_version: Mapped[str] = mapped_column(String(32), nullable=False)
    answers: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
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


class ProfileUpdateLog(Base):
    __tablename__ = "profile_update_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id"),
        index=True,
        nullable=False,
    )
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("learner_profile.id"),
        index=True,
        nullable=False,
    )
    before_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    update_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
