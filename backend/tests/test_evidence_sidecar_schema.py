from __future__ import annotations

from dataclasses import dataclass

import pytest
from pydantic import BaseModel

from app.schemas.evidence_sidecar import (
    ArtifactEvidenceBinding,
    CanonicalChunkRef,
    ConsumptionAttemptChain,
    ConsumptionReceiptSummary,
    GroundingRequestProjection,
    RequiredPointChunkBinding,
    RequiredPointDefinition,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_generation_manifest import (
    ASSESSMENT_DIMENSION_ORDER,
    DispatchClassificationError,
    build_formal_generation_unit_manifest,
    classify_provider_dispatch,
)
from app.services.evidence_validator import _canonical_sha256 as validator_sha256


SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


class NestedDefaults(BaseModel):
    name: str = "默认"
    optional: str | None = None
    ordered: list[str] = ["甲", "乙"]


@dataclass(frozen=True)
class NestedDataclass:
    value: str
    optional: int | None = None


def _chunk_ref(chunk_id: str = "knowledge://rag#chunk-1") -> CanonicalChunkRef:
    return CanonicalChunkRef(
        knowledge_base_id="rag-demo",
        knowledge_base_version="2026-07-18",
        chunk_id=chunk_id,
        chunk_version=SHA_A,
        source_path="app/data/knowledge_base/rag_knowledge_base_demo.md",
        heading_path=("RAG", "检索"),
        occurrence_index=1,
        identity_version="phase6.chunk.identity.v1",
        parser_version="markdown.v1",
        source_version="sha256:source",
        content_sha256=SHA_B,
    )


def test_canonical_hash_matches_existing_validator_semantics_for_frozen_inputs():
    values = [
        {"default": None, "unicode": "中文 / RAG"},
        {"ordered": ["third", "first", "second"]},
        NestedDefaults().model_dump(mode="json"),
        {"nested": {"model": NestedDefaults().model_dump(mode="json")}},
        {"dataclass": {"value": "事实", "optional": None}},
    ]

    for value in values:
        assert canonical_sha256(value) == validator_sha256(value)

    assert canonical_sha256(NestedDefaults()) == validator_sha256(
        NestedDefaults().model_dump(mode="json")
    )
    assert canonical_sha256(NestedDataclass("事实")) == validator_sha256(
        {"value": "事实", "optional": None}
    )


def test_canonical_hash_preserves_list_order_and_rejects_unordered_sets():
    assert canonical_sha256(["a", "b"]) != canonical_sha256(["b", "a"])
    with pytest.raises(TypeError, match="unordered collection"):
        canonical_sha256({"a", "b"})


def test_grounding_projection_and_receipt_contracts_are_frozen_and_private():
    chunk_ref = _chunk_ref()
    projection = GroundingRequestProjection(
        generation_unit_id="phase4.content.chapter.01.v1",
        required_point_ids=("chapter-01.point-01",),
        required_points=(
            RequiredPointDefinition(
                required_point_id="chapter-01.point-01",
                text="retrieval authority",
            ),
        ),
        point_chunk_bindings=(
            RequiredPointChunkBinding(
                required_point_id="chapter-01.point-01",
                chunk_ids=(chunk_ref.chunk_id,),
            ),
        ),
        missing_point_ids=(),
        canonical_chunk_refs=(chunk_ref,),
        grounding_context_sha256=SHA_C,
    )
    request_hash = canonical_sha256(projection)
    receipt = ConsumptionReceiptSummary(
        generation_unit_id=projection.generation_unit_id,
        invocation_id="invocation-01",
        invocation_mode="test_double",
        invocation_kind="initial",
        logical_attempt_index=1,
        grounding_context_sha256=SHA_C,
        request_grounding_sha256=request_hash,
        final_request_sha256=SHA_A,
        accepted_output_sha256=SHA_B,
        consumed_chunk_refs=(chunk_ref.chunk_id,),
        outcome="accepted",
        physical_dispatch_count=1,
        transport_retry_count=0,
        local_repair_count=0,
        previous_receipt_sha256=None,
        raw_receipt_sha256=SHA_A,
        receipt_sha256=SHA_B,
    )
    chain = ConsumptionAttemptChain(
        generation_unit_id=projection.generation_unit_id,
        receipt_sha256s=(receipt.receipt_sha256,),
        contributing_receipt_sha256=receipt.receipt_sha256,
        chain_sha256=SHA_C,
    )
    binding = ArtifactEvidenceBinding(
        artifact_selector="handout.chapter:01",
        artifact_kind="handout_chapter",
        artifact_version=SHA_A,
        generation_unit_id=projection.generation_unit_id,
        required_point_ids=projection.required_point_ids,
        point_chunk_bindings=projection.point_chunk_bindings,
        missing_point_ids=(),
        canonical_chunk_refs=(chunk_ref,),
        consumed_chunk_refs=(chunk_ref.chunk_id,),
        grounding_request_projection=projection,
        request_grounding_sha256=request_hash,
        attempt_chain_sha256=chain.chain_sha256,
        contributing_receipt_sha256=chain.contributing_receipt_sha256,
    )

    assert "contributes_to_artifact" not in receipt.model_fields
    assert "is_contributor" not in receipt.model_fields
    assert binding.contributing_receipt_sha256 == chain.contributing_receipt_sha256
    with pytest.raises(Exception):
        receipt.generation_unit_id = "rewritten"


def test_formal_generation_unit_manifest_is_exact_unique_and_deterministic():
    units = build_formal_generation_unit_manifest()

    assert len(units) == 22
    assert len({unit.generation_unit_id for unit in units}) == 22
    assert len({unit.artifact_selector for unit in units}) == 22
    assert [unit.unit_kind for unit in units].count("planning_structure") == 1
    assert [unit.unit_kind for unit in units].count("planning_node") == 8
    assert [unit.unit_kind for unit in units].count("content_chapter") == 8
    assert [unit.unit_kind for unit in units].count("assessment_item") == 4
    assert [unit.unit_kind for unit in units].count("practice_guide") == 1
    assert tuple(
        unit.assessment_dimension
        for unit in units
        if unit.unit_kind == "assessment_item"
    ) == ASSESSMENT_DIMENSION_ORDER
    assert units == build_formal_generation_unit_manifest()


def test_dispatch_classification_is_exhaustive_exclusive_and_correction_is_manifested():
    units = build_formal_generation_unit_manifest()
    planning_structure = units[0]

    assert (
        classify_provider_dispatch(
            agent_key=planning_structure.agent_key,
            generation_unit_id=planning_structure.generation_unit_id,
        )
        == "evidence"
    )
    for agent_key in ("diagnosis", "review", "decision"):
        assert classify_provider_dispatch(agent_key=agent_key) == "non_evidence"
    for agent_key in (
        "target_recognition",
        "retrieval",
        "evidence_sidecar",
        "completed",
    ):
        assert classify_provider_dispatch(agent_key=agent_key) == "zero_dispatch"

    correction_unit = "phase4.correction.handout.chapter.01.attempt.01.v1"
    with pytest.raises(DispatchClassificationError, match="unmanifested correction"):
        classify_provider_dispatch(
            agent_key="quality_correction",
            generation_unit_id=correction_unit,
        )
    assert (
        classify_provider_dispatch(
            agent_key="quality_correction",
            generation_unit_id=correction_unit,
            evidence_correction_unit_ids=frozenset({correction_unit}),
        )
        == "evidence"
    )

    with pytest.raises(DispatchClassificationError, match="unclassified"):
        classify_provider_dispatch(agent_key="new_hidden_stage")
    with pytest.raises(DispatchClassificationError, match="generation unit"):
        classify_provider_dispatch(agent_key="planning")
    with pytest.raises(DispatchClassificationError, match="does not own"):
        classify_provider_dispatch(
            agent_key="course_generation",
            generation_unit_id=planning_structure.generation_unit_id,
        )
