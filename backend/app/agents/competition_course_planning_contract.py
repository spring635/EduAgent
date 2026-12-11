from __future__ import annotations

import json
from collections.abc import Mapping
from itertools import combinations
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.course_planning import (
    RagCoursePlanningChapter,
    RagCoursePlanningResponse,
)
from app.schemas.personalized_rag import (
    COMMON_RAG_TAGS,
    PERSONA_COMPLETION_TAGS,
    KnowledgeTag,
    LearnerSegment,
)


COMPETITION_RAG_COMPACT_STRUCTURE_CONTRACT_VERSION = (
    "competition.rag.planning.compact.v5"
)
COMPETITION_RAG_COMPACT_NODE_CONTRACT_VERSION = (
    "competition.rag.planning.node.compact.v1"
)
COMPETITION_RAG_COMPACT_STRUCTURE_MAX_UTF8_BYTES = 5000
COMPETITION_RAG_COMPACT_NODE_MAX_UTF8_BYTES = 1900

_Short = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=60),
]
_Outcome = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=100),
]
_Summary = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=20, max_length=100),
]
_CompletionCriterion = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=100),
]


class CompetitionCompactPlanningChapter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter_title: _Short
    chapter_goal: _Outcome
    key_point: _Short
    completion_criterion: _CompletionCriterion
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=2)

    @field_validator("knowledge_tags")
    @classmethod
    def reject_duplicate_knowledge_tags(
        cls,
        value: list[KnowledgeTag],
    ) -> list[KnowledgeTag]:
        if len(value) != len(set(value)):
            raise ValueError("knowledge_tags_must_be_unique")
        return value


class CompetitionCompactPlanningModule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module_title: _Short
    module_goal: _Outcome
    chapters: list[CompetitionCompactPlanningChapter] = Field(
        min_length=2,
        max_length=2,
    )


class CompetitionCompactPlanningStructure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    course_title: _Short
    course_goal: _Outcome
    course_summary: _Summary
    target_audience: _Short
    prerequisite: _Short
    difficulty_progression: _Outcome
    learning_path_summary: _Outcome
    confidence: float = Field(ge=0.0, le=1.0)
    modules: list[CompetitionCompactPlanningModule] = Field(
        min_length=4,
        max_length=4,
    )


class CompetitionCompactPlanningNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter_title: _Short
    chapter_goal: _Outcome
    key_point: _Short
    lecture_note_requirement: _Outcome
    hands_on_requirement: _Outcome
    tiered_practice_requirement: _Outcome
    quiz_requirement: _Outcome
    expected_deliverable: _Short
    acceptance_criterion: _CompletionCriterion
    knowledge_tag: KnowledgeTag


def compact_structure_system_prompt(learner_segment: LearnerSegment) -> str:
    example = _compact_structure_example(learner_segment)
    required_tags = COMMON_RAG_TAGS | PERSONA_COMPLETION_TAGS[learner_segment]
    return (
        "You author only the compact semantic skeleton for one EduAGent RAG course. "
        f"CONTRACT_VERSION={COMPETITION_RAG_COMPACT_STRUCTURE_CONTRACT_VERSION}. "
        "Return exactly one JSON object and no prose or Markdown. Emit every shown "
        "property and no other property. Use exactly four modules and exactly two "
        "chapters per module. Keep every text concise. course_summary must contain "
        "20 to 100 characters. course_goal, difficulty_progression, "
        "learning_path_summary, module_goal, chapter_goal, and completion_criterion "
        "must contain 8 to 100 characters. "
        "Do not emit IDs, indexes, "
        "difficulty, minutes, arrays for chapter requirements, source, fallback flags, "
        "citations, evidence, prompts, or private reasoning. Each chapter must contain "
        "one key_point and one observable completion_criterion; later grounded node "
        "calls author the detailed requirements. knowledge_tags must contain one or "
        "two distinct values from: "
        f"{','.join(_KNOWLEDGE_TAGS)}. learner_segment={learner_segment}. "
        "Across the course, at most six chapters must jointly cover every tag in "
        f"{','.join(sorted(required_tags))}. These include the controlled completion "
        "tags for the declared learner_segment and must describe genuine chapter "
        "semantics, not decorative metadata. "
        "EXACT_SHAPE="
        + _canonical_json(example)
    )


