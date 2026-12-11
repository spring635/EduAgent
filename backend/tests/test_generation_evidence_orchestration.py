from __future__ import annotations

from copy import deepcopy

import pytest

from app.agents import mock_orchestrator
from app.agents.course_planning_contract import minimal_valid_rag_node
from app.models.course import Course
from app.models.generation import GenerationTask
from app.schemas.evidence_sidecar import (
    CanonicalChunkRef,
    GroundingRequestProjection,
    RequiredPointChunkBinding,
    RequiredPointDefinition,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_evidence_trace import GenerationEvidenceTrace
from app.services.grounding_transport_service import GroundingConsumptionReceipt


def _planning_output() -> dict:
    return {
        "course_title": "RAG",
        "course_summary": "formal structure",
        "modules": [
            {
                "module_index": module_index,
                "module_title": f"module-{module_index}",
                "chapters": [
                    {
                        "chapter_id": f"chapter-{module_index}-{chapter_index}",
                        "chapter_index": chapter_index,
                        "chapter_title": f"chapter-{module_index}-{chapter_index}",
                    }
                    for chapter_index in (1, 2)
                ],
            }
            for module_index in range(1, 5)
        ],
    }


def _assessment_output() -> dict:
    dimensions = (
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    )
    quiz = [
        {
            "question_id": f"question-{index}",
            "assessment_dimension": dimension,
            "question": dimension,
        }
        for index, dimension in enumerate(dimensions[:3], start=1)
    ]
    short = [
        {
            "question_id": "question-4",
            "assessment_dimension": dimensions[3],
            "question": dimensions[3],
        }
    ]
    ids = [item["question_id"] for item in [*quiz, *short]]
    return {
        "quiz_questions": quiz,
        "short_answer_questions": short,
        "reference_answers": [
            {"item_id": item_id, "answer": f"answer-{item_id}"}
            for item_id in ids
        ],
        "rubrics": [
            {"item_id": item_id, "criteria": [f"rubric-{item_id}"]}
            for item_id in ids
        ],
    }


def test_planning_units_use_exact_ordinal_and_reject_stable_id_drift():
    planning = _planning_output()

    selected = [
        mock_orchestrator._planning_chapter_by_ordinal(planning, ordinal)
        for ordinal in range(1, 9)
    ]

    assert [item["chapter_id"] for item in selected] == [
        "chapter-1-1",
        "chapter-1-2",
        "chapter-2-1",
        "chapter-2-2",
        "chapter-3-1",
        "chapter-3-2",
        "chapter-4-1",
        "chapter-4-2",
    ]
    with pytest.raises(ValueError, match="stable_id_mismatch"):
        mock_orchestrator._replace_planning_chapter_by_ordinal(
            planning,
            1,
            {**selected[0], "chapter_id": "different-id"},
        )


def test_planning_node_artifact_accepts_only_strict_chapter_wrapper():
    chapter = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )

    assert mock_orchestrator._planning_node_artifact(
        {
            "chapter": chapter,
            "source": "llm",
            "fallback_used": False,
        }
    ) == chapter

    with pytest.raises(ValueError):
        mock_orchestrator._planning_node_artifact(_planning_output())
    with pytest.raises(ValueError):
        mock_orchestrator._planning_node_artifact(
            {
                "chapter": {**chapter, "forbidden": True},
                "source": "llm",
                "fallback_used": False,
            }
        )


def test_planning_fallback_observation_is_explicitly_task_and_unit_scoped():
    observation = mock_orchestrator._PlanningStageAuditObservation(task_id=41)

    observation.record_rule_fallback(
        41,
        "phase4.planning.node.01.v1",
        "schema_validation_failed",
    )
    observation.record_rule_fallback(
        41,
        "phase4.planning.node.01.v1",
        "grounded_provider_failed",
    )

    assert observation.fallback_used is True
    assert observation.fallback_generation_unit_ids == [
        "phase4.planning.node.01.v1"
    ]
    assert observation.fallback_reason == "schema_validation_failed"
    with pytest.raises(ValueError, match="planning_stage_audit_scope_mismatch"):
        observation.record_rule_fallback(
            42,
            "phase4.planning.node.02.v1",
            "schema_validation_failed",
        )
    with pytest.raises(ValueError, match="planning_stage_audit_scope_mismatch"):
        observation.record_rule_fallback(
            41,
            "phase4.planning.unapproved.v1",
            "schema_validation_failed",
        )


