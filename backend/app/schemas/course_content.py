from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.personalized_rag import KnowledgeTag, LearnerSegment


RagCompactText60 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
]
RagCompactText80 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
]
RagCompactText90 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=90),
]
RagCompactText140 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=140),
]
RagCompactText160 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
]
RagCompactText180 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=180),
]
RagCompactText260 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=260),
]
RagCompactText360 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=360),
]


class CourseContentProfileDiagnosis(BaseModel):
    model_config = ConfigDict(extra="allow")

    baseline_level: str | None = ""
    weaknesses: list[str] = Field(default_factory=list)
    recommended_difficulty: str | None = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    diagnosis_summary: str | None = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class CourseContentRequest(BaseModel):
    course_title: str = Field(..., min_length=1, max_length=255)
    module_title: str = Field(..., min_length=1, max_length=255)
    chapter_title: str = Field(..., min_length=1, max_length=255)
    chapter_goal: str = Field(..., min_length=1, max_length=1000)
    key_points: list[str] = Field(default_factory=list, max_length=8)
    difficulty: str = Field(..., min_length=1, max_length=64)
    profile_diagnosis_result: CourseContentProfileDiagnosis | None = None
    content_type: Literal["full", "summary"] = "full"
    lecture_note_requirements: list[str] = Field(default_factory=list, max_length=8)
    slide_requirements: list[str] = Field(default_factory=list, max_length=8)
    hands_on_requirements: list[str] = Field(default_factory=list, max_length=8)
    tiered_practice_requirements: list[str] = Field(default_factory=list, max_length=8)
    quiz_requirements: list[str] = Field(default_factory=list, max_length=8)
    expected_deliverable: str | None = Field(default="", max_length=500)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=8)
    learner_segment: LearnerSegment | None = None
    knowledge_tags: list[KnowledgeTag] = Field(default_factory=list, max_length=8)
    evidence_generation: dict[str, Any] | None = None
    # Gap 2: retrieved knowledge-chunk original text injected as the writing
    # basis. Page/framing/application parts ground their content on it instead
    # of generating from nothing; empty means no knowledge hit (knowledge gap).
    knowledge_grounding: str | None = Field(default=None, max_length=12000)

    @field_validator(
        "course_title",
        "module_title",
        "chapter_title",
        "chapter_goal",
        "difficulty",
    )
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("text fields cannot be blank")
        return stripped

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

    @field_validator(
        "lecture_note_requirements",
        "slide_requirements",
        "hands_on_requirements",
        "tiered_practice_requirements",
        "quiz_requirements",
        "acceptance_criteria",
        mode="before",
    )
    @classmethod
    def normalize_optional_lists(cls, value: Any) -> list[str]:
        return cls.normalize_key_points(value)


class CourseContentSection(BaseModel):
    section_title: str = Field(..., min_length=1, max_length=120)
    explanation: str = Field(..., min_length=1, max_length=1600)
    why_it_matters: str = Field(default="", max_length=800)
    usage_scenario: str = Field(default="", max_length=800)
    example: str = Field(default="", max_length=1200)
    common_mistakes: list[str] = Field(default_factory=list, max_length=5)
    key_terms: list[str] = Field(default_factory=list, max_length=6)


class CourseContentExample(BaseModel):
    example_type: Literal["case", "code"] = "case"
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=1000)
    steps: list[str] = Field(default_factory=list, max_length=5)
    code: str | None = Field(default=None, max_length=800)


class CourseContentCaseStudy(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=1200)
    steps: list[str] = Field(default_factory=list, max_length=8)
    expected_result: str = Field(..., min_length=1, max_length=800)


class CourseContentHandsOnTask(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=1200)
    steps: list[str] = Field(default_factory=list, min_length=2, max_length=8)
    deliverables: list[str] = Field(default_factory=list, min_length=1, max_length=6)
    acceptance_criteria: list[str] = Field(default_factory=list, min_length=1, max_length=6)


