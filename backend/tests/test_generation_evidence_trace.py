from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from pydantic import ValidationError

from app.schemas.evidence_sidecar import (
    ArtifactEvidenceBinding,
    CanonicalChunkRef,
    GroundingRequestProjection,
    RequiredPointChunkBinding,
    RequiredPointDefinition,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_evidence_trace import (
    EvidenceTraceIntegrityError,
    GenerationEvidenceTrace,
)
from app.services.grounding_transport_service import GroundingConsumptionReceipt


SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64
SHA_D = "d" * 64
SHA_E = "e" * 64
UNIT_ID = "phase4.content.chapter.01.v1"
ARTIFACT_SELECTOR = "handout.chapter:01"
CORRECTION_UNIT_ID = "phase4.assessment.item.01.v1"
CORRECTION_ARTIFACT_SELECTOR = "assessment.item:concept_understanding"
RETRIEVAL_IDENTITIES = (
    "rag-demo@2026-07-18:knowledge://rag#chunk-1@v1",
)


def _projection(*, generation_unit_id: str = UNIT_ID) -> GroundingRequestProjection:
    chunk = CanonicalChunkRef(
        knowledge_base_id="rag-demo",
        knowledge_base_version="2026-07-18",
        chunk_id="knowledge://rag#chunk-1",
        chunk_version=SHA_A,
        source_path="app/data/knowledge_base/rag_knowledge_base_demo.md",
        heading_path=("RAG", "retrieval"),
        occurrence_index=1,
        identity_version="phase6.chunk.identity.v1",
        parser_version="markdown.v1",
        source_version="sha256:source",
        content_sha256=SHA_B,
    )
    return GroundingRequestProjection(
        generation_unit_id=generation_unit_id,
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
                chunk_ids=(chunk.chunk_id,),
            ),
        ),
        canonical_chunk_refs=(chunk,),
        grounding_context_sha256=SHA_C,
    )


def _new_trace(*, task_id: int = 41, execution_id: str = "execution-01"):
    return GenerationEvidenceTrace.start(
        task_id=task_id,
        execution_id=execution_id,
        retrieval_identity_set=RETRIEVAL_IDENTITIES,
    ).register_generation_unit(
        agent_key="course_generation",
        artifact_kind="handout_chapter",
        artifact_selector=ARTIFACT_SELECTOR,
        artifact_intent="formal handout chapter 01",
        projection=_projection(),
    )


def _new_correction_trace():
    projection = _projection(generation_unit_id=CORRECTION_UNIT_ID)
    return GenerationEvidenceTrace.start(
        task_id=41,
        execution_id="execution-correction",
        retrieval_identity_set=RETRIEVAL_IDENTITIES,
    ).register_generation_unit(
        agent_key="practice_test",
        artifact_kind="assessment_item",
        artifact_selector=CORRECTION_ARTIFACT_SELECTOR,
        artifact_intent="formal assessment item for concept_understanding",
        projection=projection,
    )


def _receipt(
    trace: GenerationEvidenceTrace,
    *,
    invocation_id: str,
    invocation_kind: str = "initial",
    logical_attempt_index: int = 1,
    outcome: str = "accepted",
    accepted_output_sha256: str | None = SHA_D,
    previous_receipt_sha256: str | None = None,
    task_id: int | None = None,
    retrieval_identity_sha256: str | None = None,
    agent_key: str = "course_generation",
    projection: GroundingRequestProjection | None = None,
    consumed_chunk_refs: tuple[str, ...] | None = None,
) -> GroundingConsumptionReceipt:
    projection = projection or _projection()
    return GroundingConsumptionReceipt(
        task_id=trace.task_id if task_id is None else task_id,
        retrieval_identity_sha256=(
            trace.retrieval_identity_sha256
            if retrieval_identity_sha256 is None
            else retrieval_identity_sha256
        ),
        agent_key=agent_key,
        generation_unit_id=projection.generation_unit_id,
        invocation_id=invocation_id,
        invocation_mode="test_double",
        invocation_kind=invocation_kind,
        logical_attempt_index=logical_attempt_index,
        grounding_context_sha256=projection.grounding_context_sha256,
        request_grounding_sha256=canonical_sha256(projection),
        final_request_sha256=SHA_A,
        accepted_output_sha256=accepted_output_sha256,
        consumed_chunk_refs=(
            consumed_chunk_refs
            if consumed_chunk_refs is not None
            else (projection.canonical_chunk_refs[0].chunk_id,)
        ),
        outcome=outcome,
        physical_dispatch_count=1,
        transport_retry_count=0,
        local_repair_count=0,
        previous_receipt_sha256=previous_receipt_sha256,
    )


