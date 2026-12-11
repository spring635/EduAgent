from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LearningResource(BaseModel):
    model_config = ConfigDict(extra="allow")

    resource_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=255)
    resource_type: str = Field(default="article", min_length=1, max_length=64)
    topic_tags: list[str] = Field(default_factory=list, max_length=12)
    difficulty: str = Field(default="beginner", min_length=1, max_length=64)
    description: str = Field(default="", max_length=1000)
    url: str = Field(default="", max_length=1000)
    source_type: str = Field(default="internal_mock", max_length=64)

    @field_validator("topic_tags", mode="before")
    @classmethod
    def normalize_topic_tags(cls, value: Any) -> list[str]:
        return _normalize_string_list(value, max_items=12)

    @field_validator(
        "resource_id",
        "title",
        "resource_type",
        "difficulty",
        "description",
        "url",
        "source_type",
        mode="before",
    )
    @classmethod
    def normalize_text(cls, value: Any) -> str:
        if value is None:
            return ""
        return " ".join(str(value).strip().split())


class ResourceRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    goal_recognition_result: dict[str, Any] = Field(default_factory=dict)
    profile_diagnosis_result: dict[str, Any] = Field(default_factory=dict)
    course_plan: dict[str, Any] = Field(default_factory=dict)
    current_chapter: dict[str, Any] | None = None
    candidate_resources: list[LearningResource] = Field(default_factory=list)

    @field_validator(
        "goal_recognition_result",
        "profile_diagnosis_result",
        "course_plan",
        mode="before",
    )
    @classmethod
    def normalize_mapping(cls, value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        return {}

    @field_validator("current_chapter", mode="before")
    @classmethod
    def normalize_current_chapter(cls, value: Any) -> dict[str, Any] | None:
        if isinstance(value, dict):
            return value
        return None

    @field_validator("candidate_resources", mode="before")
    @classmethod
    def normalize_candidate_resources(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        return []


class ResourceRecommendationItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    resource_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=255)
    resource_type: str = Field(..., min_length=1, max_length=64)
    difficulty: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(..., min_length=1, max_length=240)
    matched_tags: list[str] = Field(default_factory=list, max_length=12)
    priority: int = Field(..., ge=1, le=20)

    @field_validator("matched_tags", mode="before")
    @classmethod
    def normalize_matched_tags(cls, value: Any) -> list[str]:
        return _normalize_string_list(value, max_items=12)


class ResourceRecommendationResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    recommendations: list[ResourceRecommendationItem] = Field(
        default_factory=list,
        max_length=5,
    )
    recommendation_summary: str = Field(..., min_length=1, max_length=300)
    source: Literal["llm", "fallback"] = "fallback"


def _normalize_string_list(value: Any, *, max_items: int) -> list[str]:
    if value is None:
        values: list[Any] = []
    elif isinstance(value, str):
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
    return result[:max_items]