class CourseContentLectureNotes(BaseModel):
    title: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=4000)
    key_points: list[str] = Field(default_factory=list, max_length=8)
    examples: list[str] = Field(default_factory=list, max_length=5)


class CourseContentSlideOutlineItem(BaseModel):
    slide_index: int = Field(..., ge=1, le=80)
    title: str = Field(..., min_length=1, max_length=120)
    layout: str = Field(default="content", max_length=64)
    bullet_points: list[str] = Field(default_factory=list, min_length=1, max_length=6)
    visual_hint: str = Field(default="", max_length=300)
    speaker_notes: str = Field(default="", max_length=800)


class CourseContentHandsOnGuide(BaseModel):
    scenario: str = Field(default="", max_length=800)
    steps: list[str] = Field(default_factory=list, max_length=8)
    deliverables: list[str] = Field(default_factory=list, max_length=6)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=6)


class CourseContentResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    chapter_title: str = Field(..., min_length=1, max_length=255)
    content_type: Literal["full", "summary"] = "full"
    learning_objectives: list[str] = Field(min_length=2, max_length=5)
    intro: str = Field(..., min_length=1, max_length=1000)
    sections: list[CourseContentSection] = Field(min_length=3, max_length=6)
    examples: list[CourseContentExample] = Field(default_factory=list, max_length=3)
    case_study: CourseContentCaseStudy
    hands_on_task: CourseContentHandsOnTask
    check_questions: list[str] = Field(default_factory=list, min_length=2, max_length=6)
    summary: str = Field(..., min_length=1, max_length=1000)
    common_misunderstandings: list[str] = Field(default_factory=list, max_length=5)
    next_step_suggestion: str = Field(..., min_length=1, max_length=500)
    lecture_notes: CourseContentLectureNotes | None = None
    slide_outline: list[CourseContentSlideOutlineItem] = Field(default_factory=list)
    hands_on_guide: CourseContentHandsOnGuide | None = None
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False


# ---------------------------------------------------------------------------
# Page-level generation parts (Phase 1.2).
#
# One whole-chapter LLM call is replaced by several small calls whose
# individual outputs are planning-call sized (~1-4KB responses). Each part
# validates independently and assembles into CourseContentResponse.
# ---------------------------------------------------------------------------


class ChapterFramingPart(BaseModel):
    """Chapter framing: objectives/intro/summary/check questions/next step."""

    model_config = ConfigDict(extra="ignore")

    learning_objectives: list[str] = Field(min_length=2, max_length=5)
    intro: str = Field(..., min_length=1, max_length=1000)
    summary: str = Field(..., min_length=1, max_length=1000)
    check_questions: list[str] = Field(default_factory=list, min_length=2, max_length=6)
    next_step_suggestion: str = Field(..., min_length=1, max_length=500)


class ChapterPageSectionPart(BaseModel):
    """One teaching page == one section driven by a single key point."""

    model_config = ConfigDict(extra="ignore")

    section_title: str = Field(..., min_length=1, max_length=120)
    explanation: str = Field(..., min_length=1, max_length=1600)
    why_it_matters: str = Field(default="", max_length=800)
    usage_scenario: str = Field(default="", max_length=800)
    example: str = Field(default="", max_length=1200)
    common_mistakes: list[str] = Field(default_factory=list, max_length=5)
    key_terms: list[str] = Field(default_factory=list, max_length=6)


class ChapterApplicationPart(BaseModel):
    """Chapter application: case study + hands-on task + lecture notes."""

    model_config = ConfigDict(extra="ignore")

    case_study: CourseContentCaseStudy
    hands_on_task: CourseContentHandsOnTask
    lecture_notes: CourseContentLectureNotes