def test_trace_rejects_task_and_retrieval_identity_mismatch():
    trace = _new_trace()
    trace.assert_identity(
        task_id=41,
        retrieval_identity_set=RETRIEVAL_IDENTITIES,
    )

    with pytest.raises(EvidenceTraceIntegrityError, match="task mismatch"):
        trace.assert_identity(
            task_id=42,
            retrieval_identity_set=RETRIEVAL_IDENTITIES,
        )
    with pytest.raises(EvidenceTraceIntegrityError, match="retrieval identity mismatch"):
        trace.assert_identity(
            task_id=41,
            retrieval_identity_set=("different@identity",),
        )
    with pytest.raises(EvidenceTraceIntegrityError, match="task mismatch"):
        trace.append_receipt(
            _receipt(trace, invocation_id="wrong-task", task_id=42)
        )
    with pytest.raises(EvidenceTraceIntegrityError, match="retrieval identity mismatch"):
        trace.append_receipt(
            _receipt(
                trace,
                invocation_id="wrong-retrieval",
                retrieval_identity_sha256=SHA_A,
            )
        )


def test_accepted_receipt_can_be_superseded_without_rewriting_immutable_fact():
    original_trace = _new_correction_trace()
    projection = _projection(generation_unit_id=CORRECTION_UNIT_ID)
    initial = _receipt(
        original_trace,
        invocation_id="initial",
        agent_key="practice_test",
        projection=projection,
    )
    initial_hash = initial.receipt_sha256
    after_initial = original_trace.append_receipt(initial)
    correction = _receipt(
        after_initial,
        invocation_id="correction",
        invocation_kind="correction",
        logical_attempt_index=2,
        accepted_output_sha256=SHA_E,
        previous_receipt_sha256=initial_hash,
        agent_key="quality_correction",
        projection=projection,
    )
    after_correction = after_initial.append_receipt(correction)
    sealed = after_correction.seal_final_artifact_outputs(
        {CORRECTION_UNIT_ID: SHA_E}
    )

    assert original_trace.receipts == ()
    assert after_initial.receipts == (initial,)
    assert after_correction.receipts == (initial, correction)
    assert initial.receipt_sha256 == initial_hash
    assert initial.outcome == "accepted"
    assert sealed.attempt_chain(CORRECTION_UNIT_ID).contributing_receipt_sha256 == (
        correction.receipt_sha256
    )
    with pytest.raises(
        (FrozenInstanceError, AttributeError, TypeError, ValidationError)
    ):
        initial.outcome = "rejected"


def test_multiple_accepted_receipts_have_one_contributor_and_binding_must_match_it():
    trace = _new_correction_trace()
    projection = _projection(generation_unit_id=CORRECTION_UNIT_ID)
    initial = _receipt(
        trace,
        invocation_id="initial",
        agent_key="practice_test",
        projection=projection,
    )
    trace = trace.append_receipt(initial)
    correction = _receipt(
        trace,
        invocation_id="correction",
        invocation_kind="correction",
        logical_attempt_index=2,
        accepted_output_sha256=SHA_E,
        previous_receipt_sha256=initial.receipt_sha256,
        agent_key="quality_correction",
        projection=projection,
    )
    unsealed = trace.append_receipt(correction)
    trace = unsealed.seal_final_artifact_outputs(
        {CORRECTION_UNIT_ID: SHA_E}
    )
    chain = trace.attempt_chain(CORRECTION_UNIT_ID)
    binding = trace.build_artifact_binding(
        generation_unit_id=CORRECTION_UNIT_ID,
        artifact_version=SHA_E,
    )

    assert chain.receipt_sha256s == (
        initial.receipt_sha256,
        correction.receipt_sha256,
    )
    assert chain.contributing_receipt_sha256 == correction.receipt_sha256
    assert binding.contributing_receipt_sha256 == correction.receipt_sha256
    trace.validate_artifact_binding(binding)

    forged = binding.model_copy(
        update={"contributing_receipt_sha256": initial.receipt_sha256}
    )
    with pytest.raises(EvidenceTraceIntegrityError, match="non-contributing"):
        trace.validate_artifact_binding(forged)
    with pytest.raises(EvidenceTraceIntegrityError, match="chain contributor"):
        unsealed.seal_attempt_chain(
            generation_unit_id=CORRECTION_UNIT_ID,
            contributing_receipt_sha256=SHA_B,
        )


def test_final_artifact_seal_rejects_output_without_an_exact_receipt_hash():
    trace = _new_trace()
    accepted = _receipt(trace, invocation_id="accepted")
    trace = trace.append_receipt(accepted)

    with pytest.raises(EvidenceTraceIntegrityError, match="no matching receipt"):
        trace.seal_final_artifact_outputs({UNIT_ID: SHA_E})

    assert trace.attempt_chains == ()


