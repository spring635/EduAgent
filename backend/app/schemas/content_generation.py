from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContentGenerationCoursePlan(BaseModel):
    model_config = ConfigDict(extra="allow")

    course_title: str | None = Field(default="", max_length=255)
    course_goal: str | None = Field(default="", max_length=1000)
    modules: list[dict[str, Any]] = Field(default_factory=list)
    chapters: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("modules", "chapters", mode="before")
    @classmethod
    def normalize_list_fields(cls, value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        return []


class ContentGenerationTargetChapter(BaseModel):
    model_config = ConfigDict(extra="allow")

    module_index: int | None = Field(default=None, ge=1)
    chapter_index: int | None = Field(default=None, ge=1)
    module_title: str | None = Field(default="", max_length=255)
    chapter_title: str | None = Field(default="", max_length=255)
    chapter_goal: str | None = Field(default="", max_length=1000)
    key_points: list[str] = Field(default_factory=list, max_length=8)
    estimated_minutes: int | None = Field(default=None, ge=1)

    @field_validator("key_points", mode="before")
    @classmethod
    def normalize_key_points(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value if item is not None]
        if isinstance(value, tuple | set):
            return [str(item) for item in value if item is not None]
        return []

    @field_validator("key_points")
    @classmethod
    def strip_key_points(cls, value: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for item in value:
            normalized = " ".join(str(item).strip().split())
            if not normalized or normalized in seen:
                continue
            result.append(normalized)
            seen.add(normalized)
        return result[:8]


class ContentGenerationProfileDiagnosis(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_level: str | None = ""
    baseline_level: str | None = ""
    learning_style_suggestion: str | None = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    knowledge_gaps: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    recommended_difficulty: str | None = ""

    @field_validator(
        "learning_style_suggestions",
        "knowledge_gaps",
        "weaknesses",
        mode="before",
    )
    @classmethod
    def normalize_string_lists(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value if item is not None]
        if isinstance(value, tuple | set):
            return [str(item) for item in value if item is not None]
        return []


class ChapterContentRequest(BaseModel):
    course_plan: ContentGenerationCoursePlan = Field(
        default_factory=ContentGenerationCoursePlan
    )
    target_chapter: ContentGenerationTargetChapter = Field(
        default_factory=ContentGenerationTargetChapter
    )
    profile_diagnosis_result: ContentGenerationProfileDiagnosis | None = None


class ChapterContentBlock(BaseModel):
    block_type: Literal["explanation", "example"]
    title: str = Field(..., min_length=1, max_length=80)
    content: str = Field(..., min_length=1, max_length=240)


class ChapterKeyTerm(BaseModel):
    term: str = Field(..., min_length=1, max_length=80)
    definition: str = Field(..., min_length=1, max_length=180)


class ChapterPracticeTask(BaseModel):
    task_title: str = Field(..., min_length=1, max_length=100)
    task_description: str = Field(..., min_length=1, max_length=240)
    difficulty: Literal["easy", "medium", "hard"] = "easy"


class ChapterContentResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    course_title: str = Field(..., min_length=1, max_length=255)
    module_title: str = Field(..., min_length=1, max_length=255)
    chapter_title: str = Field(..., min_length=1, max_length=255)
    learning_objectives: list[str] = Field(min_length=2, max_length=4)
    content_blocks: list[ChapterContentBlock] = Field(min_length=2, max_length=4)
    key_terms: list[ChapterKeyTerm] = Field(default_factory=list, max_length=8)
    practice_tasks: list[ChapterPracticeTask] = Field(min_length=1, max_length=4)
    chapter_summary: str = Field(..., min_length=1, max_length=240)
    next_step_suggestion: str = Field(..., min_length=1, max_length=180)
    source: Literal["llm", "fallback"] = "fallback"
