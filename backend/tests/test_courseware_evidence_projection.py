from __future__ import annotations

import hashlib
import json

import pytest
from pydantic import ValidationError

from app.schemas.courseware_evidence import CoursewareProjectionTrace
from app.schemas.personalized_rag import (
    RagLearningPath,
    RagLearningPathNode,
    RagResourcePackage,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.courseware_evidence_adapter import (
    TaskOwnedEvidenceSidecarRead,
    adapt_courseware_evidence,
)
from app.services.courseware_service import (
    CoursewareProjection,
    build_courseware_deck,
    build_courseware_projection,
)
from app.services.evidence_generation_manifest import (
    ASSESSMENT_DIMENSION_ORDER,
    build_formal_generation_unit_manifest,
)
from app.services.evidence_sidecar_service import build_evidence_sidecar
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
    (tmp_path / "rag.md").write_text(source, encoding="utf-8")
    normalized = "\n".join(
        line.rstrip()
        for line in source.replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
        .split("\n")
    )
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "task5-rag-kb",
                "manifest_version": "task5-rag-kb-v1",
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
    authority = MarkdownKnowledgeBase(root_path=tmp_path)
    result = authority.search(query="retrieved evidence", top_k=1)
    assert result.manifest_status == "verified"
    assert len(result.retrieved_chunks) == 1
    return authority, result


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
    missing_unit_ids: frozenset[str] = frozenset(),
) -> GenerationEvidenceTrace:
    authority_snapshot = build_retrieval_authority_snapshot(
        _retrieval_payload(result)
    )
    trace = GenerationEvidenceTrace.start(
        task_id=task_id,
        execution_id=f"task:{task_id}:task5",
        retrieval_identity_set=authority_snapshot.retrieval_identity_set,
        retrieval_authority=authority_snapshot,
    )
    output_hashes: dict[str, str] = {}
    for definition in build_formal_generation_unit_manifest():
        point_id = f"{definition.generation_unit_id}.point.01"
        missing = definition.generation_unit_id in missing_unit_ids
        transport = build_grounding_transport(
            task_id=task_id,
            retrieval_identity_sha256=trace.retrieval_identity_sha256,
            generation_unit_id=definition.generation_unit_id,
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            required_point_ids=(point_id,),
            required_point_text_by_id={
                point_id: f"Required evidence for {definition.generation_unit_id}"
            },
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
            {
                "generation_unit_id": definition.generation_unit_id,
                "output": "accepted",
            }
        )
        output_hashes[definition.generation_unit_id] = output_hash
        trace = trace.append_receipt(
            GroundingConsumptionReceipt(
                task_id=task_id,
                retrieval_identity_sha256=trace.retrieval_identity_sha256,
                agent_key=definition.agent_key,
                generation_unit_id=definition.generation_unit_id,
                invocation_id=f"{definition.generation_unit_id}:initial",
                invocation_mode="rule_fallback" if missing else "test_double",
                invocation_kind="fallback" if missing else "initial",
                logical_attempt_index=1,
                grounding_context_sha256=(
                    transport.projection.grounding_context_sha256
                ),
                request_grounding_sha256=canonical_sha256(transport.projection),
                final_request_sha256=canonical_sha256(
                    {
                        "generation_unit_id": definition.generation_unit_id,
                        "request": 1,
                    }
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
        )
    return trace.seal_final_artifact_outputs(output_hashes)


def _projection_fixture(tmp_path, *, missing_unit_ids=frozenset()):
    task_id = 501
    course_id = 701
    authority, result = _verified_knowledge_base(tmp_path)
    package = _formal_package()
    sidecar = build_evidence_sidecar(
        task_id=task_id,
        course_id=course_id,
        package=package,
        trace=_sealed_trace(
            task_id=task_id,
            result=result,
            missing_unit_ids=frozenset(missing_unit_ids),
        ),
        authority=authority,
    ).sidecar
    projection = build_courseware_projection(
        package,
        course_difficulty="advanced",
    )
    return authority, package, sidecar, projection


def _chapter_for_tag(package: RagResourcePackage, tag: str):
    return next(
        (index, chapter)
        for index, chapter in enumerate(package.handout.chapters, start=1)
        if tag in chapter.knowledge_tags
    )


def _rehash_trace(trace: CoursewareProjectionTrace, **updates):
    payload = trace.model_dump(mode="python")
    payload.update(updates)
    payload.pop("projection_sha256", None)
    payload["projection_sha256"] = canonical_sha256(payload)
    return CoursewareProjectionTrace.model_validate(payload)


def test_projection_v1_builds_deck_and_exact_companion_trace_in_one_pass():
    package = _formal_package()
    _, loading_chapter = _chapter_for_tag(package, "document_loading")
    _, prompt_chapter = _chapter_for_tag(package, "prompt_assembly")
    _, answer_chapter = _chapter_for_tag(package, "answer_generation")

    projection = build_courseware_projection(package, course_difficulty="advanced")
    compatibility_deck = build_courseware_deck(
        package,
        course_difficulty="advanced",
    )

    assert projection.deck == compatibility_deck
    assert projection.trace.contract_version == "phase5.courseware-projection.v1"
    assert projection.trace.phase4_package_sha256 == canonical_sha256(package)
    assert projection.trace.deck_sha256 == canonical_sha256(projection.deck)
    assert tuple(item.slide_id for item in projection.trace.slides) == tuple(
        slide.slide_id for slide in projection.deck.slides
    )
    assert projection.trace.slides[0].artifact_selectors == ()
    assert projection.trace.slides[4].artifact_selectors == (
        f"handout.chapter:{loading_chapter.chapter_id}",
    )
    assert projection.trace.slides[8].artifact_selectors == tuple(
        dict.fromkeys(
            (
                f"handout.chapter:{prompt_chapter.chapter_id}",
                f"handout.chapter:{answer_chapter.chapter_id}",
            )
        )
    )
    assert projection.trace.slides[13].artifact_selectors[0] == "learning_path:root"
    assert "projection" not in projection.deck.model_dump(mode="json")
    assert all(slide.citations == [] for slide in projection.deck.slides)
    assert projection.deck.evidence_chain_status == "not_enabled"


def test_projection_trace_is_strict_unique_and_hash_bound():
    trace = build_courseware_projection(
        _formal_package(),
        course_difficulty="advanced",
    ).trace
    payload = trace.model_dump(mode="python")
    payload["deck_sha256"] = "f" * 64
    with pytest.raises(ValidationError, match="projection hash mismatch"):
        CoursewareProjectionTrace.model_validate(payload)

    payload = trace.model_dump(mode="python")
    payload["slides"] = (trace.slides[0], *trace.slides[:-1])
    payload["projection_sha256"] = canonical_sha256(
        {key: value for key, value in payload.items() if key != "projection_sha256"}
    )
    with pytest.raises(ValidationError, match="slide ids must be unique"):
        CoursewareProjectionTrace.model_validate(payload)

    with pytest.raises(ValidationError):
        CoursewareProjectionTrace(
            **trace.model_dump(mode="python"),
            raw_slide_body="must-not-enter-the-companion-trace",
        )


def test_read_only_adapter_exposes_only_canonical_verified_projection_citations(
    tmp_path,
):
    authority, _package, sidecar, projection = _projection_fixture(tmp_path)
    original_deck = projection.deck.model_dump(mode="json")
    original_sidecar = sidecar.model_dump(mode="json")

    overlay = adapt_courseware_evidence(
        projection=projection,
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )

    assert overlay.status == "supported"
    assert overlay.slides[0].status == "not_available"
    assert overlay.slides[0].citations == ()
    chapter_slide = overlay.slides[4]
    assert chapter_slide.status == "supported"
    assert len(chapter_slide.citations) == 1
    citation = chapter_slide.citations[0]
    assert citation.verification_status == "verified"
    assert citation.chunk_id == sidecar.used_chunk_refs[0].chunk_id
    assert citation.chunk_version == sidecar.used_chunk_refs[0].chunk_version
    assert citation.document_title == "RAG"
    assert citation.heading == "Grounding"
    assert citation.source_path == "rag.md"
    serialized = json.dumps(overlay.model_dump(mode="json"), ensure_ascii=False)
    for forbidden in (
        "receipt_sha256",
        "request_grounding_sha256",
        "sidecar_sha256",
        "provider_response",
        "raw_prompt",
    ):
        assert forbidden not in serialized
    assert projection.deck.model_dump(mode="json") == original_deck
    assert sidecar.model_dump(mode="json") == original_sidecar


def test_adapter_reports_partial_support_from_exact_mapped_missing_unit(tmp_path):
    chapter_ordinal, _ = _chapter_for_tag(_formal_package(), "document_loading")
    missing_unit = f"phase4.content.chapter.{chapter_ordinal:02d}.v1"
    authority, _package, sidecar, projection = _projection_fixture(
        tmp_path,
        missing_unit_ids={missing_unit},
    )

    overlay = adapt_courseware_evidence(
        projection=projection,
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )

    assert overlay.status == "partially_supported"
    chapter_slide = overlay.slides[4]
    assert chapter_slide.status == "knowledge_insufficient"
    assert chapter_slide.citations == ()
    assert chapter_slide.missing_points == (
        f"Required evidence for {missing_unit}",
    )
    assert overlay.slides[0].status == "not_available"


def test_adapter_reports_knowledge_insufficient_when_all_projected_units_missing(
    tmp_path,
):
    missing_units = {
        definition.generation_unit_id
        for definition in build_formal_generation_unit_manifest()
    }
    authority, _package, sidecar, projection = _projection_fixture(
        tmp_path,
        missing_unit_ids=missing_units,
    )

    overlay = adapt_courseware_evidence(
        projection=projection,
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )

    assert overlay.status == "knowledge_insufficient"
    assert not any(slide.citations for slide in overlay.slides)
    assert overlay.missing_points


@pytest.mark.parametrize(
    "read_status",
    ("not_available", "missing", "isolated", "tampered"),
)
def test_adapter_preserves_fail_closed_task_owned_read_status(read_status):
    projection = build_courseware_projection(
        _formal_package(),
        course_difficulty="advanced",
    )

    overlay = adapt_courseware_evidence(
        projection=projection,
        sidecar_read=TaskOwnedEvidenceSidecarRead(status=read_status),
    )

    assert overlay.status == read_status
    assert overlay.slides == ()
    assert overlay.missing_points == ()


def test_adapter_closes_only_evidence_channel_on_deck_trace_or_authority_tamper(
    tmp_path,
):
    authority, _package, sidecar, projection = _projection_fixture(tmp_path)
    changed_deck = projection.deck.model_copy(
        update={"title": projection.deck.title + " changed"}
    )
    deck_tamper = adapt_courseware_evidence(
        projection=CoursewareProjection(deck=changed_deck, trace=projection.trace),
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )
    assert deck_tamper.status == "tampered"
    assert deck_tamper.slides == ()
    assert changed_deck.slides

    first_slide = projection.trace.slides[0].model_copy(
        update={"artifact_selectors": ("handout.chapter:not-owned",)}
    )
    selector_tamper_trace = _rehash_trace(
        projection.trace,
        slides=(first_slide, *projection.trace.slides[1:]),
    )
    selector_tamper = adapt_courseware_evidence(
        projection=CoursewareProjection(
            deck=projection.deck,
            trace=selector_tamper_trace,
        ),
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )
    assert selector_tamper.status == "tampered"

    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nChanged after generation.\n",
        encoding="utf-8",
    )
    authority_tamper = adapt_courseware_evidence(
        projection=projection,
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )
    assert authority_tamper.status == "tampered"
    assert authority_tamper.slides == ()
    assert projection.deck.slides


def test_adapter_never_infers_evidence_from_slide_text_tags_or_sidecar_union(
    tmp_path,
):
    authority, _package, sidecar, projection = _projection_fixture(tmp_path)
    empty_slides = tuple(
        item.model_copy(update={"artifact_selectors": ()})
        for item in projection.trace.slides
    )
    trace_without_bindings = _rehash_trace(
        projection.trace,
        slides=empty_slides,
    )

    overlay = adapt_courseware_evidence(
        projection=CoursewareProjection(
            deck=projection.deck,
            trace=trace_without_bindings,
        ),
        sidecar_read=TaskOwnedEvidenceSidecarRead(
            status="available",
            sidecar=sidecar,
        ),
        authority=authority,
    )

    assert sidecar.used_chunk_refs
    assert any(slide.knowledge_tags for slide in projection.deck.slides)
    assert overlay.status == "not_available"
    assert overlay.slides == ()