def compact_node_system_prompt(learner_segment: LearnerSegment) -> str:
    return (
        "You author only the compact semantic content for one grounded EduAGent RAG "
        f"chapter. CONTRACT_VERSION={COMPETITION_RAG_COMPACT_NODE_CONTRACT_VERSION}. "
        "Return exactly one JSON object and no prose or Markdown. Emit every shown "
        "property and no other property. Every requirement is one concise scalar "
        "string, never an array. Do not emit chapter_id, chapter_index, learner_segment, "
        "difficulty, minutes, source, fallback flags, citations, evidence, prompts, or "
        "private reasoning. acceptance_criterion must be observable and at least eight "
        "characters. knowledge_tag must be one of: "
        f"{','.join(_KNOWLEDGE_TAGS)}. learner_segment={learner_segment}. "
        "EXACT_SHAPE="
        + _canonical_json(_compact_node_example())
    )


def compact_structure_size_issue(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and len(_canonical_json(value).encode("utf-8"))
        > COMPETITION_RAG_COMPACT_STRUCTURE_MAX_UTF8_BYTES
    )


def compact_structure_tag_cover_issue(
    value: Any,
    *,
    learner_segment: LearnerSegment,
) -> bool:
    """Require a six-chapter cover of common and persona completion tags."""

    try:
        compact = CompetitionCompactPlanningStructure.model_validate(value)
    except (TypeError, ValueError):
        return False
    candidates = [
        set(chapter.knowledge_tags)
        for module in compact.modules
        for chapter in module.chapters
    ]
    required_tags = COMMON_RAG_TAGS | PERSONA_COMPLETION_TAGS[learner_segment]
    has_cover = any(
        required_tags <= set().union(*selected)
        for count in range(1, min(6, len(candidates)) + 1)
        for selected in combinations(candidates, count)
    )
    return not has_cover


def compact_node_size_issue(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and len(_canonical_json(value).encode("utf-8"))
        > COMPETITION_RAG_COMPACT_NODE_MAX_UTF8_BYTES
    )


def expand_compact_structure(
    value: CompetitionCompactPlanningStructure | Mapping[str, Any],
    *,
    learner_segment: LearnerSegment,
) -> dict[str, Any]:
    compact = CompetitionCompactPlanningStructure.model_validate(value)
    difficulty = _difficulty_for_segment(learner_segment)
    modules: list[dict[str, Any]] = []
    for module_index, module in enumerate(compact.modules, start=1):
        chapters: list[dict[str, Any]] = []
        for chapter_index, chapter in enumerate(module.chapters, start=1):
            chapters.append(
                {
                    "chapter_index": chapter_index,
                    "chapter_id": f"rag-chapter-{module_index}-{chapter_index}",
                    "chapter_title": chapter.chapter_title,
                    "chapter_goal": chapter.chapter_goal,
                    "key_points": [chapter.key_point],
                    "estimated_minutes": 30,
                    "difficulty": difficulty,
                    "lecture_note_requirements": [chapter.key_point],
                    "slide_requirements": [],
                    "hands_on_requirements": [chapter.completion_criterion],
                    "tiered_practice_requirements": [chapter.completion_criterion],
                    "quiz_requirements": [chapter.key_point],
                    "expected_deliverable": chapter.completion_criterion,
                    "acceptance_criteria": [chapter.completion_criterion],
                    "learner_segment": learner_segment,
                    "knowledge_tags": list(chapter.knowledge_tags),
                }
            )
        modules.append(
            {
                "module_index": module_index,
                "module_id": f"rag-module-{module_index}",
                "module_title": module.module_title,
                "module_goal": module.module_goal,
                "chapters": chapters,
            }
        )
    expanded = {
        "course_title": compact.course_title,
        "course_goal": compact.course_goal,
        "course_summary": compact.course_summary,
        "target_audience": compact.target_audience,
        "difficulty": difficulty,
        "prerequisites": [compact.prerequisite],
        "modules": modules,
        "estimated_total_hours": 6.0,
        "difficulty_progression": compact.difficulty_progression,
        "learning_path_summary": compact.learning_path_summary,
        "confidence": compact.confidence,
        "learner_segment": learner_segment,
        "source": "llm",
        "fallback_used": False,
    }
    return RagCoursePlanningResponse.model_validate(expanded).model_dump(mode="json")