def test_binding_exposes_only_actual_consumption_but_retains_request_projection():
    first = _projection().canonical_chunk_refs[0]
    second = first.model_copy(
        update={
            "chunk_id": "knowledge://rag#chunk-2",
            "chunk_version": SHA_D,
            "content_sha256": SHA_E,
            "occurrence_index": 2,
        }
    )
    projection = GroundingRequestProjection(
        generation_unit_id=UNIT_ID,
        required_point_ids=("chapter-01.point-01", "chapter-01.point-02"),
        required_points=(
            RequiredPointDefinition(
                required_point_id="chapter-01.point-01",
                text="retrieval authority",
            ),
            RequiredPointDefinition(
                required_point_id="chapter-01.point-02",
                text="generation authority",
            ),
        ),
        point_chunk_bindings=(
            RequiredPointChunkBinding(
                required_point_id="chapter-01.point-01",
                chunk_ids=(first.chunk_id,),
            ),
            RequiredPointChunkBinding(
                required_point_id="chapter-01.point-02",
                chunk_ids=(second.chunk_id,),
            ),
        ),
        canonical_chunk_refs=(first, second),
        grounding_context_sha256=SHA_C,
    )
    trace = GenerationEvidenceTrace.start(
        task_id=41,
        execution_id="execution-two-points",
        retrieval_identity_set=RETRIEVAL_IDENTITIES,
    ).register_generation_unit(
        agent_key="course_generation",
        artifact_kind="handout_chapter",
        artifact_selector=ARTIFACT_SELECTOR,
        artifact_intent="formal handout chapter 01",
        projection=projection,
    )
    receipt = _receipt(
        trace,
        invocation_id="partial-consumption",
        projection=projection,
        consumed_chunk_refs=(first.chunk_id,),
    )
    trace = trace.append_receipt(receipt).seal_final_artifact_outputs(
        {UNIT_ID: SHA_D}
    )

    binding = trace.build_artifact_binding(
        generation_unit_id=UNIT_ID,
        artifact_version=SHA_D,
    )

    assert binding.point_chunk_bindings == (
        RequiredPointChunkBinding(
            required_point_id="chapter-01.point-01",
            chunk_ids=(first.chunk_id,),
        ),
    )
    assert binding.missing_point_ids == ("chapter-01.point-02",)
    assert binding.canonical_chunk_refs == (first,)
    assert binding.grounding_request_projection == projection
    assert binding.request_grounding_sha256 == canonical_sha256(projection)


def test_non_evidence_and_zero_dispatch_stages_cannot_create_artifact_receipts():
    trace = _new_trace()

    for agent_key in ("diagnosis", "review", "decision", "evidence_sidecar"):
        with pytest.raises(
            EvidenceTraceIntegrityError,
            match="cannot create an artifact receipt",
        ):
            trace.append_receipt(
                _receipt(
                    trace,
                    invocation_id=f"forbidden-{agent_key}",
                    agent_key=agent_key,
                )
            )

    with pytest.raises(EvidenceTraceIntegrityError, match="not eligible"):
        trace.append_receipt(
            _receipt(
                trace,
                invocation_id="forbidden-content-correction",
                invocation_kind="correction",
                agent_key="quality_correction",
            )
        )


def test_task_retry_requires_a_new_empty_trace_and_complete_re_registration():
    trace = _new_trace()
    receipt = _receipt(trace, invocation_id="initial")
    trace = trace.append_receipt(receipt).seal_attempt_chain(
        generation_unit_id=UNIT_ID,
        contributing_receipt_sha256=receipt.receipt_sha256,
    )

    retried = GenerationEvidenceTrace.for_retry(
        previous=trace,
        execution_id="execution-02",
    )

    assert retried is not trace
    assert retried.task_id == trace.task_id
    assert retried.retrieval_identity_set == trace.retrieval_identity_set
    assert retried.generation_units == ()
    assert retried.receipts == ()
    assert retried.attempt_chains == ()
    with pytest.raises(EvidenceTraceIntegrityError, match="generation unit is missing"):
        retried.append_receipt(
            _receipt(retried, invocation_id="retry-without-regeneration")
        )
    with pytest.raises(EvidenceTraceIntegrityError, match="new execution id"):
        GenerationEvidenceTrace.for_retry(
            previous=trace,
            execution_id=trace.execution_id,
        )


def test_binding_validation_rejects_a_chain_that_does_not_own_the_contributor():
    trace = _new_trace()
    accepted = _receipt(trace, invocation_id="accepted")
    trace = trace.append_receipt(accepted).seal_attempt_chain(
        generation_unit_id=UNIT_ID,
        contributing_receipt_sha256=accepted.receipt_sha256,
    )
    valid = trace.build_artifact_binding(
        generation_unit_id=UNIT_ID,
        artifact_version=SHA_D,
    )
    forged = ArtifactEvidenceBinding(
        **{
            **valid.model_dump(mode="python"),
            "attempt_chain_sha256": SHA_D,
        }
    )

    with pytest.raises(EvidenceTraceIntegrityError, match="attempt chain mismatch"):
        trace.validate_artifact_binding(forged)
