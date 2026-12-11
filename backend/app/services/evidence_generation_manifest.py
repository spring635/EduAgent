from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


DispatchClass = Literal["evidence", "non_evidence", "zero_dispatch"]
UnitKind = Literal[
    "planning_structure",
    "planning_node",
    "content_chapter",
    "assessment_item",
    "practice_guide",
]
AssessmentDimension = Literal[
    "concept_understanding",
    "implementation_configuration",
    "troubleshooting",
    "effect_evaluation",
]

ASSESSMENT_DIMENSION_ORDER: tuple[AssessmentDimension, ...] = (
    "concept_understanding",
    "implementation_configuration",
    "troubleshooting",
    "effect_evaluation",
)
NON_EVIDENCE_AGENT_KEYS = frozenset({"diagnosis", "review", "decision"})
ZERO_DISPATCH_AGENT_KEYS = frozenset(
    {"target_recognition", "retrieval", "evidence_sidecar", "completed"}
)


class DispatchClassificationError(ValueError):
    pass


@dataclass(frozen=True)
class GenerationUnitDefinition:
    generation_unit_id: str
    agent_key: str
    unit_kind: UnitKind
    artifact_selector: str
    artifact_intent: str
    assessment_dimension: AssessmentDimension | None = None


def build_formal_generation_unit_manifest() -> tuple[GenerationUnitDefinition, ...]:
    units: list[GenerationUnitDefinition] = [
        GenerationUnitDefinition(
            generation_unit_id="phase4.planning.structure.v1",
            agent_key="planning",
            unit_kind="planning_structure",
            artifact_selector="learning_path:root",
            artifact_intent="formal learning-path structure",
        )
    ]
    units.extend(
        GenerationUnitDefinition(
            generation_unit_id=f"phase4.planning.node.{index:02d}.v1",
            agent_key="planning",
            unit_kind="planning_node",
            artifact_selector=f"learning_path.node:{index:02d}",
            artifact_intent=f"formal learning-path node {index:02d}",
        )
        for index in range(1, 9)
    )
    units.extend(
        GenerationUnitDefinition(
            generation_unit_id=f"phase4.content.chapter.{index:02d}.v1",
            agent_key="course_generation",
            unit_kind="content_chapter",
            artifact_selector=f"handout.chapter:{index:02d}",
            artifact_intent=f"formal handout chapter {index:02d}",
        )
        for index in range(1, 9)
    )
    units.extend(
        GenerationUnitDefinition(
            generation_unit_id=f"phase4.assessment.item.{index:02d}.v1",
            agent_key="practice_test",
            unit_kind="assessment_item",
            artifact_selector=f"assessment.item:{dimension}",
            artifact_intent=f"formal assessment item for {dimension}",
            assessment_dimension=dimension,
        )
        for index, dimension in enumerate(ASSESSMENT_DIMENSION_ORDER, start=1)
    )
    units.append(
        GenerationUnitDefinition(
            generation_unit_id="phase4.practice.guide.01.v1",
            agent_key="practice_test",
            unit_kind="practice_guide",
            artifact_selector="practice_guide:01",
            artifact_intent="formal package-local practice guide 01",
        )
    )
    return tuple(units)


def classify_provider_dispatch(
    *,
    agent_key: str,
    generation_unit_id: str | None = None,
    evidence_correction_unit_ids: frozenset[str] = frozenset(),
) -> DispatchClass:
    normalized_key = str(agent_key or "").strip()
    unit_id = str(generation_unit_id or "").strip()

    if normalized_key == "quality_correction":
        if not unit_id or unit_id not in evidence_correction_unit_ids:
            raise DispatchClassificationError("unmanifested correction dispatch")
        return "evidence"
    if normalized_key in NON_EVIDENCE_AGENT_KEYS:
        if unit_id:
            raise DispatchClassificationError(
                "non-evidence dispatch cannot own an artifact generation unit"
            )
        return "non_evidence"
    if normalized_key in ZERO_DISPATCH_AGENT_KEYS:
        if unit_id:
            raise DispatchClassificationError(
                "zero-dispatch stage cannot own a generation unit"
            )
        return "zero_dispatch"

    units_by_id = {
        unit.generation_unit_id: unit
        for unit in build_formal_generation_unit_manifest()
    }
    evidence_agent_keys = {unit.agent_key for unit in units_by_id.values()}
    if normalized_key in evidence_agent_keys:
        if not unit_id:
            raise DispatchClassificationError(
                "generation unit is required for an evidence dispatch"
            )
        unit = units_by_id.get(unit_id)
        if unit is None:
            raise DispatchClassificationError("unclassified generation unit")
        if unit.agent_key != normalized_key:
            raise DispatchClassificationError(
                f"agent key {normalized_key} does not own generation unit {unit_id}"
            )
        return "evidence"

    raise DispatchClassificationError(f"unclassified Provider stage: {normalized_key}")
