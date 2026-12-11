from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.personalized_rag import KnowledgeTag, LearnerSegment


RagCompletionCriterion = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8),
]


class CoursePlanningGoalResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    domain: str | None = ""
    topic: str | None = ""
    target_depth: str | None = ""
    intent_type: str | None = ""
    clarification_needed: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class CoursePlanningProfileDiagnosis(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_level: str | None = ""
    baseline_level: str | None = ""
    knowledge_gaps: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    recommended_difficulty: str | None = ""
    learning_style_suggestion: str | None = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    estimated_daily_minutes: int | None = None
    diagnosis_summary: str | None = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    need_more_info: bool = False
    clarification_questions: list[str] = Field(default_factory=list)


class CoursePlanningRequest(BaseModel):
    raw_learning_goal: str = Field(default="", max_length=2000)
    goal_recognition_result: CoursePlanningGoalResult = Field(
        default_factory=CoursePlanningGoalResult
    )
    profile_diagnosis_result: CoursePlanningProfileDiagnosis = Field(
        default_factory=CoursePlanningProfileDiagnosis
    )
    learning_preferences: list[str] = Field(default_factory=list)
    estimated_learning_time: str | None = Field(default=None, max_length=128)
    course_duration_days: int | None = Field(default=None, ge=1, le=365)
    daily_minutes: int | None = Field(default=None, ge=10, le=480)
    preferred_style: str | None = Field(default=None, max_length=128)
    output_type: str | None = Field(default=None, max_length=64)
    learner_segment: LearnerSegment | None = None
    evidence_generation: dict[str, Any] | None = None

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        return stripped

    @field_validator("learning_preferences", mode="before")
    @classmethod
    def normalize_learning_preferences(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value if item is not None]
        if isinstance(value, tuple | set):
            return [str(item) for item in value if item is not None]
        return []


class CoursePlanningApiRequest(BaseModel):
    raw_learning_goal: str = Field(..., min_length=1, max_length=2000)
    goal_recognition_result: CoursePlanningGoalResult | None = None
    profile_diagnosis_result: CoursePlanningProfileDiagnosis | None = None
    learning_preferences: list[str] = Field(default_factory=list)
    estimated_learning_time: str | None = Field(default=None, max_length=128)
    course_duration_days: int | None = Field(default=None, ge=1, le=365)
    daily_minutes: int | None = Field(default=None, ge=10, le=480)
    preferred_style: str | None = Field(default=None, max_length=128)
    output_type: str | None = Field(default=None, max_length=64)

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("raw_learning_goal cannot be blank")
        return stripped

    @field_validator("learning_preferences", mode="before")
    @classmethod
    def normalize_learning_preferences(cls, value: Any) -> list[str]:
        return CoursePlanningRequest.normalize_learning_preferences(value)


class CoursePlanningChapter(BaseModel):
    chapter_index: int | None = None
    chapter_id: str
    chapter_title: str
    chapter_goal: str
    key_points: list[str] = Field(default_factory=list)
    estimated_minutes: int = Field(ge=1)
    difficulty: str
    lecture_note_requirements: list[str] = Field(default_factory=list)
    slide_requirements: list[str] = Field(default_factory=list)
    hands_on_requirements: list[str] = Field(default_factory=list)
    tiered_practice_requirements: list[str] = Field(default_factory=list)
    quiz_requirements: list[str] = Field(default_factory=list)
    expected_deliverable: str | None = ""
    acceptance_criteria: list[str] = Field(default_factory=list)


class CoursePlanningModule(BaseModel):
    module_index: int | None = None
    module_id: str
    module_title: str
    module_goal: str
    chapters: list[CoursePlanningChapter] = Field(min_length=2, max_length=4)


class CoursePlanningResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    course_title: str
    course_goal: str = ""
    course_summary: str
    target_audience: str
    difficulty: str = ""
    prerequisites: list[str] = Field(default_factory=list)
    modules: list[CoursePlanningModule] = Field(min_length=3, max_length=5)
    estimated_total_hours: float = Field(ge=0.1)
    difficulty_progression: str
    learning_path_summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False


class RagCoursePlanningChapter(CoursePlanningChapter):
    model_config = ConfigDict(extra="forbid")

    learner_segment: LearnerSegment
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=8)
    slide_requirements: list[str] = Field(default_factory=list, max_length=0)
    acceptance_criteria: list[RagCompletionCriterion] = Field(min_length=1)


class RagCoursePlanningModule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module_index: int | None = None
    module_id: str
    module_title: str
    module_goal: str
    chapters: list[RagCoursePlanningChapter] = Field(min_length=2, max_length=2)


class RagCoursePlanningResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    course_title: str
    course_goal: str = ""
    course_summary: str
    target_audience: str
    difficulty: str = ""
    prerequisites: list[str] = Field(default_factory=list)
    modules: list[RagCoursePlanningModule] = Field(min_length=4, max_length=4)
    estimated_total_hours: float = Field(ge=0.1)
    difficulty_progression: str
    learning_path_summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    learner_segment: LearnerSegment
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False