def test_planning_structure_identity_ignores_later_node_fallback_aggregation():
    initial = {
        **_planning_output(),
        "source": "llm",
        "fallback_used": False,
    }
    mixed = deepcopy(initial)
    mixed["source"] = "fallback"
    mixed["fallback_used"] = True
    mixed["modules"][2]["chapters"][1]["chapter_title"] = "fallback chapter"
    for module in initial["modules"]:
        for chapter in module["chapters"]:
            chapter["chapter_index"] = None

    assert canonical_sha256(
        mock_orchestrator._planning_structure_artifact(initial)
    ) == canonical_sha256(
        mock_orchestrator._planning_structure_artifact(mixed)
    )


def test_assessment_unit_selector_cannot_inherit_other_dimensions_or_companions():
    response = _assessment_output()
    dimensions = (
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    )

    artifacts = [
        mock_orchestrator._assessment_dimension_artifact(
            response,
            dimension=dimension,
        )
        for dimension in dimensions
    ]

    assert [artifact["item"]["question_id"] for artifact in artifacts] == [
        "question-1",
        "question-2",
        "question-3",
        "question-4",
    ]
    for artifact in artifacts:
        item_id = artifact["item"]["question_id"]
        assert artifact["reference_answer"]["item_id"] == item_id
        assert artifact["rubric"]["item_id"] == item_id

    duplicated_dimension = deepcopy(response)
    duplicated_dimension["quiz_questions"].append(
        deepcopy(duplicated_dimension["quiz_questions"][0])
    )
    with pytest.raises(ValueError, match="selector_ambiguous"):
        mock_orchestrator._assessment_dimension_artifact(
            duplicated_dimension,
            dimension="concept_understanding",
        )

    wrong_type = deepcopy(response)
    effect = wrong_type["short_answer_questions"].pop()
    wrong_type["quiz_questions"].append(effect)
    with pytest.raises(ValueError, match="item_type_mismatch"):
        mock_orchestrator._assessment_dimension_artifact(
            wrong_type,
            dimension="effect_evaluation",
        )

    duplicated_companion = deepcopy(response)
    duplicated_companion["reference_answers"].append(
        deepcopy(duplicated_companion["reference_answers"][0])
    )
    with pytest.raises(ValueError, match="companion_ambiguous"):
        mock_orchestrator._assessment_dimension_artifact(
            duplicated_companion,
            dimension="concept_understanding",
        )


def test_assessment_units_with_duplicate_final_ids_fail_instead_of_cross_mapping(
    monkeypatch,
):
    trace = object()

    def fake_grounded_unit(*, definition, **kwargs):
        if definition.unit_kind == "practice_guide":
            artifact = {
                "item_type": "practice_task",
                "item": {"task_id": "practice-1"},
                "reference_answer": {"item_id": "practice-1"},
                "rubric": {"item_id": "practice-1"},
            }
        else:
            artifact = {
                "item_type": (
                    "short_answer"
                    if definition.assessment_dimension == "effect_evaluation"
                    else "quiz"
                ),
                "item": {
                    "question_id": "duplicate-question-id",
                    "assessment_dimension": definition.assessment_dimension,
                },
                "reference_answer": {"item_id": "duplicate-question-id"},
                "rubric": {"item_id": "duplicate-question-id"},
            }
        return mock_orchestrator._GroundedUnitResult(
            response={
                "fallback_used": False,
                "estimated_minutes": 60,
                "difficulty": "beginner",
                "confidence": 0.9,
                "learner_segment": "beginner",
            },
            artifact_output=artifact,
            evidence_trace=trace,
        )

    monkeypatch.setattr(
        mock_orchestrator,
        "_execute_grounded_generation_unit",
        fake_grounded_unit,
    )
    task = GenerationTask(
        id=41,
        user_id=1,
        learning_goal_id=1,
        status="running",
        generation_options={"generation_mode": "full", "course_variant": "formal"},
    )
    course = Course(
        user_id=1,
        title="RAG",
        domain="AI",
        topic="RAG",
        difficulty="beginner",
    )
    chapters = [
        {
            "chapter_id": f"chapter-{index}",
            "chapter_title": f"chapter-{index}",
            "chapter_goal": f"goal-{index}",
            "key_points": [f"point-{index}"],
            "difficulty": "beginner",
        }
        for index in range(1, 9)
    ]

    with pytest.raises(ValueError, match="assessment_item_ids_not_unique"):
        mock_orchestrator._generate_grounded_phase4_rag_assessment_resource(
            task=task,
            course=course,
            chapter_contents=chapters,
            diagnosis={},
            retrieval={},
            evidence_trace=trace,
        )