class RagCourseContentSection(CourseContentSection):
    model_config = ConfigDict(extra="forbid")

    section_title: RagCompactText80 = Field(..., min_length=1, max_length=80)
    explanation: RagCompactText260 = Field(..., min_length=1, max_length=260)
    why_it_matters: RagCompactText140 = Field(..., min_length=1, max_length=140)
    usage_scenario: RagCompactText160 = Field(..., min_length=1, max_length=160)
    example: RagCompactText160 = Field(..., min_length=1, max_length=160)
    common_mistakes: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=2,
        max_length=2,
    )
    key_terms: list[RagCompactText60] = Field(default_factory=list, max_length=4)


class RagCourseContentExample(CourseContentExample):
    model_config = ConfigDict(extra="forbid")

    title: RagCompactText80 = Field(..., min_length=1, max_length=80)
    description: RagCompactText180 = Field(..., min_length=1, max_length=180)
    steps: list[RagCompactText90] = Field(default_factory=list, min_length=3, max_length=3)
    code: str | None = Field(default=None, max_length=300)


class RagCourseContentCaseStudy(CourseContentCaseStudy):
    model_config = ConfigDict(extra="forbid")

    title: RagCompactText80 = Field(..., min_length=1, max_length=80)
    description: RagCompactText180 = Field(..., min_length=1, max_length=180)
    steps: list[RagCompactText90] = Field(default_factory=list, min_length=3, max_length=3)
    expected_result: RagCompactText140 = Field(..., min_length=1, max_length=140)


class RagCourseContentHandsOnTask(CourseContentHandsOnTask):
    model_config = ConfigDict(extra="forbid")

    title: RagCompactText80 = Field(..., min_length=1, max_length=80)
    description: RagCompactText180 = Field(..., min_length=1, max_length=180)
    steps: list[RagCompactText90] = Field(default_factory=list, min_length=3, max_length=3)
    deliverables: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=1,
        max_length=1,
    )
    acceptance_criteria: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=1,
        max_length=1,
    )


class RagCourseContentLectureNotes(CourseContentLectureNotes):
    model_config = ConfigDict(extra="forbid")

    title: RagCompactText80 = Field(..., min_length=1, max_length=80)
    body: RagCompactText360 = Field(..., min_length=1, max_length=360)
    key_points: list[RagCompactText90] = Field(default_factory=list, min_length=2, max_length=2)
    examples: list[RagCompactText160] = Field(default_factory=list, min_length=1, max_length=1)


class RagCourseContentHandsOnGuide(CourseContentHandsOnGuide):
    model_config = ConfigDict(extra="forbid")

    scenario: RagCompactText160 = Field(..., min_length=1, max_length=160)
    steps: list[RagCompactText90] = Field(default_factory=list, min_length=3, max_length=3)
    deliverables: list[RagCompactText90] = Field(default_factory=list, min_length=1, max_length=1)
    acceptance_criteria: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=1,
        max_length=1,
    )


class RagCourseContentResponse(CourseContentResponse):
    model_config = ConfigDict(extra="forbid")

    learning_objectives: list[RagCompactText90] = Field(min_length=2, max_length=2)
    intro: RagCompactText180 = Field(..., min_length=1, max_length=180)
    sections: list[RagCourseContentSection] = Field(min_length=3, max_length=3)
    examples: list[RagCourseContentExample] = Field(
        default_factory=list,
        min_length=1,
        max_length=1,
    )
    case_study: RagCourseContentCaseStudy
    hands_on_task: RagCourseContentHandsOnTask
    check_questions: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=2,
        max_length=2,
    )
    summary: RagCompactText160 = Field(..., min_length=1, max_length=160)
    common_misunderstandings: list[RagCompactText90] = Field(
        default_factory=list,
        min_length=2,
        max_length=2,
    )
    next_step_suggestion: RagCompactText140 = Field(..., min_length=1, max_length=140)
    lecture_notes: RagCourseContentLectureNotes
    slide_outline: list[CourseContentSlideOutlineItem] = Field(
        ...,
        max_length=0,
    )
    hands_on_guide: RagCourseContentHandsOnGuide
    learner_segment: LearnerSegment
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=8)
