from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from app.schemas.evidence_sidecar import GroundingRequestProjection
from app.schemas.personalized_rag import (
    RagLearningPath,
    RagLearningPathNode,
    RagResourcePackage,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_generation_manifest import (
    ASSESSMENT_DIMENSION_ORDER,
    build_formal_generation_unit_manifest,
)
from app.services.evidence_sidecar_service import (
    EvidenceSidecarIntegrityError,
    audit_persisted_sidecar_authority,
    build_evidence_sidecar,
    build_phase4_artifact_identities,
    validate_evidence_sidecar,
)
from app.services.generation_evidence_trace import (
    GenerationEvidenceTrace,
    build_retrieval_authority_snapshot,
)
from app.services.grounding_transport_service import (
    GroundingConsumptionReceipt,
    build_grounding_transport,
)
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase, PARSER_VERSION
from app.services.personalized_rag_resource_service import build_rule_rag_package


def _verified_knowledge_base(tmp_path):
    source = "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n"
    source_path = tmp_path / "rag.md"
    source_path.write_text(source, encoding="utf-8")
    normalized = "\n".join(
        line.rstrip()
        for line in source.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    )
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "task3-rag-kb",
                "manifest_version": "task3-rag-kb-v1",
                "parser_version": PARSER_VERSION,
                "sources": [
                    {
                        "source_path": "rag.md",
                        "source_version": "rag-source-v1",
                        "source_sha256": hashlib.sha256(
                            normalized.encode("utf-8")
                        ).hexdigest(),
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    knowledge_base = MarkdownKnowledgeBase(root_path=tmp_path)
    result = knowledge_base.search(query="retrieved evidence", top_k=1)
    assert result.manifest_status == "verified"
    assert len(result.retrieved_chunks) == 1
    return knowledge_base, result


def _formal_package() -> RagResourcePackage:
    package = build_rule_rag_package("backend_developer")
    chapters = tuple(package.handout.chapters)
    nodes = tuple(
        RagLearningPathNode(
            node_id=chapter.chapter_id,
            title=chapter.title,
            goal=chapter.learning_objectives[0],
            knowledge_tags=chapter.knowledge_tags,
            required_deliverable=f"deliverable-{index:02d}",
            completion_criteria=f"complete-{index:02d}-with-evidence",
            recommended_minutes=30,
            next_node_id=(
                chapters[index].chapter_id if index < len(chapters) else None
            ),
        )
        for index, chapter in enumerate(chapters, start=1)
    )
    selected_items = tuple(
        next(
            item
            for item in package.assessment.items
            if item.assessment_dimension == dimension
        )
        for dimension in ASSESSMENT_DIMENSION_ORDER
    )
    return RagResourcePackage.model_validate(
        {
            **package.model_dump(mode="json"),
            "assessment": {
                **package.assessment.model_dump(mode="json"),
                "items": [item.model_dump(mode="json") for item in selected_items],
            },
            "learning_path": RagLearningPath(
                learner_segment=package.learning_path.learner_segment,
                resource_source=package.learning_path.resource_source,
                nodes=nodes,
                current_node_id=nodes[0].node_id,
                next_recommendation=package.learning_path.next_recommendation,
            ).model_dump(mode="json"),
        }
    )


def _retrieval_payload(result) -> dict:
    return {
        "knowledge_base_id": result.knowledge_base_id,
        "knowledge_base_version": result.knowledge_base_version,
        "manifest_status": result.manifest_status,
        "manifest_reasons": list(result.manifest_reasons),
        "retrieved_chunks": [chunk.to_dict() for chunk in result.retrieved_chunks],
    }


def _sealed_trace(
    *,
    task_id: int,
    result,
    missing_unit_id: str | None = None,
    superseded_unit_id: str | None = None,
):
    retrieval = _retrieval_payload(result)
    authority_snapshot = build_retrieval_authority_snapshot(retrieval)
    trace = GenerationEvidenceTrace.start(
        task_id=task_id,
        execution_id=f"task:{task_id}:task3",
        retrieval_identity_set=authority_snapshot.retrieval_identity_set,
        retrieval_authority=authority_snapshot,
    )
    output_hashes: dict[str, str] = {}
    for definition in build_formal_generation_unit_manifest():
        point_id = f"{definition.generation_unit_id}.point.01"
        missing = definition.generation_unit_id == missing_unit_id
        transport = build_grounding_transport(
            task_id=task_id,
            retrieval_identity_sha256=trace.retrieval_identity_sha256,
            generation_unit_id=definition.generation_unit_id,
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            required_point_ids=(point_id,),
            required_point_text_by_id={point_id: "retrieved evidence"},
            supporting_chunk_ids_by_required_point={
                point_id: () if missing else (result.retrieved_chunks[0].chunk_id,)
            },
            canonical_chunks=() if missing else tuple(result.retrieved_chunks),
        )
        trace = trace.register_generation_unit(
            agent_key=definition.agent_key,
            artifact_kind={
                "planning_structure": "learning_path",
                "planning_node": "learning_path_node",
                "content_chapter": "handout_chapter",
                "assessment_item": "assessment_item",
                "practice_guide": "practice_guide",
            }[definition.unit_kind],
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            projection=transport.projection,
        )
        output_hash = canonical_sha256(
            {"generation_unit_id": definition.generation_unit_id, "output": "accepted"}
        )
        output_hashes[definition.generation_unit_id] = output_hash
        receipt = GroundingConsumptionReceipt(
            task_id=task_id,
            retrieval_identity_sha256=trace.retrieval_identity_sha256,
            agent_key=definition.agent_key,
            generation_unit_id=definition.generation_unit_id,
            invocation_id=f"{definition.generation_unit_id}:initial",
            invocation_mode="rule_fallback" if missing else "test_double",
            invocation_kind="fallback" if missing else "initial",
            logical_attempt_index=1,
            grounding_context_sha256=transport.projection.grounding_context_sha256,
            request_grounding_sha256=canonical_sha256(transport.projection),
            final_request_sha256=canonical_sha256(
                {"generation_unit_id": definition.generation_unit_id, "request": 1}
            ),
            accepted_output_sha256=output_hash,
            consumed_chunk_refs=(
                () if missing else (result.retrieved_chunks[0].chunk_id,)
            ),
            outcome="missing" if missing else "accepted",
            physical_dispatch_count=0 if missing else 1,
            transport_retry_count=0,
            local_repair_count=0,
            previous_receipt_sha256=None,
        )
        trace = trace.append_receipt(receipt)
        if definition.generation_unit_id == superseded_unit_id:
            corrected_output_hash = canonical_sha256(
                {
                    "generation_unit_id": definition.generation_unit_id,
                    "output": "corrected",
                }
            )
            output_hashes[definition.generation_unit_id] = corrected_output_hash
            trace = trace.append_receipt(
                GroundingConsumptionReceipt(
                    task_id=task_id,
                    retrieval_identity_sha256=trace.retrieval_identity_sha256,
                    agent_key=definition.agent_key,
                    generation_unit_id=definition.generation_unit_id,
                    invocation_id=f"{definition.generation_unit_id}:repair",
                    invocation_mode="test_double",
                    invocation_kind="repair",
                    logical_attempt_index=2,
                    grounding_context_sha256=(
                        transport.projection.grounding_context_sha256
                    ),
                    request_grounding_sha256=canonical_sha256(
                        transport.projection
                    ),
                    final_request_sha256=canonical_sha256(
                        {
                            "generation_unit_id": definition.generation_unit_id,
                            "request": 2,
                        }
                    ),
                    accepted_output_sha256=corrected_output_hash,
                    consumed_chunk_refs=(
                        ()
                        if missing
                        else (result.retrieved_chunks[0].chunk_id,)
                    ),
                    outcome="accepted",
                    physical_dispatch_count=1,
                    transport_retry_count=0,
                    local_repair_count=1,
                    previous_receipt_sha256=receipt.receipt_sha256,
                )
            )
    return trace.seal_final_artifact_outputs(output_hashes), output_hashes


def _rehash_sidecar(
    sidecar,
    *,
    artifact_bindings=None,
    attempt_chains=None,
    receipt_summaries=None,
):
    bindings = tuple(artifact_bindings or sidecar.artifact_bindings)
    chains = tuple(attempt_chains or sidecar.attempt_chains)
    binding_set_sha256 = canonical_sha256(
        {
            "contract_version": "phase6.artifact-binding-set.v1",
            "artifact_bindings": [
                binding.model_dump(mode="json") for binding in bindings
            ],
        }
    )
    updated = sidecar.model_copy(
        update={
            "artifact_bindings": bindings,
            "attempt_chains": chains,
            "receipt_summaries": tuple(
                receipt_summaries or sidecar.receipt_summaries
            ),
            "artifact_binding_set_sha256": binding_set_sha256,
        }
    )
    payload = updated.model_dump(mode="python")
    payload.pop("sidecar_sha256")
    return updated.model_copy(update={"sidecar_sha256": canonical_sha256(payload)})


def test_sidecar_builds_22_exact_package_bindings_and_safe_audit_ledgers(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    package = _formal_package()
    trace, output_hashes = _sealed_trace(task_id=41, result=result)

    build = build_evidence_sidecar(
        task_id=41,
        course_id=73,
        package=package,
        trace=trace,
        authority=authority,
    )
    sidecar = build.sidecar
    identities = build_phase4_artifact_identities(package)

    assert len(sidecar.artifact_bindings) == 22
    assert tuple(binding.artifact_selector for binding in sidecar.artifact_bindings) == tuple(
        identity.artifact_selector for identity in identities
    )
    assert sidecar.artifact_bindings[1].artifact_selector == (
        f"learning_path.node:{package.learning_path.nodes[0].node_id}"
    )
    assert sidecar.artifact_bindings[9].artifact_selector == (
        f"handout.chapter:{package.handout.chapters[0].chapter_id}"
    )
    assert sidecar.artifact_bindings[17].artifact_selector == (
        f"assessment.item:{package.assessment.items[0].item_id}"
    )
    assert sidecar.artifact_bindings[-1].artifact_selector == "practice_guide:01"
    assert all(
        binding.artifact_version != output_hashes[binding.generation_unit_id]
        for binding in sidecar.artifact_bindings
    )
    assert all(
        summary.raw_receipt_sha256 in chain.receipt_sha256s
        for summary, chain in zip(
            sidecar.receipt_summaries, sidecar.attempt_chains, strict=True
        )
    )
    assert all(
        tuple(ref.chunk_id for ref in binding.canonical_chunk_refs)
        == binding.consumed_chunk_refs
        for binding in sidecar.artifact_bindings
    )
    retrieved_chunk_ids = {
        identity.removeprefix("chunk:").rsplit("@", 1)[0]
        for identity in sidecar.retrieval_identity_set
        if identity.startswith("chunk:")
    }
    for binding in sidecar.artifact_bindings:
        used = {ref.chunk_id for ref in binding.canonical_chunk_refs}
        consumed = set(binding.consumed_chunk_refs)
        assert used.issubset(consumed)
        assert consumed.issubset(retrieved_chunk_ids)
    binding_union = {
        ref.chunk_id
        for binding in sidecar.artifact_bindings
        for ref in binding.canonical_chunk_refs
    }
    assert {ref.chunk_id for ref in sidecar.used_chunk_refs} == binding_union
    assert sidecar.missing_point_ids == ()
    serialized = json.dumps(sidecar.model_dump(mode="json"), ensure_ascii=False).lower()
    for forbidden in (
        '"prompt"',
        '"messages"',
        '"provider_response"',
        '"content"',
        '"api_key"',
        '"deck"',
        '"slide_binding"',
    ):
        assert forbidden not in serialized
    persisted = type(sidecar).model_validate(sidecar.model_dump(mode="json"))
    audit_persisted_sidecar_authority(persisted, authority=authority)


def test_incomplete_coverage_commits_missing_points_without_placeholder_refs(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    package = _formal_package()
    missing_unit = "phase4.content.chapter.01.v1"
    trace, _ = _sealed_trace(
        task_id=42,
        result=result,
        missing_unit_id=missing_unit,
    )

    sidecar = build_evidence_sidecar(
        task_id=42,
        course_id=74,
        package=package,
        trace=trace,
        authority=authority,
    ).sidecar

    missing_binding = next(
        binding
        for binding in sidecar.artifact_bindings
        if binding.generation_unit_id == missing_unit
    )
    assert missing_binding.missing_point_ids == (f"{missing_unit}.point.01",)
    assert missing_binding.consumed_chunk_refs == ()
    assert missing_binding.canonical_chunk_refs == ()
    assert f"{missing_unit}.point.01" in sidecar.missing_point_ids
    assert "placeholder" not in json.dumps(sidecar.model_dump(mode="json")).lower()


def test_sidecar_rejects_task_retrieval_and_actual_input_authority_mismatch(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    package = _formal_package()
    trace, _ = _sealed_trace(task_id=43, result=result)

    with pytest.raises(EvidenceSidecarIntegrityError, match="task mismatch"):
        build_evidence_sidecar(
            task_id=44,
            course_id=75,
            package=package,
            trace=trace,
            authority=authority,
        )

    bad_identity = replace(
        trace,
        retrieval_identity_set=(*trace.retrieval_identity_set, "chunk:forged@" + "a" * 64),
    )
    with pytest.raises(EvidenceSidecarIntegrityError, match="retrieval identity"):
        build_evidence_sidecar(
            task_id=43,
            course_id=75,
            package=package,
            trace=bad_identity,
            authority=authority,
        )

    assert trace.retrieval_authority is not None
    first = trace.retrieval_authority.chunks[0]
    forged_snapshot = replace(
        trace.retrieval_authority,
        chunks=(replace(first, content=first.content + " tampered"),),
    )
    forged_trace = replace(trace, retrieval_authority=forged_snapshot)
    with pytest.raises(EvidenceSidecarIntegrityError, match="content hash"):
        build_evidence_sidecar(
            task_id=43,
            course_id=75,
            package=package,
            trace=forged_trace,
            authority=authority,
        )


def test_package_artifact_versions_are_stable_and_do_not_scan_display_text():
    package = _formal_package()
    identities = build_phase4_artifact_identities(package)
    repeated = build_phase4_artifact_identities(
        RagResourcePackage.model_validate(package.model_dump(mode="json"))
    )

    assert identities == repeated
    assert tuple(item.generation_unit_id for item in identities) == tuple(
        item.generation_unit_id for item in build_formal_generation_unit_manifest()
    )
    assert len({item.artifact_selector for item in identities}) == 22
    assert len({item.artifact_version for item in identities}) == 22
    assert all(isinstance(item.artifact_version, str) for item in identities)
    assert all(len(item.artifact_version) == 64 for item in identities)


def test_completed_sidecar_request_grounding_replay_detects_markdown_drift(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    package = _formal_package()
    trace, _ = _sealed_trace(task_id=45, result=result)
    persisted = build_evidence_sidecar(
        task_id=45,
        course_id=76,
        package=package,
        trace=trace,
        authority=authority,
    ).sidecar

    audit_persisted_sidecar_authority(persisted, authority=authority)
    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nTampered authority content.\n",
        encoding="utf-8",
    )

    with pytest.raises(EvidenceSidecarIntegrityError, match="canonical authority"):
        audit_persisted_sidecar_authority(persisted, authority=authority)


def test_sidecar_rejects_cross_unit_contributor_and_forged_actual_used_mapping(
    tmp_path,
):
    authority, result = _verified_knowledge_base(tmp_path)
    sidecar = build_evidence_sidecar(
        task_id=46,
        course_id=77,
        package=_formal_package(),
        trace=_sealed_trace(task_id=46, result=result)[0],
        authority=authority,
    ).sidecar

    first, second, *remaining = sidecar.artifact_bindings
    cross_unit = first.model_copy(
        update={
            "contributing_receipt_sha256": second.contributing_receipt_sha256,
        }
    )
    forged_cross_unit = _rehash_sidecar(
        sidecar,
        artifact_bindings=(cross_unit, second, *remaining),
    )
    with pytest.raises(
        EvidenceSidecarIntegrityError,
        match="non-contributing receipt",
    ):
        validate_evidence_sidecar(forged_cross_unit)

    projection = first.grounding_request_projection
    missing_projection = GroundingRequestProjection(
        generation_unit_id=projection.generation_unit_id,
        required_point_ids=projection.required_point_ids,
        required_points=projection.required_points,
        point_chunk_bindings=(),
        missing_point_ids=projection.required_point_ids,
        canonical_chunk_refs=(),
        renderer_version=projection.renderer_version,
        grounding_context_sha256=projection.grounding_context_sha256,
    )
    forged_mapping = first.model_copy(
        update={
            "grounding_request_projection": missing_projection,
            "request_grounding_sha256": canonical_sha256(missing_projection),
        }
    )
    forged_actual_used = _rehash_sidecar(
        sidecar,
        artifact_bindings=(forged_mapping, second, *remaining),
    )
    with pytest.raises(
        EvidenceSidecarIntegrityError,
        match="schema invariant",
    ):
        validate_evidence_sidecar(forged_actual_used)


def test_sidecar_rejects_cross_unit_or_duplicate_attempt_chains(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    sidecar = build_evidence_sidecar(
        task_id=47,
        course_id=78,
        package=_formal_package(),
        trace=_sealed_trace(task_id=47, result=result)[0],
        authority=authority,
    ).sidecar
    first, second, *remaining = sidecar.attempt_chains
    cross_payload = {
        "contract_version": first.contract_version,
        "generation_unit_id": first.generation_unit_id,
        "receipt_sha256s": second.receipt_sha256s,
        "contributing_receipt_sha256": second.contributing_receipt_sha256,
    }
    cross_chain = first.model_copy(
        update={
            **cross_payload,
            "chain_sha256": canonical_sha256(cross_payload),
        }
    )
    with pytest.raises(
        EvidenceSidecarIntegrityError,
        match="receipts do not match the generation unit",
    ):
        validate_evidence_sidecar(
            _rehash_sidecar(
                sidecar,
                attempt_chains=(cross_chain, second, *remaining),
            )
        )

    with pytest.raises(
        EvidenceSidecarIntegrityError,
        match="exact manifest",
    ):
        validate_evidence_sidecar(
            _rehash_sidecar(
                sidecar,
                attempt_chains=(first, first, *remaining),
            )
        )


def test_sidecar_rejects_noncontributor_grounding_from_another_unit(tmp_path):
    authority, result = _verified_knowledge_base(tmp_path)
    superseded_unit_id = "phase4.planning.structure.v1"
    sidecar = build_evidence_sidecar(
        task_id=48,
        course_id=79,
        package=_formal_package(),
        trace=_sealed_trace(
            task_id=48,
            result=result,
            superseded_unit_id=superseded_unit_id,
        )[0],
        authority=authority,
    ).sidecar
    summaries = list(sidecar.receipt_summaries)
    superseded_index = next(
        index
        for index, summary in enumerate(summaries)
        if summary.generation_unit_id == superseded_unit_id
        and summary.logical_attempt_index == 1
    )
    other_binding = sidecar.artifact_bindings[1]
    forged_summary = summaries[superseded_index].model_copy(
        update={
            "grounding_context_sha256": (
                other_binding.grounding_request_projection.grounding_context_sha256
            ),
            "request_grounding_sha256": other_binding.request_grounding_sha256,
        }
    )
    summary_payload = forged_summary.model_dump(mode="python")
    summary_payload.pop("receipt_sha256")
    summaries[superseded_index] = forged_summary.model_copy(
        update={"receipt_sha256": canonical_sha256(summary_payload)}
    )

    with pytest.raises(
        EvidenceSidecarIntegrityError,
        match="attempt receipt grounding differs",
    ):
        validate_evidence_sidecar(
            _rehash_sidecar(sidecar, receipt_summaries=tuple(summaries))
        )