def _chunk(index: int) -> CanonicalChunkRef:
    return CanonicalChunkRef(
        knowledge_base_id="rag-demo",
        knowledge_base_version="2026-07-18",
        chunk_id=f"knowledge://rag#chunk-{index}",
        chunk_version=f"{index}" * 64,
        source_path="app/data/knowledge_base/rag_knowledge_base_demo.md",
        heading_path=("RAG", f"chapter-{index}"),
        occurrence_index=index,
        identity_version="phase6.chunk.identity.v1",
        parser_version="markdown.v1",
        source_version="source-v1",
        content_sha256=f"{index + 2}" * 64,
    )


def _projection(unit_id: str, point_id: str, chunk: CanonicalChunkRef):
    return GroundingRequestProjection(
        generation_unit_id=unit_id,
        required_point_ids=(point_id,),
        required_points=(
            RequiredPointDefinition(required_point_id=point_id, text=point_id),
        ),
        point_chunk_bindings=(
            RequiredPointChunkBinding(
                required_point_id=point_id,
                chunk_ids=(chunk.chunk_id,),
            ),
        ),
        canonical_chunk_refs=(chunk,),
        grounding_context_sha256=f"{int(chunk.occurrence_index) + 4}" * 64,
    )


def _receipt(
    trace: GenerationEvidenceTrace,
    projection: GroundingRequestProjection,
    output_sha256: str,
):
    return GroundingConsumptionReceipt(
        task_id=trace.task_id,
        retrieval_identity_sha256=trace.retrieval_identity_sha256,
        agent_key="course_generation",
        generation_unit_id=projection.generation_unit_id,
        invocation_id=f"invocation:{projection.generation_unit_id}",
        invocation_mode="test_double",
        invocation_kind="initial",
        logical_attempt_index=1,
        grounding_context_sha256=projection.grounding_context_sha256,
        request_grounding_sha256=canonical_sha256(projection),
        final_request_sha256="f" * 64,
        accepted_output_sha256=output_sha256,
        consumed_chunk_refs=(projection.canonical_chunk_refs[0].chunk_id,),
        outcome="accepted",
        physical_dispatch_count=1,
        transport_retry_count=0,
        local_repair_count=0,
        previous_receipt_sha256=None,
    )


def test_two_artifact_units_cannot_cross_contaminate_consumed_chunks():
    first_chunk = _chunk(1)
    second_chunk = _chunk(2)
    first_projection = _projection(
        "phase4.content.chapter.01.v1",
        "chapter-01.point-01",
        first_chunk,
    )
    second_projection = _projection(
        "phase4.content.chapter.02.v1",
        "chapter-02.point-01",
        second_chunk,
    )
    trace = GenerationEvidenceTrace.start(
        task_id=41,
        execution_id="two-artifact-units",
        retrieval_identity_set=("retrieval-one", "retrieval-two"),
    )
    for index, projection in enumerate(
        (first_projection, second_projection),
        start=1,
    ):
        trace = trace.register_generation_unit(
            agent_key="course_generation",
            artifact_kind="handout_chapter",
            artifact_selector=f"handout.chapter:{index:02d}",
            artifact_intent=f"formal handout chapter {index:02d}",
            projection=projection,
        )
    first_output = "a" * 64
    second_output = "b" * 64
    trace = trace.append_receipt(
        _receipt(trace, first_projection, first_output)
    ).append_receipt(
        _receipt(trace, second_projection, second_output)
    )
    trace = trace.seal_final_artifact_outputs(
        {
            first_projection.generation_unit_id: first_output,
            second_projection.generation_unit_id: second_output,
        }
    )

    first_binding = trace.build_artifact_binding(
        generation_unit_id=first_projection.generation_unit_id,
        artifact_version=first_output,
    )
    second_binding = trace.build_artifact_binding(
        generation_unit_id=second_projection.generation_unit_id,
        artifact_version=second_output,
    )

    assert first_binding.canonical_chunk_refs == (first_chunk,)
    assert second_binding.canonical_chunk_refs == (second_chunk,)
    assert {
        ref.chunk_id for ref in first_binding.canonical_chunk_refs
    }.isdisjoint(
        ref.chunk_id for ref in second_binding.canonical_chunk_refs
    )
