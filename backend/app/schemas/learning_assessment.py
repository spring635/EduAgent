from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LearningAssessmentRecords(BaseModel):
    model_config = ConfigDict(extra="allow")

    completed_chapters: int = Field(default=0, ge=0)
    total_chapters: int = Field(default=0, ge=0)
    study_minutes: int = Field(default=0, ge=0)
    last_study_time: str | None = Field(default=None, max_length=128)
    practice_results: Any = Field(default_factory=list)

    @field_validator("completed_chapters", "total_chapters", "study_minutes", mode="before")
    @classmethod
    def normalize_non_negative_int(cls, value: Any) -> int:
        if value is None or value == "":
            return 0
        try:
            parsed = int(float(value))
        except (TypeError, ValueError):
            return 0
        return max(parsed, 0)

    @field_validator("last_study_time", mode="before")
    @classmethod
    def normalize_last_study_time(cls, value: Any) -> str | None:
        if value is None:
            return None
        normalized = " ".join(str(value).strip().split())
        return normalized or None

    @field_validator("practice_results", mode="before")
    @classmethod
    def normalize_practice_results(cls, value: Any) -> Any:
        if value is None:
            return []
        return value


class LearningAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    user_profile: dict[str, Any] = Field(default_factory=dict)
    course_plan: dict[str, Any] = Field(default_factory=dict)
    learning_records: LearningAssessmentRecords = Field(
        default_factory=LearningAssessmentRecords
    )
    goal_recognition_result: dict[str, Any] = Field(default_factory=dict)
    profile_diagnosis_result: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "user_profile",
        "course_plan",
        "goal_recognition_result",
        "profile_diagnosis_result",
        mode="before",
    )
    @classmethod
    def normalize_mapping(cls, value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        return {}


class LearningAssessmentResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    overall_status: str = Field(..., min_length=1, max_length=64)
    completion_rate: float = Field(..., ge=0.0, le=1.0)
    mastery_level: str = Field(..., min_length=1, max_length=64)
    strengths: list[str] = Field(default_factory=list, max_length=8)
    weaknesses: list[str] = Field(default_factory=list, max_length=8)
    risk_flags: list[str] = Field(default_factory=list, max_length=8)
    next_actions: list[str] = Field(min_length=1, max_length=8)
    review_suggestion: str = Field(..., min_length=1, max_length=240)
    encouragement: str = Field(..., min_length=1, max_length=240)
    confidence: float = Field(..., ge=0.0, le=1.0)
    source: Literal["llm", "fallback"] = "fallback"

    @field_validator("strengths", "weaknesses", "risk_flags", "next_actions", mode="before")
    @classmethod
    def normalize_string_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            values = [value]
        elif isinstance(value, list):
            values = value
        elif isinstance(value, tuple | set):
            values = list(value)
        else:
            values = [value]

        result: list[str] = []
        seen: set[str] = set()
        for item in values:
            normalized = " ".join(str(item).strip().split())
            if not normalized or normalized in seen:
                continue
            result.append(normalized)
            seen.add(normalized)
        return result[:8]