def expand_compact_node(
    value: CompetitionCompactPlanningNode | Mapping[str, Any],
    *,
    seed: RagCoursePlanningChapter | Mapping[str, Any],
    learner_segment: LearnerSegment,
) -> dict[str, Any]:
    compact = CompetitionCompactPlanningNode.model_validate(value)
    expected = RagCoursePlanningChapter.model_validate(seed)
    expanded = {
        "chapter_index": expected.chapter_index,
        "chapter_id": expected.chapter_id,
        "chapter_title": compact.chapter_title,
        "chapter_goal": compact.chapter_goal,
        "key_points": [compact.key_point],
        "estimated_minutes": expected.estimated_minutes,
        "difficulty": expected.difficulty,
        "lecture_note_requirements": [compact.lecture_note_requirement],
        "slide_requirements": [],
        "hands_on_requirements": [compact.hands_on_requirement],
        "tiered_practice_requirements": [compact.tiered_practice_requirement],
        "quiz_requirements": [compact.quiz_requirement],
        "expected_deliverable": compact.expected_deliverable,
        "acceptance_criteria": [compact.acceptance_criterion],
        "learner_segment": learner_segment,
        "knowledge_tags": [compact.knowledge_tag],
    }
    return RagCoursePlanningChapter.model_validate(expanded).model_dump(mode="json")


def _compact_structure_example(
    learner_segment: LearnerSegment,
) -> dict[str, Any]:
    completion_tags = tuple(sorted(PERSONA_COMPLETION_TAGS[learner_segment]))
    overview_pair = (
        ("rag_overview", "document_loading")
        if completion_tags == ("rag_overview",)
        else ("rag_overview", completion_tags[0])
    )
    tag_pairs = iter(
        (
            ("document_loading", "text_chunking"),
            ("vector_embedding", "retrieval"),
            ("prompt_assembly", "answer_generation"),
            ("source_attribution_display", "effect_evaluation"),
            overview_pair,
            (
                "retrieval",
                completion_tags[-1] if len(completion_tags) > 1 else "text_chunking",
            ),
            ("vector_embedding", "prompt_assembly"),
            ("source_attribution_display", "effect_evaluation"),
        )
    )
    return {
        "course_title": "RAG delivery",
        "course_goal": "Build and verify one grounded RAG service",
        "course_summary": "Move from source preparation to retrieval evaluation",
        "target_audience": "RAG learner",
        "prerequisite": "Basic computer operation",
        "difficulty_progression": "Concepts to a verified delivery",
        "learning_path_summary": "Complete four delivery stages in order",
        "confidence": 0.8,
        "modules": [
            {
                "module_title": f"Stage {module_index}",
                "module_goal": f"Complete stage {module_index} outcome",
                "chapters": [
                    {
                        "chapter_title": f"Topic {module_index}-{chapter_index}",
                        "chapter_goal": "Produce one verifiable chapter outcome",
                        "key_point": "Grounded RAG concept",
                        "completion_criterion": "The stated outcome can be checked",
                        "knowledge_tags": list(next(tag_pairs)),
                    }
                    for chapter_index in range(1, 3)
                ],
            }
            for module_index in range(1, 5)
        ],
    }


def _compact_node_example() -> dict[str, Any]:
    return {
        "chapter_title": "Grounded retrieval",
        "chapter_goal": "Build one retrieval step with a checkable result",
        "key_point": "Top-K retrieval",
        "lecture_note_requirement": "Explain how indexing and retrieval connect",
        "hands_on_requirement": "Run a query and return the matched source",
        "tiered_practice_requirement": "Progress from one query to filtered retrieval",
        "quiz_requirement": "Check retrieval, ranking, and source understanding",
        "expected_deliverable": "A working retrieval result",
        "acceptance_criterion": "The result contains relevant text and its source",
        "knowledge_tag": "retrieval",
    }


def _difficulty_for_segment(learner_segment: LearnerSegment) -> str:
    return {
        "beginner": "foundational",
        "backend_developer": "intermediate",
        "knowledge_operator": "intermediate",
    }[learner_segment]


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


_KNOWLEDGE_TAGS: tuple[KnowledgeTag, ...] = (
    "rag_overview",
    "document_loading",
    "text_chunking",
    "vector_embedding",
    "retrieval",
    "prompt_assembly",
    "answer_generation",
    "source_attribution_display",
    "effect_evaluation",
    "service_deployment",
    "knowledge_operations",
    "permission_boundaries",
)
