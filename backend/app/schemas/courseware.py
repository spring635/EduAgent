from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.schemas.personalized_rag import (
    KnowledgeTag,
    LearnerSegment,
    ResourceSource,
)


COURSEWARE_CONTRACT_VERSION = "phase5.courseware.v1"

CoursewareGenerationSource = Literal[
    "derived_from_course",
    "real_llm_generated",
    "rule_transform",
    "seed",
    "fallback",
]
COURSEWARE_SOURCE_MAPPING: dict[ResourceSource, CoursewareGenerationSource] = {
    "real_llm": "derived_from_course",
    "rule_fallback": "rule_transform",
    "seed": "seed",
    "mock": "fallback",
}
CoursewareLayoutHint = Literal[
    "cover",
    "objectives",
    "scenario",
    "process",
    "concept",
    "comparison",
    "practice",
    "troubleshooting",
    "summary",
]
DifficultyMarker = Literal["foundational", "intermediate", "advanced"]
BoundedKeyPoint = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=180),
]
BoundedObjective = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=240),
]
BoundedTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=120),
]
BoundedSubtitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=180),
]
BoundedExample = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=500),
]
BoundedSpeakerNotes = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=800),
]


class CoursewareBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CoursewareSlide(CoursewareBase):
    slide_id: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    slide_no: int = Field(ge=1, le=16)
    teaching_objective: BoundedObjective
    title: BoundedTitle
    subtitle: BoundedSubtitle
    key_points: list[BoundedKeyPoint] = Field(min_length=1, max_length=5)
    example: BoundedExample | None = None
    speaker_notes: BoundedSpeakerNotes
    layout_hint: CoursewareLayoutHint
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=8)
    citations: list[str] = Field(default_factory=list, max_length=0)
    difficulty_marker: DifficultyMarker
    # 用于将 courseware 模式下的幻灯片关联回原始讲义/章节，
    # 让前端的 displaySlideGroups 能按章节分组（与 fallback 路径一致）。
    # 典型值：["chapter-order:1", "handout.chapter:chapter-1-1"]
    used_chunk_ids: list[str] = Field(default_factory=list, max_length=16)


class CoursewareDeck(CoursewareBase):
    contract_version: Literal["phase5.courseware.v1"] = COURSEWARE_CONTRACT_VERSION
    learner_profile_id: LearnerSegment
    title: str = Field(min_length=2, max_length=200)
    generation_source: CoursewareGenerationSource
    upstream_resource_source: ResourceSource
    fallback_used: bool = False
    evidence_chain_status: Literal["not_enabled"] = "not_enabled"
    slides: list[CoursewareSlide] = Field(min_length=12, max_length=16)

    @model_validator(mode="after")
    def validate_deck_identity(self) -> Self:
        slide_ids = [slide.slide_id for slide in self.slides]
        if len(slide_ids) != len(set(slide_ids)):
            raise ValueError("courseware slide_id values must be unique")

        expected_numbers = list(range(1, len(self.slides) + 1))
        if [slide.slide_no for slide in self.slides] != expected_numbers:
            raise ValueError("courseware slide_no values must be continuous")

        if self.generation_source == "fallback" and not self.fallback_used:
            raise ValueError("fallback courseware must set fallback_used")
        if self.generation_source != "fallback" and self.fallback_used:
            raise ValueError("non-fallback courseware cannot set fallback_used")

        expected_source = COURSEWARE_SOURCE_MAPPING[self.upstream_resource_source]
        if self.generation_source != expected_source:
            raise ValueError("courseware source mapping is invalid")

        if any(slide.citations for slide in self.slides):
            raise ValueError("Phase 5 citations must remain empty")

        return self
